"""Bounded eCatalog, SimScriptRunner, and Cockpit inventory helpers."""
from __future__ import annotations

import importlib.resources
import json
import re
import subprocess
import tempfile
import threading
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from kuka_mcp import __version__
from kuka_mcp.config import RuntimeConfig
from kuka_mcp.security import MB, is_reparse_or_link, limited_file, paginate, safe_xml

LOCK = threading.Lock()
MAX_ROBOT = 64 * MB

STATUS_SCRIPT = r'''using System;
return "MCP_STATUS|" + Sim.Layout.LocalFilePath + "|" + Sim.Layout.LayoutModified + "|"
    + Sim.Simulation.IsSimulationRunning() + "|" + Sim.Components.GetComponentNames().Length;'''


class Binding(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    plc: str = Field(
        pattern=r"^%[IQ](0|[1-9][0-9]{0,4})\.[0-7]$",
        description="PLC bit. Q maps to robot Inputs, I maps from robot Outputs.",
    )
    port: int = Field(ge=1, le=8192, description="One-based KUKA port number.")

    @property
    def group(self) -> str:
        return "Inputs" if self.plc[1] == "Q" else "Outputs"


Bindings = Annotated[list[Binding], Field(min_length=1, max_length=64)]
Samples = Annotated[list[Annotated[str, Field(pattern=r"^[01]{1,64}$")]], Field(max_length=128)]


def validate_bindings(bindings: list[Binding], samples: list[str]) -> None:
    if len({b.plc for b in bindings}) != len(bindings):
        raise ValueError("Duplicate PLC address.")
    if len({(b.group, b.port) for b in bindings}) != len(bindings):
        raise ValueError("Duplicate robot port in the same direction.")
    if any(int(b.plc[2:-2]) > 65535 for b in bindings):
        raise ValueError("PLC address out of range.")
    if any(len(row) != len(bindings) for row in samples):
        raise ValueError("Provide exactly one bit per binding in each row.")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("Redirects from eCatalog are not accepted.")


def download_ecatalog_vcmx(item) -> bytes:
    """Download a verified .vcmx strictly from https://ecat.visualcomponents.net/elib/ without redirects."""
    url = urllib.parse.urlsplit(item.findtext("File", ""))
    raw = urllib.parse.unquote(url.path)
    if (
        url.scheme != "https"
        or url.netloc != "ecat.visualcomponents.net"
        or url.query
        or url.fragment
        or not raw.startswith("/elib/")
        or ".." in raw.split("/")
        or "\\" in raw
        or not raw.lower().endswith(".vcmx")
    ):
        raise ValueError("Expected an official HTTPS eCatalog .vcmx URL.")
    size = int(item.findtext("FileSize", "0"))
    if not 0 < size <= MAX_ROBOT:
        raise ValueError("Invalid size or model larger than 64 MiB.")
    uri = urllib.parse.urlunsplit(url._replace(path=urllib.parse.quote(raw)))
    req = urllib.request.Request(
        uri,
        headers={
            "User-Agent": f"kuka-engineering-mcp/{__version__} (Windows; offline virtual commissioning)",
            "Accept": "*/*",
        },
    )
    with urllib.request.build_opener(_NoRedirect()).open(req, timeout=35) as response:
        data = response.read(size + 1)
    if len(data) != size:
        raise ValueError("Downloaded file size differs from the local catalog.")
    return data


def search_catalog_xml(catalog_path: Path | None, query: str, offset: int, limit: int) -> dict:
    if catalog_path is None or not catalog_path.is_file():
        raise ValueError("Local iiQWorks.Sim eCatalog XML not found. Set KUKA_CATALOG_PATH if installed elsewhere.")
    rows = []
    root = safe_xml(limited_file(catalog_path, 32 * MB))
    words = re.findall(r"\w+", query.casefold())
    for n in root.findall("VcmComponent"):
        row = {
            k: n.findtext(k, "")
            for k in (
                "Name", "Type", "Manufacturer", "MaxPayLoad",
                "Reach", "DetailedRevision", "VcId", "FileSize",
            )
        }
        text = " ".join(row[k] for k in ("Name", "Type", "Manufacturer")).casefold()
        compact = re.sub(r"[\W_]+", "", text)
        if all(word in compact or word in text for word in words):
            rows.append(row)
    return {"catalog_size": len(root), **paginate(rows, offset, limit)}


def find_catalog_robot(catalog_path: Path | None, vc_id: str):
    if catalog_path is None or not catalog_path.is_file():
        raise ValueError("Local iiQWorks.Sim eCatalog XML not found.")
    items = [
        node for node in safe_xml(limited_file(catalog_path, 32 * MB)).findall("VcmComponent")
        if node.findtext("VcId", "").lower() == vc_id.lower()
        and node.findtext("Type") == "Robots"
        and node.findtext("Manufacturer") == "KUKA"
    ]
    if not vc_id or len(items) != 1:
        raise ValueError("Expected one KUKA robot VcId from search_sim_catalog.")
    return items[0]


def csharp_literal(value: object) -> str:
    """Encode an arbitrary string safely as a C# double-quoted literal."""
    return json.dumps(str(value), ensure_ascii=True)


def load_template(name: str) -> str:
    return (
        importlib.resources.files("kuka_mcp.bridges.templates")
        .joinpath(name)
        .read_text(encoding="utf-8")
    )


def render_sim_script(
    template: str,
    robot: str,
    component: Path | None,
    layout: Path,
    bindings: list[Binding],
    samples: list[str],
    system_dll: Path | None = None,
) -> str:
    dll = system_dll or Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\System.dll")
    values = {
        "SYSTEM_DLL": csharp_literal(dll.as_posix()),
        "ROBOT": csharp_literal(robot),
        "COMPONENT": csharp_literal(component or ""),
        "LAYOUT": csharp_literal(layout),
        "BINDINGS": "\n".join(
            f'Bind({csharp_literal(b.group)}, {b.port}, {csharp_literal("PLC " + b.plc)});'
            for b in bindings
        ),
        "SAMPLES": ", ".join(csharp_literal(row) for row in samples),
    }
    return re.sub(r"@@([A-Z_]+)@@", lambda m: values[m[1]], template)


def run_sim_script(sim_dir: Path, env: dict[str, str], body: str, expected: str, timeout: int = 114) -> str:
    """Execute a bounded C# script via SimScriptRunner.exe against the active Sim engine."""
    runner = sim_dir / "SimScriptRunner.exe"
    engine = sim_dir / "VisualComponents.Engine.exe"
    if not runner.is_file() or not engine.is_file():
        raise RuntimeError(f"iiQWorks.Sim runner not found under {sim_dir}.")
    if not LOCK.acquire(blocking=False):
        raise RuntimeError("Another Sim API job is in progress.")
    try:
        with tempfile.TemporaryDirectory(prefix="KUKA-Sim-") as folder:
            src, out, log = (Path(folder) / n for n in ("job.csx", "result.txt", "runner.log"))
            src.write_text(body, encoding="utf-8-sig")
            args = [
                str(runner), "-execute", f"-scriptfile={src}",
                f"-simpath={engine}", "-sync",
                f"-timeout={timeout - 10}", f"-outputpath={out}", f"-logfile={log}",
            ]
            try:
                result = subprocess.run(
                    args,
                    cwd=sim_dir,
                    env=env,
                    timeout=timeout,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError(
                    "Sim API timed out. Check sim_api_status and output files before retrying."
                ) from exc
            reply = out.read_text(encoding="utf-8-sig").strip() if out.exists() else ""
            if result.returncode or not reply.startswith(expected):
                diag = log.read_text(encoding="utf-8-sig", errors="replace")[:32768] if log.exists() else ""
                errors = [
                    s[:450] for s in diag.splitlines()
                    if "MCP_FAIL" in s or "error CS" in s or ("Exception:" in s and "RpcException" not in s)
                ]
                raise RuntimeError(
                    "Sim API did not confirm completion. " + (errors[-1] if errors else diag[-380:])
                )
            return reply[len(expected):]
    finally:
        LOCK.release()


def _read_option_profiles(folder: Path | None) -> list[dict]:
    if folder is None or not folder.is_dir():
        return []
    result = []
    for file in sorted(folder.glob("*.profile"))[:50]:
        if is_reparse_or_link(file):
            continue
        data = safe_xml(limited_file(file))
        packages = []
        for entry in data.findall("./OptionPackages/OptionPackageConfiguration"):
            parts = [entry.findtext("Version/" + k) for k in ("Major", "Minor", "Build", "Revision")]
            packages.append({
                "name": entry.findtext("Name"),
                "version": ".".join(s for s in parts if s is not None),
            })
        result.append({"name": data.findtext("Name", file.stem), "packages": packages[:250]})
    return result


def cockpit_inventory_data(config: RuntimeConfig, procs: list[dict]) -> dict:
    links = []
    if config.kuka_roaming_appdata is not None and config.cockpit_dir is not None:
        folder = config.kuka_roaming_appdata / config.cockpit_dir.name / "IntegratedAppSettings"
        if folder.is_dir():
            for file in sorted(folder.glob("*.ccfg"))[:100]:
                if is_reparse_or_link(file):
                    continue
                cfg = safe_xml(limited_file(file))
                links.append({
                    "name": cfg.findtext("Application/ItemName"),
                    "kind": cfg.findtext("Application/CommandType"),
                    "extensions": [n.text for n in cfg.findall("FileExtensions/string")],
                })
    ext_dir = (config.cockpit_dir / "Extensions") if config.cockpit_dir else None
    modules = sorted(d.name for d in ext_dir.iterdir() if d.is_dir()) if (ext_dir and ext_dir.is_dir()) else []
    cockpit_profiles = (
        _read_option_profiles(config.kuka_local_appdata / config.cockpit_dir.name / "OptionProfiles")
        if (config.kuka_local_appdata and config.cockpit_dir)
        else []
    )
    sim_user_profiles = (
        _read_option_profiles(config.kuka_local_appdata / config.sim_dir.name / "OptionProfiles")
        if (config.kuka_local_appdata and config.sim_dir)
        else []
    )
    sim_system_profiles = (
        _read_option_profiles(config.sim_dir / "OptionProfiles")
        if config.sim_dir
        else []
    )
    return {
        "cockpit_apps": links,
        "modules": modules,
        "processes": [p for p in procs if "cockpit" in p["process"].lower()],
        "cockpit_profiles": cockpit_profiles,
        "sim_user_profiles": sim_user_profiles,
        "sim_system_profiles": sim_system_profiles,
    }
