# Contributing to `kuka-engineering-mcp`

Contributions, bug reports, parser improvements, and compatibility reports across WorkVisual / iiQWorks.Sim versions are very welcome!

## Rules for Clean & Legal Contributions

1. **Never commit proprietary KUKA or Visual Components assets:** Do not add real `.vcmx`, `.wvs`, `.asz` files from KUKA eCatalog/exhibitions/customers, vendor DLLs, or licensed manuals. All unit tests must use synthetic fixtures generated in code.
2. **Preserve offline safety guarantees:** Do not add tools that deploy code to physical controllers, write to live PLCs, open network listeners, or bypass `confirm=true` / SHA-256 receipt checks.
3. **Keep pure-Python parsers cross-platform:** Code under `src/kuka_mcp/parsers/` and `src/kuka_mcp/security.py` must import cleanly and pass tests on both Linux and Windows without `pywin32`.

## Development Setup

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate
pip install -e ".[dev]"
ruff check src tests
pytest -v
```

## Pull Request Checklist

- [ ] Unit tests added or updated using synthetic fixtures (pass on both Ubuntu and Windows CI).
- [ ] `ruff check src tests` passes with zero warnings.
- [ ] Security invariants (path containment, XML/ZIP/gzip limits, no hardcoded personal paths) preserved.
- [ ] `README.md` / `CHANGELOG.md` updated if tool signatures or environment variables change.
