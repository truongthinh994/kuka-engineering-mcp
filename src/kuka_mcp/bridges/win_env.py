"""Windows-only process, version, environment, and GPU/TDR diagnostics helpers."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from kuka_mcp.config import RuntimeConfig
from kuka_mcp.security import MB, limited_file, safe_xml

PROCESSES = {
    "sim": {"visualcomponents.engine.exe", "visualcomponents.engine.launcher.exe"},
    "cockpit": {"iiqworks.cockpit.exe", "iiqworks.cockpit.launcher.exe"},
    "workvisual": {"workvisual.exe"},
}
SERVICES = {
    "iiqworks.cockpit.service.exe",
    "iiqworks.cockpit.softwarerepository.service.exe",
    "iiqworks.cockpit.trayicon.exe",
}


def _require_win32():
    if sys.platform != "win32":
        raise RuntimeError("This tool requires Windows with pywin32 installed.")
    import win32api  # type: ignore[import-untyped]
    import win32gui  # type: ignore[import-untyped]
    import win32process  # type: ignore[import-untyped]
    import win32ts  # type: ignore[import-untyped]
    from win32com.shell import shell, shellcon  # type: ignore[import-untyped]

    return win32api, win32gui, win32process, win32ts, shell, shellcon


def running_processes() -> list[dict]:
    """List running KUKA processes and visible window titles in the current Windows environment."""
    if sys.platform != "win32":
        return []
    _, win32gui, win32process, win32ts, _, _ = _require_win32()
    known = SERVICES.union(*PROCESSES.values())
    procs = {
        pid: {"pid": pid, "process": name, "windows": []}
        for _, pid, name, _sid in win32ts.WTSEnumerateProcesses(None, 1, 0)
        if name and name.lower() in known
    }

    def collect(handle, _):
        pid = win32process.GetWindowThreadProcessId(handle)[1]
        if pid in procs and win32gui.IsWindowVisible(handle):
            title = win32gui.GetWindowText(handle)
            if title:
                procs[pid]["windows"].append(title[:220])
        return True

    win32gui.EnumWindows(collect, None)
    return list(procs.values())


def file_version(path: Path) -> str:
    win32api, *_ = _require_win32()
    info = win32api.GetFileVersionInfo(str(path), "\\")
    ms, ls = info["FileVersionMS"], info["FileVersionLS"]
    return f"{ms >> 16}.{ms & 65535}.{ls >> 16}.{ls & 65535}"


def windows_directory() -> Path:
    win32api, *_ = _require_win32()
    return Path(win32api.GetWindowsDirectory())


def powershell_exe() -> Path:
    win32api, *_ = _require_win32()
    return Path(win32api.GetSystemDirectory()) / "WindowsPowerShell" / "v1.0" / "powershell.exe"


def app_environment(config: RuntimeConfig) -> dict[str, str]:
    """Populate Windows known folders omitted by minimal stdio MCP clients."""
    win32api, _, _, _, shell, shellcon = _require_win32()
    prog_data = shell.SHGetFolderPath(0, shellcon.CSIDL_COMMON_APPDATA, 0, 0)
    common_docs = config.common_documents or Path(shell.SHGetFolderPath(0, shellcon.CSIDL_COMMON_DOCUMENTS, 0, 0))
    local_app = (
        config.kuka_local_appdata.parent
        if config.kuka_local_appdata is not None
        else Path(shell.SHGetFolderPath(0, shellcon.CSIDL_LOCAL_APPDATA, 0, 0))
    )
    roam_app = (
        config.kuka_roaming_appdata.parent
        if config.kuka_roaming_appdata is not None
        else Path(shell.SHGetFolderPath(0, shellcon.CSIDL_APPDATA, 0, 0))
    )
    pf = config.program_files or Path(shell.SHGetFolderPath(0, shellcon.CSIDL_PROGRAM_FILES, 0, 0))
    pf86 = config.program_files_x86 or Path(shell.SHGetFolderPath(0, shellcon.CSIDL_PROGRAM_FILESX86, 0, 0))
    windir = win32api.GetWindowsDirectory()

    folders = {
        "PROGRAMDATA": prog_data,
        "PUBLIC": str(common_docs.parent),
        "APPDATA": str(roam_app),
        "LOCALAPPDATA": str(local_app),
        "WINDIR": windir,
        "COMPUTERNAME": win32api.GetComputerName(),
        "TMP": tempfile.gettempdir(),
        "TEMP": tempfile.gettempdir(),
        "PROGRAMFILES": str(pf),
        "PROGRAMFILES(X86)": str(pf86),
        "COMMONPROGRAMFILES": str(pf / "Common Files"),
        "COMMONPROGRAMFILES(X86)": str(pf86 / "Common Files"),
    }
    folders.update(
        ALLUSERSPROFILE=folders["PROGRAMDATA"],
        PROGRAMW6432=folders["PROGRAMFILES"],
        COMMONPROGRAMW6432=folders["COMMONPROGRAMFILES"],
        COMSPEC=str(Path(windir) / "System32" / "cmd.exe"),
    )
    return {**folders, **os.environ}


def sim_engine_active() -> bool:
    """Return True if VisualComponents.Engine.exe is running in the current Windows session."""
    if sys.platform != "win32":
        return False
    _, _, _, win32ts, _, _ = _require_win32()
    session = win32ts.ProcessIdToSessionId(os.getpid())
    return any(
        sid == session and name and name.lower() == "visualcomponents.engine.exe"
        for sid, _, name, _ in win32ts.WTSEnumerateProcesses(None, 1, 0)
    )


def sim_graphics_health_report(config: RuntimeConfig, since_minutes: int) -> dict:
    """Read iiQWorks.Sim app.config rendering flags, free RAM, and recent GPU/Sim Event Log entries."""
    win32api, *_ = _require_win32()
    cfg_path = config.sim_app_config_path()
    display_cfg: dict = {"config_exists": bool(cfg_path and cfg_path.is_file())}
    addons: dict[str, bool] = {}
    if cfg_path and cfg_path.is_file():
        display_cfg["config_path"] = str(cfg_path)
        try:
            root = safe_xml(limited_file(cfg_path, 4 * MB))
            for elem in root.iter():
                tag = elem.tag.split("}")[-1]
                if "renderingMode" in elem.attrib:
                    for k in (
                        "renderingMode", "shadingMode", "isAntialiasingEnabled",
                        "isShadowsEnabled", "isMaterialShaderEnabled",
                        "isEffectShaderEnabled", "multisamplingMode", "softwareFallbackMode",
                    ):
                        if k in elem.attrib:
                            display_cfg[k] = elem.attrib[k]
                if tag.endswith("AddOnElement") and "isEnabled" in elem.attrib:
                    addons[tag] = elem.attrib["isEnabled"].lower() == "true"
        except Exception as exc:
            display_cfg["parse_error"] = str(exc)[:300]

    mem = win32api.GlobalMemoryStatusEx()
    free_gb = round(mem["AvailPhys"] / (1024 ** 3), 2)
    total_gb = round(mem["TotalPhys"] / (1024 ** 3), 2)

    ps = (
        f"$since=(Get-Date).AddMinutes(-{int(since_minutes)});"
        "$sys=@(Get-WinEvent -FilterHashtable @{LogName='System';StartTime=$since} -ErrorAction SilentlyContinue | "
        "Where-Object {$_.ProviderName -match 'nvlddmkm|Display' -or $_.Id -in 153,4101} | "
        "Select-Object -First 20 TimeCreated,Id,ProviderName,LevelDisplayName,@{N='Msg';E={($_.Message -replace '\\s+',' ').Substring(0,[Math]::Min(180,$_.Message.Length))}});"
        "$app=@(Get-WinEvent -FilterHashtable @{LogName='Application';StartTime=$since} -ErrorAction SilentlyContinue | "
        "Where-Object {$_.Id -in 1000,1001,1026 -and $_.Message -match 'VisualComponents|iiQWorks|SimScriptRunner'} | "
        "Select-Object -First 20 TimeCreated,Id,ProviderName,LevelDisplayName,@{N='Msg';E={($_.Message -replace '\\s+',' ').Substring(0,[Math]::Min(180,$_.Message.Length))}});"
        "@{gpu_events=$sys;sim_crashes=$app} | ConvertTo-Json -Depth 4 -Compress"
    )
    gpu_events, sim_crashes, log_error = [], [], None
    try:
        proc = subprocess.run(
            [str(powershell_exe()), "-NoProfile", "-Command", ps],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode == 0 and proc.stdout.strip():
            parsed = json.loads(proc.stdout.decode("utf-8", "replace"))
            ge = parsed.get("gpu_events") or []
            sc = parsed.get("sim_crashes") or []
            gpu_events = ge if isinstance(ge, list) else [ge]
            sim_crashes = sc if isinstance(sc, list) else [sc]
        elif proc.returncode != 0:
            log_error = proc.stderr.decode("utf-8", "replace")[:300]
    except Exception as exc:
        log_error = str(exc)[:300]

    fast_mode = (
        display_cfg.get("renderingMode") == "Fast"
        and display_cfg.get("isAntialiasingEnabled") == "false"
        and display_cfg.get("isEffectShaderEnabled") == "false"
    )
    return {
        "engine_active": sim_engine_active(),
        "since_minutes": since_minutes,
        "ram": {"free_gb": free_gb, "total_gb": total_gb},
        "display_config": display_cfg,
        "addons": addons,
        "fast_mode_verified": fast_mode,
        "recent_gpu_event_count": len(gpu_events),
        "recent_sim_crash_count": len(sim_crashes),
        "recent_gpu_events": gpu_events,
        "recent_sim_crashes": sim_crashes,
        "event_log_error": log_error,
        "safe_to_try_3d": bool(
            fast_mode and free_gb >= 3.0 and not gpu_events and not sim_crashes and not log_error
        ),
    }
