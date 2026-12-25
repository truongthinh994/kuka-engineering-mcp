"""Command-line entry point for kuka-engineering-mcp."""
from __future__ import annotations

import argparse
from pathlib import Path

from kuka_mcp import __version__
from kuka_mcp.config import RuntimeConfig
from kuka_mcp.server import create_server


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kuka-engineering-mcp",
        description="Unofficial safety-first MCP server for KUKA KRL, WorkVisual, and iiQWorks.Sim workflows.",
    )
    parser.add_argument(
        "--workspace",
        type=Path,
        default=None,
        help="Root directory containing KUKA projects (.vcmx, .wvs, .asz). Defaults to KUKA_WORKSPACE or cwd.",
    )
    parser.add_argument(
        "--receipts-dir",
        type=Path,
        default=None,
        help="Directory for SHA-256 receipts of MCP-created Sim layouts. Defaults to KUKA_RECEIPTS_DIR or user AppData.",
    )
    parser.add_argument(
        "--read-only",
        action="store_true",
        default=None,
        help="Disable app launching, downloads, and Sim layout mutations even on Windows.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    config = RuntimeConfig.from_environment(
        workspace=args.workspace,
        receipts_dir=args.receipts_dir,
        read_only=args.read_only,
    )
    if not config.workspace.is_dir():
        raise SystemExit(f"Workspace directory does not exist: {config.workspace}")
    server = create_server(config)
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
