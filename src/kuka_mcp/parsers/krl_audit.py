"""Pure-Python KRL reader, literal searcher, and $IN/$OUT + PROFINET channel conflict auditor."""
from __future__ import annotations

import re

_SIGNAL_DECL_RE = re.compile(
    r"^\s*(?:GLOBAL\s+)?SIGNAL\s+(\S+)\s+\$(IN|OUT)\s*\[\s*(\d+)\s*\](?:\s*TO\s*\$(?:IN|OUT)\s*\[\s*(\d+)\s*\])?",
    re.I,
)
_IO_REF_RE = re.compile(
    r"\$(IN|OUT)\s*\[\s*([^\]]+)\](?:\s*TO\s*\$(?:IN|OUT)\s*\[\s*(\d+)\s*\])?",
    re.I,
)


def read_krl_lines(
    sources: dict[str, str],
    warnings: list[str],
    file: str,
    start: int,
    limit: int,
) -> dict:
    """Read numbered lines from an embedded KRL file by exact path, suffix, or unique basename."""
    key = file.replace("\\", "/").lstrip("/").casefold()
    names = [n for n in sources if n.casefold() == key]
    if not names:
        names = [n for n in sources if n.casefold().endswith("/" + key) or n.split("/")[-1].casefold() == key]
    if len(names) != 1:
        sample = names[:25] if names else list(sources)[:25]
        raise ValueError("Choose a unique program. Matches/Available: " + ", ".join(sample))
    lines = sources[names[0]].splitlines()
    return {
        "file": names[0],
        "warnings": warnings,
        "line_count": len(lines),
        "lines": [
            {"line": i, "text": line[:1000]}
            for i, line in enumerate(lines[start - 1 : start - 1 + limit], start)
        ],
    }


def search_krl_sources(
    sources: dict[str, str],
    warnings: list[str],
    query: str,
    offset: int,
    limit: int,
) -> dict:
    """Case-insensitive literal search across KRL files including comments."""
    total = 0
    rows: list[dict] = []
    needle = query.casefold()
    for name, text in sources.items():
        for i, line in enumerate(text.splitlines(), 1):
            if needle in line.casefold():
                if offset <= total < offset + limit:
                    rows.append({"file": name, "line": i, "text": line[:600]})
                total += 1
    return {
        "files_checked": len(sources),
        "warnings": warnings,
        "total": total,
        "offset": offset,
        "items": rows,
    }


def build_plc_mapping_from_asz(profinet: dict, channel: int, plc_start_byte: int) -> dict:
    plc_mapping: dict = {
        "channel": channel,
        "plc_start_byte": plc_start_byte,
        "in_link": None,
        "out_link": None,
        "plc_to_robot_q": None,
        "robot_to_plc_i": None,
        "profinet_device_name": profinet.get("device_name"),
        "profinet_module_bytes": None,
    }
    for mod in profinet.get("modules", []):
        if mod.get("slot") == "2" and mod.get("submodules"):
            plc_mapping["profinet_module_bytes"] = {
                "in_bytes": mod["submodules"][0].get("in_bytes"),
                "out_bytes": mod["submodules"][0].get("out_bytes"),
            }
    for rng in profinet.get("io_ranges", []):
        if rng["krc_start"] <= channel <= rng["krc_end"]:
            bit0 = rng["segment_start_bit"] + (channel - rng["krc_start"])
            byte_off, bit_off = divmod(bit0, 8)
            entry = {
                "bus": rng["bus"],
                "pn_bit_1based": bit0 + 1,
                "byte_offset": byte_off,
                "bit_offset": bit_off,
            }
            if rng["direction"] == "Input":
                plc_mapping["in_link"] = entry
                if rng["bus"] == "PNIO-DEV":
                    plc_mapping["plc_to_robot_q"] = f"%Q{plc_start_byte + byte_off}.{bit_off}"
            else:
                plc_mapping["out_link"] = entry
                if rng["bus"] == "PNIO-DEV":
                    plc_mapping["robot_to_plc_i"] = f"%I{plc_start_byte + byte_off}.{bit_off}"
    return plc_mapping


def build_plc_mapping_from_wvs(ctrl_links: list[dict], channel: int, plc_start_byte: int) -> dict:
    plc_mapping: dict = {
        "channel": channel,
        "plc_start_byte": plc_start_byte,
        "in_link": None,
        "out_link": None,
        "plc_to_robot_q": None,
        "robot_to_plc_i": None,
        "profinet_device_name": None,
        "profinet_module_bytes": None,
    }
    target_in = f"$IN[{channel}]"
    target_out = f"$OUT[{channel}]"
    for row in ctrl_links:
        fr, to = row["from"], row["to"]
        fr_tail, to_tail = fr.split("/")[-1], to.split("/")[-1]
        if target_in in (fr_tail, to_tail):
            other = to if fr_tail == target_in else fr
            m = re.search(r"PROFINET/\d+:\d+:(\d+)", other, re.I)
            if m:
                bit0 = int(m.group(1)) - 1
                byte_off, bit_off = divmod(bit0, 8)
                plc_mapping["in_link"] = {
                    "link": other, "pn_bit_1based": bit0 + 1,
                    "byte_offset": byte_off, "bit_offset": bit_off,
                }
                plc_mapping["plc_to_robot_q"] = f"%Q{plc_start_byte + byte_off}.{bit_off}"
            else:
                plc_mapping["in_link"] = {"link": other}
        if target_out in (fr_tail, to_tail):
            other = to if fr_tail == target_out else fr
            m = re.search(r"PROFINET/\d+:\d+:(\d+)", other, re.I)
            if m:
                bit0 = int(m.group(1)) - 1
                byte_off, bit_off = divmod(bit0, 8)
                plc_mapping["out_link"] = {
                    "link": other, "pn_bit_1based": bit0 + 1,
                    "byte_offset": byte_off, "bit_offset": bit_off,
                }
                plc_mapping["robot_to_plc_i"] = f"%I{plc_start_byte + byte_off}.{bit_off}"
            else:
                plc_mapping["out_link"] = {"link": other}
    return plc_mapping


def audit_channel_sources(
    display_path: str,
    sources: dict[str, str],
    plc_mapping: dict,
    channel: int,
    warnings: list[str],
) -> dict:
    """Scan all KRL sources for SIGNAL ranges, direct $IN/$OUT/OUT_NO references, and dynamic indexing."""
    out_no_re = re.compile(rf"\bOUT_NO\s*(?:=|\s)\s*{channel}\b", re.I)
    signal_declarations: list[dict] = []
    direct_references: list[dict] = []
    indirect_exprs: dict[str, list[str]] = {}

    for fname, text in sorted(sources.items()):
        for lineno, raw_line in enumerate(text.splitlines(), 1):
            code = raw_line.split(";")[0].strip()
            if not code:
                continue
            sm = _SIGNAL_DECL_RE.match(code)
            if sm:
                sig_name, kind, lo, hi = (
                    sm.group(1),
                    sm.group(2).upper(),
                    int(sm.group(3)),
                    int(sm.group(4) or sm.group(3)),
                )
                if lo <= channel <= hi:
                    signal_declarations.append({
                        "file": fname, "line": lineno, "signal": sig_name,
                        "direction": f"${kind}", "range": [lo, hi], "text": code[:200],
                    })
                    continue
            for kind, expr, hi_s in _IO_REF_RE.findall(code):
                expr_clean = expr.strip()
                if expr_clean.isdigit():
                    lo = int(expr_clean)
                    hi = int(hi_s) if hi_s else lo
                    if lo <= channel <= hi:
                        direct_references.append({
                            "file": fname, "line": lineno, "direction": f"${kind.upper()}",
                            "range": [lo, hi], "text": code[:200],
                        })
                else:
                    key = f"${kind.upper()}[{expr_clean}]"
                    locs = indirect_exprs.setdefault(key, [])
                    if len(locs) < 3:
                        locs.append(f"{fname}:{lineno}")
            if out_no_re.search(code):
                direct_references.append({
                    "file": fname, "line": lineno, "direction": "OUT_NO",
                    "range": [channel, channel], "text": code[:200],
                })

    static_conflicts = len(signal_declarations) + len(direct_references)
    return {
        "path": display_path,
        "files_scanned": len(sources),
        "plc_mapping": plc_mapping,
        "signal_declarations": signal_declarations[:50],
        "direct_references": direct_references[:50],
        "static_conflict_count": static_conflicts,
        "no_static_conflict": static_conflicts == 0,
        "indirect_expression_count": len(indirect_exprs),
        "indirect_samples": [
            {"expr": k, "locations": v} for k, v in sorted(indirect_exprs.items())[:25]
        ],
        "warnings": warnings,
    }
