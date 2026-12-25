"""Dynamic runtime configuration and KUKA installation discovery."""
from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_IGNORED_DIRS: frozenset[str] = frozenset({
    "node_modules",
    "__pycache__",
    ".git",
    ".venv",
    "venv",
    "kuka-mcp",
})


def _version_sort_key(path: Path) -> tuple[int, ...]:
    nums = [int(x) for x in re.findall(r"\d+", path.name)]
    return tuple(nums) if nums else (0,)


def _latest_matching_dir(parent: Path | None, prefix: str, fallback_name: str) -> Path | None:
    if parent is None:
        return None
    if parent.is_dir():
        matches = [
            d for d in parent.iterdir()
            if d.is_dir() and d.name.lower().startswith(prefix.lower())
        ]
        if matches:
            matches.sort(key=_version_sort_key, reverse=True)
            return matches[0]
    return parent / fallback_name


def _windows_known_folders() -> dict[str, Path]:
    if sys.platform != "win32":
        return {}
    try:
        from win32com.shell import shell, shellcon  # type: ignore[import-untyped]
    except ImportError:
        return {}

    def get(csidl: int) -> Path:
        return Path(shell.SHGetFolderPath(0, csidl, 0, 0))

    return {
        "program_files": get(shellcon.CSIDL_PROGRAM_FILES),
        "program_files_x86": get(shellcon.CSIDL_PROGRAM_FILESX86),
        "local_appdata": get(shellcon.CSIDL_LOCAL_APPDATA),
        "roaming_appdata": get(shellcon.CSIDL_APPDATA),
        "common_documents": get(shellcon.CSIDL_COMMON_DOCUMENTS),
        "common_appdata": get(shellcon.CSIDL_COMMON_APPDATA),
    }


def _env_path(name: str) -> Path | None:
    raw = os.environ.get(name, "").strip()
    return Path(raw).expanduser().resolve() if raw else None


def _load_trusted_robots() -> dict[str, str]:
    raw = os.environ.get("KUKA_TRUSTED_ROBOTS", "").strip()
    if not raw:
        return {}
    parsed = json.loads(raw)
    if not isinstance(parsed, dict) or not all(
        isinstance(k, str) and isinstance(v, str)
        and re.fullmatch(r"[0-9a-f]{64}", k.lower())
        for k, v in parsed.items()
    ):
        raise ValueError("KUKA_TRUSTED_ROBOTS must be a JSON object mapping 64-hex SHA-256 to VcId.")
    return {k.lower(): v.lower() for k, v in parsed.items()}


def _detect_catalog(common_docs: Path | None, sim_dir: Path | None) -> Path | None:
    if common_docs is None:
        return None
    kuka_docs = common_docs / "KUKA"
    if sim_dir is not None:
        m = re.search(r"(\d+\.\d+)", sim_dir.name)
        if m:
            candidate = kuka_docs / m.group(1) / ".eCat" / "catalog.xml"
            if candidate.is_file():
                return candidate
    if kuka_docs.is_dir():
        candidates = sorted(
            (d / ".eCat" / "catalog.xml" for d in kuka_docs.iterdir() if d.is_dir()),
            key=lambda p: _version_sort_key(p.parents[1]),
            reverse=True,
        )
        for c in candidates:
            if c.is_file():
                return c
    return kuka_docs / "1.4" / ".eCat" / "catalog.xml"


@dataclass
class RuntimeConfig:
    """Resolved workspace, safety flags, and optional Windows KUKA tool paths."""

    workspace: Path
    receipts_dir: Path
    read_only: bool = False
    sim_dir: Path | None = None
    cockpit_dir: Path | None = None
    wov_dir: Path | None = None
    catalog_path: Path | None = None
    kuka_local_appdata: Path | None = None
    kuka_roaming_appdata: Path | None = None
    common_documents: Path | None = None
    program_files: Path | None = None
    program_files_x86: Path | None = None
    ignored_dirs: frozenset[str] = DEFAULT_IGNORED_DIRS
    trusted_robots: dict[str, str] = field(default_factory=dict)

    @property
    def is_windows(self) -> bool:
        return sys.platform == "win32"

    @property
    def launch_paths(self) -> dict[str, Path]:
        out: dict[str, Path] = {}
        if self.sim_dir is not None:
            out["sim"] = self.sim_dir / "VisualComponents.Engine.Launcher.exe"
        if self.cockpit_dir is not None:
            out["cockpit"] = self.cockpit_dir / "iiQWorks.Cockpit.Launcher.exe"
        if self.wov_dir is not None:
            out["workvisual"] = self.wov_dir / "WorkVisual.exe"
        return out

    def sim_app_config_path(self) -> Path | None:
        if self.kuka_local_appdata is None or self.sim_dir is None:
            return None
        base = self.kuka_local_appdata / self.sim_dir.name / "AppConfig"
        if base.is_dir():
            versions = sorted((d for d in base.iterdir() if d.is_dir()), key=_version_sort_key, reverse=True)
            for ver_dir in versions:
                cfg = ver_dir / "app.config"
                if cfg.is_file():
                    return cfg
        return base / "1.4.0" / "app.config"

    @classmethod
    def from_environment(
        cls,
        workspace: Path | None = None,
        receipts_dir: Path | None = None,
        read_only: bool | None = None,
    ) -> RuntimeConfig:
        ws = (workspace or _env_path("KUKA_WORKSPACE") or Path.cwd()).expanduser().resolve()
        known = _windows_known_folders()

        if receipts_dir is not None:
            rcpt = receipts_dir.expanduser().resolve()
        elif (env_rcpt := _env_path("KUKA_RECEIPTS_DIR")) is not None:
            rcpt = env_rcpt
        elif "local_appdata" in known:
            rcpt = known["local_appdata"] / "kuka-engineering-mcp" / "sim-receipts"
        else:
            rcpt = Path.home() / ".local" / "state" / "kuka-engineering-mcp" / "sim-receipts"

        ro = read_only if read_only is not None else os.environ.get("KUKA_READ_ONLY", "").strip().lower() in {
            "1", "true", "yes",
        }

        pf = known.get("program_files")
        pf86 = known.get("program_files_x86")
        kuka_root = pf / "KUKA" if pf else None
        kuka_root_x86 = pf86 / "KUKA" if pf86 else None

        sim_dir = _env_path("KUKA_SIM_DIR") or _latest_matching_dir(kuka_root, "iiQWorks.Sim", "iiQWorks.Sim 1.4")
        cockpit_dir = _env_path("KUKA_COCKPIT_DIR") or _latest_matching_dir(
            kuka_root, "iiQWorks.Cockpit", "iiQWorks.Cockpit 1.5"
        )
        wov_dir = _env_path("KUKA_WOV_DIR") or _latest_matching_dir(
            kuka_root_x86, "WorkVisual", "WorkVisual 6.0"
        )
        common_docs = known.get("common_documents")
        catalog = _env_path("KUKA_CATALOG_PATH") or _detect_catalog(common_docs, sim_dir)

        extra_ignore = {
            item.strip().lower()
            for item in os.environ.get("KUKA_IGNORE_DIRS", "").split(",")
            if item.strip()
        }

        return cls(
            workspace=ws,
            receipts_dir=rcpt,
            read_only=ro,
            sim_dir=sim_dir,
            cockpit_dir=cockpit_dir,
            wov_dir=wov_dir,
            catalog_path=catalog,
            kuka_local_appdata=(known["local_appdata"] / "KUKA") if "local_appdata" in known else None,
            kuka_roaming_appdata=(known["roaming_appdata"] / "KUKA") if "roaming_appdata" in known else None,
            common_documents=common_docs,
            program_files=pf,
            program_files_x86=pf86,
            ignored_dirs=DEFAULT_IGNORED_DIRS | frozenset(extra_ignore),
            trusted_robots=_load_trusted_robots(),
        )
