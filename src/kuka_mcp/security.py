"""Path containment, anti-junction, XML/XXE, ZIP/Gzip bomb, and receipt security guards."""
from __future__ import annotations

import gzip
import hashlib
import io
import re
import zipfile
from pathlib import Path, PureWindowsPath
from xml.etree import ElementTree as ET

MB = 1024 * 1024
MAX_PROJECT_BYTES = 512 * MB
MCP_LAYOUT_DIR_RE = re.compile(r"^Sim-MCP-[a-z0-9_]{8}$")
SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")

_WINDOWS_RESERVED = frozenset({
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
})


def _is_reserved_name(part: str) -> bool:
    stem = part.split(".", 1)[0].upper()
    if stem in _WINDOWS_RESERVED:
        return True
    checker = getattr(PureWindowsPath(part), "is_reserved", None)
    return bool(checker()) if callable(checker) else False


def is_reparse_or_link(path: Path) -> bool:
    """Detect symlinks on all platforms and NTFS junctions/reparse points on Windows."""
    try:
        st = path.lstat()
    except OSError:
        return False
    if path.is_symlink():
        return True
    attrs = getattr(st, "st_file_attributes", 0)
    return bool(attrs & 0x400)


def resolve_project_path(root: Path, name: str, *suffixes: str) -> Path:
    """Resolve a workspace-relative project file while blocking traversal, UNC, ADS, and links."""
    rel = PureWindowsPath(name)
    allowed = tuple(s.lower() for s in suffixes)
    if (
        not name
        or not rel.parts
        or rel.anchor
        or ":" in name
        or ".." in rel.parts
        or any(
            part.startswith(".") or part.endswith((" ", ".")) or _is_reserved_name(part)
            for part in rel.parts
        )
        or (allowed and rel.suffix.lower() not in allowed)
    ):
        raise ValueError("Use a relative project path from list_projects.")

    resolved_root = root.resolve()
    current = resolved_root
    for part in rel.parts:
        current = current / part
        if is_reparse_or_link(current):
            raise ValueError("Links and reparse points are not supported.")

    resolved = current.resolve()
    if not resolved.is_relative_to(resolved_root) or not resolved.is_file():
        raise ValueError("Expected a project file within the configured workspace.")
    if resolved.stat().st_size > MAX_PROJECT_BYTES:
        raise ValueError("Project exceeds the 512 MiB limit.")
    return resolved


def safe_receipt_path(receipts_dir: Path, layout_dir_name: str) -> Path:
    """Return a verified receipt file path inside receipts_dir without relying on workspace root."""
    if not MCP_LAYOUT_DIR_RE.fullmatch(layout_dir_name):
        raise ValueError("Expected an MCP-created layout directory name.")
    receipts_dir.mkdir(parents=True, exist_ok=True)
    if is_reparse_or_link(receipts_dir):
        raise ValueError("Linked receipt directory is not allowed.")
    resolved_dir = receipts_dir.resolve()
    receipt = resolved_dir / f"{layout_dir_name}.sha256"
    if receipt.exists() and is_reparse_or_link(receipt):
        raise ValueError("Linked receipt file is not allowed.")
    if not receipt.resolve().is_relative_to(resolved_dir):
        raise ValueError("Receipt path escaped receipts directory.")
    return receipt


def limited_file(path: Path, maximum: int = 8 * MB) -> bytes:
    """Read at most `maximum` bytes from a local file."""
    with path.open("rb") as stream:
        data = stream.read(maximum + 1)
    if len(data) > maximum:
        raise ValueError(f"{path.name} exceeds the {maximum} byte reader limit.")
    return data


def safe_xml(data: bytes) -> ET.Element:
    """Parse XML while rejecting DTD/ENTITY declarations (XXE mitigation)."""
    if b"<!DOCTYPE" in data.replace(b"\0", b"").upper():
        raise ValueError("DTD declarations are not supported.")
    return ET.fromstring(data)


def safe_zip_member(archive: zipfile.ZipFile, name: str, maximum: int = 2 * MB) -> bytes:
    """Read a ZIP member with both declared-size and streaming decompressed-size limits."""
    info = archive.getinfo(name)
    if info.file_size > maximum:
        raise ValueError(f"Oversized project member: {name}")
    with archive.open(name) as stream:
        data = stream.read(maximum + 1)
    if len(data) > maximum:
        raise ValueError(f"Decompressed member exceeds limit: {name}")
    return data


def safe_gzip_decompress(raw: bytes, maximum: int) -> bytes:
    """Decompress gzip bytes with a hard streaming cap to prevent gzip bombs."""
    with gzip.GzipFile(fileobj=io.BytesIO(raw), mode="rb") as stream:
        data = stream.read(maximum + 1)
    if len(data) > maximum:
        raise ValueError(f"Decompressed gzip payload exceeds {maximum} byte limit.")
    return data


def fingerprint(path: Path) -> str:
    """Compute hex SHA-256 digest of a file."""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def paginate(rows: list, offset: int, limit: int) -> dict:
    return {"total": len(rows), "offset": offset, "items": rows[offset : offset + limit]}
