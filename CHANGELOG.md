# Changelog

All notable changes to `kuka-engineering-mcp` are documented in this file.

## [1.2.0] - 2026-12-25

### Added
- Packaged as an installable Python distribution (`kuka-engineering-mcp`) with `uvx` / CLI entry points (`--workspace`, `--receipts-dir`, `--read-only`, `--version`) and Official MCP Registry `server.json`.
- Cross-platform pure-Python mode (Windows, Linux, macOS) exposing 9 offline tools (`kuka_status`, `list_projects`, `inspect_sim`, `sim_preview`, `inspect_sim_io`, `inspect_kuka_archive`, `read_krl`, `search_krl`, `audit_krl_channel`).
- Dynamic Windows KUKA installation discovery (`KUKA_SIM_DIR`, `KUKA_WOV_DIR`, `KUKA_COCKPIT_DIR`, `KUKA_CATALOG_PATH`) and dynamic `#r` DLL path injection into packaged `.csx` templates.
- Full synthetic test suite (`tests/test_security.py`, `tests/test_parsers_and_audit.py`, `tests/test_closed_sim.py`, `tests/test_server_mcp.py`) and cross-platform GitHub Actions CI.

### Security
- Added streaming byte cap (`safe_gzip_decompress`) to `.asz` extraction to prevent gzip bombs.
- Moved `sim-receipts` storage out of package source directory into user AppData / `KUKA_RECEIPTS_DIR` with dedicated symlink/junction verification.
- Removed hardcoded personal lab SHA-256 robot allowlist (`TRUSTED` now defaults to empty and supports opt-in `KUKA_TRUSTED_ROBOTS`).
- Resolved `powershell.exe` via Windows System32 directory in `sim_graphics_health`.
