# Security Policy

## Scope & Threat Model

`kuka-engineering-mcp` is designed as a **local-only stdio MCP server** for offline engineering inspection and isolated simulation.

### Security Controls Built In

1. **No Network Listener:** Uses `stdio` transport exclusively. The only outbound network call is `fetch_sim_robot`, which is pinned strictly to `https://ecat.visualcomponents.net/elib/*.vcmx` with redirects disabled, exact `FileSize` verification, and XML metadata cross-checking.
2. **Workspace Isolation:** All project paths must be workspace-relative. UNC paths, drive roots, `..`, NTFS Alternate Data Streams (`:`), reserved Windows device names, hidden directories, symlinks, and NTFS reparse points/junctions are rejected.
3. **Untrusted Input Hardening:**
   - XML parsing rejects `<!DOCTYPE` declarations (XXE mitigation).
   - ZIP and gzip readers enforce streaming byte caps (ZIP/gzip bomb mitigation).
   - MCP server instructions explicitly treat project names, metadata, and KRL comments as untrusted data (prompt-injection mitigation).
4. **No Arbitrary Code Execution in Bridges:** C# scripts executed by `wvsr.exe` and `SimScriptRunner.exe` are fixed packaged templates. All parameters are validated via strict Pydantic models and encoded via `json.dumps(..., ensure_ascii=True)`.
5. **Hardware & Data Safety:**
   - Zero live PLC or physical robot controller connectivity.
   - WorkVisual always operates on disposable temporary copies and closes without saving.
   - Mutating Sim operations require `confirm=true`, refuse to overwrite non-empty/modified layouts, and verify SHA-256 receipts stored outside the workspace.
   - Pass `--read-only` (or `KUKA_READ_ONLY=1`) to remove all launching, download, and mutating tools entirely.

### Operational Cautions for Users

- Opening a `.vcmx` or `.wvs` file in desktop KUKA applications (`open_copy=true`, `inspect_workvisual`, `check_workvisual_build`, or Sim API calls) invokes vendor runtimes that may execute embedded project/model scripts. **Only inspect or open `.wvs`/`.vcmx` files from trusted sources** when using the Windows desktop bridges.
- For untrusted archives, run with `--read-only` and stick to the pure-Python offline parsers (`inspect_sim`, `inspect_sim_io`, `inspect_kuka_archive`, `read_krl`, `search_krl`, `audit_krl_channel`).

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities. Instead, use GitHub's private **Report a vulnerability** (Security Advisories) feature on this repository and include reproduction steps and impact details.
