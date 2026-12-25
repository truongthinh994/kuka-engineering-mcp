<!-- mcp-name: io.github.truongthinh994/kuka-engineering-mcp -->

# kuka-engineering-mcp

[![CI](https://github.com/truongthinh994/kuka-engineering-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/truongthinh994/kuka-engineering-mcp/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/kuka-engineering-mcp.svg)](https://pypi.org/project/kuka-engineering-mcp/)
[![License](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](https://www.python.org/)
[![MCP](https://img.shields.io/badge/Protocol-MCP%20stdio-10b981.svg)](https://modelcontextprotocol.io/)
[![Glama MCP Server](https://glama.ai/mcp/servers/@truongthinh994/kuka-engineering-mcp/badge.svg)](https://glama.ai/mcp/servers/@truongthinh994/kuka-engineering-mcp)

An **unofficial, safety-first Model Context Protocol (MCP) server** for offline KUKA industrial robotics engineering workflows: **KRL inspection & `$IN`/`$OUT` PROFINET channel conflict auditing**, **WorkVisual 6.x offline build verification**, and **iiQWorks.Sim (Visual Components 5.1 engine) virtual commissioning I/O replay**.

> **Trademark & Affiliation Disclaimer:** This is an independent, unofficial open-source project. It is **not** affiliated with, endorsed by, or sponsored by **KUKA AG** or **Visual Components Oy**. All product names (`KUKA`, `WorkVisual`, `iiQWorks`, `Visual Components`, `PROFINET`) are trademarks of their respective owners. Windows desktop bridge tools require your own legitimately licensed KUKA software installed locally; no proprietary DLLs, models, or project files are distributed here.

> **Industrial Safety Notice:** This server is strictly for **offline inspection, static analysis, and isolated simulation**. It opens **no network ports**, sends **no commands to physical robots or PLCs**, and **must never** be used for real-time machine control or as a substitute for certified safety engineering (ISO 10218 / KUKA SafeOperation).

---

## Why This Server Exists

AI coding agents (Claude Code, OpenAI Codex, Cursor, Windsurf, Antigravity) can accelerate industrial automation work, but existing MCP servers either focus only on standalone KRL syntax or target Visual Components 5.2+ (leaving KUKA iiQWorks.Sim 1.4 / engine 5.1.1.0 uncovered).

`kuka-engineering-mcp` bridges that gap with **24 focused tools** across two layers:

1. **Cross-Platform Pure-Python Layer (Windows, macOS, Linux — zero KUKA installation needed):**
   - Inspect `.vcmx` layouts/components, embedded KRL sources, TGA previews, and saved Bool I/O maps.
   - Best-effort read-only parser for `.asz` controller archives (KRL + `PNIODriver.xml` / `pndev1.xml` / `KRC_IO.xml`).
   - Full **`audit_krl_channel`**: computes exact PROFINET bit offsets and PLC `%Q` / `%I` addresses, then scans all KRL files (`STEU`, `System`, `Mada`, `Program`) for `SIGNAL` ranges, direct `$IN`/`$OUT`/`OUT_NO` conflicts, and dynamic indirect indexing.
2. **Windows Offline Desktop Bridges (optional, auto-detected on Windows):**
   - **WorkVisual 6.x (`wvsr.exe`)**: inspects `.wvs` projects and runs `GenerateCode(false)` build checks on **disposable temporary copies** (never saves or deploys).
   - **iiQWorks.Sim (`SimScriptRunner.exe`)**: searches the local eCatalog, verifies SHA-256 receipts, creates isolated virtual commissioning layouts, replays PLC bit traces (`%Q`/`%I`), restores initial signal values, and checks GPU/TDR/RAM health before 3D runs.

---

## Quick Start

### Run via `uvx` (Recommended)

Works with **Claude Desktop**, **OpenAI Codex**, **Cursor**, **Antigravity**, and any stdio MCP client:

```json
{
  "mcpServers": {
    "kuka-engineering": {
      "command": "uvx",
      "args": [
        "kuka-engineering-mcp",
        "--workspace",
        "C:\\Projects\\KUKA"
      ]
    }
  }
}
```

For strict read-only auditing (disables app launching, eCatalog downloads, and Sim layout creation even on Windows):

```json
{
  "mcpServers": {
    "kuka-engineering": {
      "command": "uvx",
      "args": [
        "kuka-engineering-mcp",
        "--workspace",
        "/path/to/kuka-archives",
        "--read-only"
      ]
    }
  }
}
```

### OpenAI Codex (`config.toml`)

```toml
[mcp_servers.kuka-engineering]
command = "uvx"
args = ["kuka-engineering-mcp", "--workspace", "C:\\Projects\\KUKA"]
startup_timeout_sec = 35
tool_timeout_sec = 150
```

### Local Development Install

```bash
git clone https://github.com/truongthinh994/kuka-engineering-mcp.git
cd kuka-engineering-mcp
pip install -e ".[dev]"
pytest -v
```

---

## Available Tools (24 Tools)

### Cross-Platform Offline Tools (9 tools — Windows, Linux, macOS)

| Tool | Read-Only | Description |
| :--- | :---: | :--- |
| `kuka_status` | Yes | Report workspace path, OS mode, installed KUKA launchers, versions, and active processes. |
| `list_projects` | Yes | Discover `.vcmx`, `.wvs`, and `.asz` files inside the workspace (blocks links/traversal). |
| `inspect_sim` | Yes | Read `.vcmx` layout/component metadata, robots, firmware records, options, and embedded KRL paths. |
| `sim_preview` | Yes | Return non-blank embedded TGA preview image from `.vcmx` as PNG. |
| `inspect_sim_io` | Yes | Parse saved `Inputs`/`Outputs` Bool signal maps, port ranges, and PLC labels in `.vcmx`. |
| `inspect_kuka_archive` | Yes | Fast pure-Python inspection of `.asz` archives: PROFINET device/modules, `KRC_IO` ranges, and KRL inventory. |
| `read_krl` | Yes | Read numbered lines of embedded `.src`/`.dat`/`.sub` files from `.vcmx`, `.asz`, or `.wvs`. |
| `search_krl` | Yes | Case-insensitive literal search across embedded KRL files (including comments). |
| `audit_krl_channel` | Yes | Resolve exact PROFINET bit offsets & PLC `%Q`/`%I` addresses for `$IN[ch]`/`$OUT[ch]` and audit static/dynamic KRL conflicts. |

### Windows Read-Only Bridge Tools (8 tools — Windows only)

| Tool | Read-Only | Description |
| :--- | :---: | :--- |
| `search_sim_catalog` | Yes | Search local iiQWorks.Sim eCatalog XML by model, manufacturer, or category. |
| `cockpit_inventory` | Yes | Read local Cockpit app registrations, extensions, and Sim/Cockpit option profiles. |
| `inspect_workvisual` | Yes | Run WorkVisual `wvsr.exe` on a disposable temp copy to read controllers, buses, I/O counts, and KRL. |
| `workvisual_io` | Yes | Query exported WorkVisual I/O links (e.g., `PROFINET`, `$IN[51]`). |
| `check_workvisual_build` | Yes | Run offline `GenerateCode(false)` on a disposable `.wvs` copy and return build errors/warnings. |
| `sim_graphics_health` | Yes | Check `app.config` rendering flags, free RAM, and Windows Event Log GPU/TDR/Sim crash events. |
| `sim_api_status` | Yes | Query an active Sim engine in the current Windows session (skips runner when Sim is closed). |
| `read_sim_signals` | Yes | Read labelled PLC bits from the matching active, paused Sim layout. |

### Windows Mutating / Virtual Commissioning Tools (7 tools — disabled with `--read-only`)

| Tool | Confirmation | Description |
| :--- | :---: | :--- |
| `open_kuka_app` | Explicit request | Launch `sim`, `cockpit`, or `workvisual` cleanly without hardware targets. |
| `create_project_copy` | Optional open | Copy a single `.wvs` or `.vcmx` to a fresh `KUKA-copy-*` folder in workspace. |
| `fetch_sim_robot` | HTTPS pinned | Download one verified KUKA robot `.vcmx` from official `ecat.visualcomponents.net` (no redirects, size + metadata verified). |
| `create_sim_layout` | `confirm=true` | On a blank Sim layout, load a verified robot, bind labelled Bool ports, save `.vcmx`, and record a SHA-256 receipt. |
| `open_sim_layout` | `confirm=true` | Reopen an unchanged MCP-created layout (SHA-256 receipt verified) on a blank Sim instance. |
| `replay_sim_io` | `confirm=true` | Replay bit-string traces on an active, paused MCP layout and restore initial signal values. |
| `test_simulation_cycle` | `confirm=true` | Start and immediately pause an active MCP robot layout to verify simulation readiness. |

---

## Configuration (Environment Variables)

All paths are auto-detected on Windows via Known Folders and version discovery. Override when needed:

| Variable | Description |
| :--- | :--- |
| `KUKA_WORKSPACE` | Default workspace directory (overridden by `--workspace`). |
| `KUKA_RECEIPTS_DIR` | Directory for SHA-256 receipts (defaults to `%LOCALAPPDATA%\kuka-engineering-mcp\sim-receipts`). |
| `KUKA_READ_ONLY` | Set to `1` or `true` to disable mutating/launching tools. |
| `KUKA_SIM_DIR` | Custom iiQWorks.Sim installation folder. |
| `KUKA_WOV_DIR` | Custom WorkVisual installation folder (used to resolve `wvsr.exe` and scripting DLLs). |
| `KUKA_COCKPIT_DIR` | Custom iiQWorks.Cockpit installation folder. |
| `KUKA_CATALOG_PATH` | Custom local `.eCat/catalog.xml` path. |
| `KUKA_IGNORE_DIRS` | Comma-separated extra directory names to skip in `list_projects`. |
| `KUKA_TRUSTED_ROBOTS` | Optional JSON object mapping `{"<sha256>": "<vc_id>"}` for pre-approved local robot `.vcmx` files. |

---

## Security & Architecture Highlights

- **Strict Workspace Containment:** Rejects UNC paths, drive anchors, `..`, NTFS Alternate Data Streams (`:`), Windows reserved device names, hidden directories, symlinks, and NTFS junctions/reparse points.
- **Resource & Bomb Limits:** Hard size limits on archives (512 MiB), ZIP members, streaming gzip decompression (prevents gzip bombs), TGA preview dimensions, and DTD/XXE rejection on all XML inputs.
- **No Arbitrary Script Execution:** C# scripts for WorkVisual and SimScriptRunner are fixed packaged templates populated strictly via JSON-escaped C# literals and strict Pydantic schemas.
- **Offline & Disposable:** WorkVisual runs exclusively on temporary copies and closes without saving; Sim layouts require `confirm=true` plus matching SHA-256 receipts stored outside the workspace.

See [SECURITY.md](SECURITY.md) for the full threat model and reporting instructions.

---

## License

Licensed under the [Apache License, Version 2.0](LICENSE).
