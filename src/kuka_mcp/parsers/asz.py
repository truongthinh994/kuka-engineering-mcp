"""Pure-Python best-effort read-only parser for KUKA WorkVisual .asz controller archives."""
from __future__ import annotations

import re
import threading
import time
from pathlib import Path

from kuka_mcp.security import MB, limited_file, safe_gzip_decompress, safe_xml

_ASZ_ENTRY_RE = re.compile(rb"ExternalFiles\\([ -~]{1,240}?)(?=[\x00\x01])", re.I)
_XML_TARGETS = ("pniodriver.xml", "pndev1.xml", "krc_io.xml", "krciosignals.xml", "ippnio.xml")


class AszArchiveCache:
    """Thread-safe single-entry TTL cache for parsed .asz archives."""

    def __init__(self, ttl_seconds: float = 300.0) -> None:
        self._lock = threading.Lock()
        self._cache: dict = {}
        self._ttl = ttl_seconds

    def read(self, path: Path, display_path: str) -> dict:
        with self._lock:
            stat = path.stat()
            key = (path, stat.st_mtime_ns, stat.st_size)
            if self._cache.get("key") == key and time.monotonic() < self._cache.get("expires", 0):
                return self._cache["data"]
            data = parse_asz_archive(path, display_path)
            self._cache = {"key": key, "data": data, "expires": time.monotonic() + self._ttl}
            return data


def parse_asz_archive(path: Path, display_path: str) -> dict:
    """Extract KRL sources and PROFINET/KRC_IO XML mappings from a .asz archive with strict caps."""
    blob = limited_file(path, 128 * MB)
    krl_sources: dict[str, str] = {}
    xml_files: dict[str, bytes] = {}
    warnings: list[str] = []
    total_krl = 0
    seen: set[str] = set()

    for m in _ASZ_ENTRY_RE.finditer(blob):
        pos = m.end()
        if pos + 5 > len(blob):
            continue
        comp = blob[pos]
        size = int.from_bytes(blob[pos + 1 : pos + 5], "little")
        if size <= 0 or size > 20 * MB or pos + 5 + size > len(blob):
            continue
        rel = m.group(1).decode("latin1").replace("\\", "/")
        low = rel.lower()
        if low in seen:
            continue

        is_krl = low.endswith((".src", ".dat", ".sub"))
        is_xml = low.endswith(_XML_TARGETS)
        if not (is_krl or is_xml):
            continue

        cap = 2 * MB if is_krl else 8 * MB
        raw = blob[pos + 5 : pos + 5 + size]
        try:
            data = safe_gzip_decompress(raw, cap) if comp else raw
        except ValueError as exc:
            warnings.append(f"Skipped oversized archive member {rel}: {exc}")
            continue
        except Exception:
            continue
        if len(data) > cap:
            warnings.append(f"Skipped oversized archive member: {rel}")
            continue

        seen.add(low)
        if is_krl:
            if total_krl + len(data) > 16 * MB:
                warnings.append(f"Skipped KRL member due to 16 MiB total cap: {rel}")
                continue
            total_krl += len(data)
            try:
                krl_sources[rel] = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                krl_sources[rel] = data.decode("cp1252", "replace")
        else:
            xml_files[low.split("/")[-1]] = data

    profinet: dict = {"device_name": None, "device_id": None, "modules": [], "io_ranges": []}

    if "pniodriver.xml" in xml_files:
        try:
            root = safe_xml(xml_files["pniodriver.xml"])
            pn = root.find(".//PROFINET")
            if pn is not None:
                profinet["device_name"] = pn.get("PNIODeviceName")
                profinet["device_id"] = pn.get("DeviceID")
        except Exception as exc:
            warnings.append(f"PNIODriver.xml parse error: {exc}")

    if "pndev1.xml" in xml_files:
        try:
            root = safe_xml(xml_files["pndev1.xml"])
            for mod in root.findall(".//Module"):
                subs = [
                    {
                        "number": sub.get("Number"),
                        "ident": sub.get("SubmoduleIdentNumber"),
                        "in_bytes": int(sub.get("InDataLen")) if (sub.get("InDataLen") or "").isdigit() else None,
                        "out_bytes": int(sub.get("OutDataLen")) if (sub.get("OutDataLen") or "").isdigit() else None,
                    }
                    for sub in mod.findall("./Submodule")
                ]
                profinet["modules"].append({
                    "slot": mod.get("Number"),
                    "ident": mod.get("ModuleIdentNumber"),
                    "submodules": subs,
                })
        except Exception as exc:
            warnings.append(f"pndev1.xml parse error: {exc}")

    if "krc_io.xml" in xml_files:
        try:
            root = safe_xml(xml_files["krc_io.xml"])
            segments = {}
            for seg in root.findall(".//ProcessData/Segment"):
                sid = seg.get("segmentID")
                if sid is not None:
                    segments[sid] = {
                        "driver": seg.get("drvName"),
                        "bus": seg.get("busInstanceName"),
                        "byte_offset": int(seg.get("byteOffset", "0")),
                        "byte_size": int(seg.get("byteSize", "0")),
                    }
            for direction, tag_name in (("Input", "In"), ("Output", "Out")):
                for item in root.findall(f".//Mapping/{direction}/Digital/{tag_name}"):
                    sid = item.get("segmentID")
                    seg = segments.get(sid, {})
                    st = item.find("./Start")
                    en = item.find("./End")
                    if st is None or en is None:
                        continue
                    krc_start = int(item.get("krcStartIndex", "0"))
                    start_bit = int(st.get("segmentByteOffset", "0")) * 8 + int(st.get("segmentBitOffset", "0"))
                    end_bit = int(en.get("segmentByteOffset", "0")) * 8 + int(en.get("segmentBitOffset", "0"))
                    bit_len = end_bit - start_bit + 1
                    profinet["io_ranges"].append({
                        "direction": direction,
                        "bus": seg.get("bus"),
                        "driver": seg.get("driver"),
                        "krc_start": krc_start,
                        "krc_end": krc_start + bit_len - 1,
                        "bit_length": bit_len,
                        "segment_start_bit": start_bit,
                        "segment_end_bit": end_bit,
                    })
        except Exception as exc:
            warnings.append(f"KRC_IO.xml parse error: {exc}")

    return {
        "path": display_path,
        "krl_sources": krl_sources,
        "profinet": profinet,
        "warnings": warnings,
    }


def summarize_asz_archive(arc: dict) -> dict:
    krl_names = sorted(arc["krl_sources"].keys())
    key_files = [
        n for n in krl_names
        if n.lower().endswith(("$config.dat", "$machine.dat", "cell.src", "sps.sub"))
    ]
    return {
        "path": arc["path"],
        "profinet": arc["profinet"],
        "krl_file_count": len(krl_names),
        "key_system_files": key_files,
        "krl_sample": krl_names[:40],
        "warnings": arc["warnings"],
    }
