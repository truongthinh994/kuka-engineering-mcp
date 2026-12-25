"""Offline WorkVisual 6.x script runner bridge (disposable copies only, never saves or deploys)."""
from __future__ import annotations

import base64
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path

from kuka_mcp.bridges.sim_bridge import csharp_literal, load_template
from kuka_mcp.security import MB, limited_file, safe_xml


def render_wov_script(template_name: str, wov_dir: Path) -> str:
    """Inject resolved WorkVisual scripting DLL paths into a .csx template safely."""
    scripting_dll = wov_dir / "Kuka.WorkVisual.Scripting.dll"
    fieldbus_dll = wov_dir / "Kuka.WorkVisual.Scripting.FieldbusConfiguration.dll"
    template = load_template(template_name)
    values = {
        "WOV_SCRIPTING_DLL": csharp_literal(scripting_dll.as_posix()),
        "WOV_FIELDBUS_DLL": csharp_literal(fieldbus_dll.as_posix()),
    }
    return re.sub(r"@@([A-Z_]+)@@", lambda m: values[m[1]], template)


def read_wov_report(folder: Path, display_path: str) -> tuple[dict, list[dict], dict[tuple[int, str], str]]:
    result: dict = {"path": display_path, "missing_catalogs": [], "controllers": [], "warnings": []}
    connections: list[dict] = []
    sources: dict[tuple[int, str], str] = {}
    current = None
    done = False
    for line in limited_file(folder / "report.tsv", 48 * MB).decode("utf-8-sig").splitlines():
        tag, *values = line.split("\t")
        args = [base64.b64decode(v, validate=True).decode("utf-8") for v in values]
        if tag == "cell":
            result["cell"], result["project_version"] = args
        elif tag == "missing":
            result["missing_catalogs"].append(args[0])
        elif tag == "controller":
            index = int(args[0])
            current = {
                "index": index, "name": args[1], "firmware": args[2],
                "machines": [], "options": [], "buses": [], "krl_files": [],
            }
            result["controllers"].append(current)
            io_file = folder / f"io{index}.xml"
            if io_file.is_file():
                data = safe_xml(limited_file(io_file, 64 * MB))
                links = [
                    {
                        "controller": index,
                        "from": n.get("FromSignal", ""),
                        "to": n.get("ToSignal", ""),
                    }
                    for n in data.findall("./Connections/Connection")
                ]
                connections.extend(links)
                current["io_count"] = len(links)
                current["io_by_destination"] = dict(Counter(n["to"].split("/")[0] for n in links))
            else:
                current["io_count"] = None
        elif tag == "machine" and current is not None:
            current["machines"].append({"name": args[0], "model": args[1]})
        elif tag == "option" and current is not None:
            current["options"].append({"name": args[0], "version": args[1]})
        elif tag == "bus" and current is not None:
            current["buses"].append(args[0])
        elif tag == "file" and current is not None:
            current["krl_files"].append(args[0])
        elif tag == "source" and current is not None:
            sources[(current["index"], args[0])] = args[1]
        elif tag == "warning":
            result["warnings"].append(args[0][:500])
        elif tag == "done":
            done = int(args[0]) == len(result["controllers"])
    if not done:
        raise ValueError("Incomplete WorkVisual report.")
    return result, connections, sources


class WorkVisualBridge:
    """Thread-safe offline WorkVisual runner with 5-minute in-memory snapshot caching."""

    def __init__(self, ttl_seconds: float = 300.0) -> None:
        self._lock = threading.Lock()
        self._cache: dict = {}
        self._ttl = ttl_seconds

    def snapshot(
        self,
        wov_dir: Path | None,
        env: dict[str, str],
        wvs_path: Path,
        display_path: str,
        refresh: bool = False,
    ) -> tuple[dict, list[dict], dict[tuple[int, str], str]]:
        if wov_dir is None:
            raise ValueError("KUKA WorkVisual installation directory is not configured.")
        runner = wov_dir / "wvsr.exe"
        if not runner.is_file():
            raise ValueError(f"KUKA WorkVisual script runner not found at {runner}.")
        with self._lock:
            stat = wvs_path.stat()
            key = (wvs_path, stat.st_mtime_ns, stat.st_size)
            if not refresh and self._cache.get("key") == key and time.monotonic() < self._cache.get("expires", 0):
                return self._cache["data"]
            script_text = render_wov_script("workvisual.csx", wov_dir)
            with tempfile.TemporaryDirectory(prefix="kuka-read-") as td:
                folder = Path(td)
                shutil.copyfile(wvs_path, folder / "input.wvs")
                (folder / "read.csx").write_text(script_text, encoding="utf-8-sig")
                try:
                    proc = subprocess.run(
                        [str(runner), "/executescript", f"/scriptpath={folder / 'read.csx'}"],
                        cwd=folder,
                        env={**env, "KUKA_MCP_TEMP": td},
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        timeout=120,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                except subprocess.TimeoutExpired as exc:
                    raise ValueError(
                        "WorkVisual exceeded 120 seconds. Check installation and project compatibility."
                    ) from exc
                if proc.returncode or not (folder / "report.tsv").is_file():
                    raise ValueError("WorkVisual runner failed: " + proc.stdout[-900:].decode(errors="replace"))
                data = read_wov_report(folder, display_path)
            self._cache = {"key": key, "data": data, "expires": time.monotonic() + self._ttl}
            return data

    def check_build(
        self,
        wov_dir: Path | None,
        env: dict[str, str],
        wvs_path: Path,
        display_path: str,
    ) -> dict:
        if wov_dir is None:
            raise ValueError("KUKA WorkVisual installation directory is not configured.")
        runner = wov_dir / "wvsr.exe"
        if not runner.is_file():
            raise ValueError(f"KUKA WorkVisual script runner not found at {runner}.")
        script_text = render_wov_script("workvisual_build.csx", wov_dir)
        with self._lock:
            with tempfile.TemporaryDirectory(prefix="kuka-build-") as td:
                folder = Path(td)
                shutil.copyfile(wvs_path, folder / "input.wvs")
                (folder / "build.csx").write_text(script_text, encoding="utf-8-sig")
                try:
                    proc = subprocess.run(
                        [str(runner), "/executescript", f"/scriptpath={folder / 'build.csx'}"],
                        cwd=folder,
                        env={**env, "KUKA_MCP_TEMP": td},
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        timeout=120,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                except subprocess.TimeoutExpired as exc:
                    raise ValueError("WorkVisual code generation exceeded 120 seconds.") from exc
                output = proc.stdout.decode("utf-8", "replace")
                report_file = folder / "build_report.tsv"
                if proc.returncode or not report_file.is_file():
                    raise ValueError("WorkVisual build check failed: " + output[-900:])
                controllers, missing, errors = [], [], []
                for line in report_file.read_text(encoding="utf-8").splitlines():
                    tag, *raw = line.split("\t")
                    vals = [base64.b64decode(v).decode("utf-8", "replace") for v in raw]
                    if tag == "controller":
                        controllers.append({
                            "index": int(vals[0]), "name": vals[1],
                            "firmware": vals[2], "status": "pending",
                        })
                    elif tag == "generated" and controllers:
                        controllers[-1]["status"] = vals[1]
                    elif tag == "missing":
                        missing.append(vals[0])
                    elif tag == "error":
                        errors.append(f"Controller {vals[0]}: {vals[1]}")
                stdout_errors = [ln.strip() for ln in output.splitlines() if re.match(r"^\s*ERROR\b", ln, re.I)]
                stdout_warnings = [ln.strip() for ln in output.splitlines() if re.match(r"^\s*WARNING\b", ln, re.I)]
                all_errors = errors + stdout_errors
                return {
                    "path": display_path,
                    "controllers": controllers,
                    "missing_catalogs": missing,
                    "error_count": len(all_errors),
                    "warning_count": len(stdout_warnings),
                    "errors": all_errors[:50],
                    "warnings": stdout_warnings[:50],
                    "passed": len(all_errors) == 0 and all(c["status"] == "ok" for c in controllers),
                }
