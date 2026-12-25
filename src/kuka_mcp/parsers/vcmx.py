"""Pure-Python read-only parser for KUKA iiQWorks.Sim / Visual Components .vcmx files."""
from __future__ import annotations

import base64
import io
import re
import zipfile
from pathlib import Path

from PIL import Image as PILImage

from kuka_mcp.security import MB, safe_xml, safe_zip_member


def krl_members(archive: zipfile.ZipFile) -> list[str]:
    """Return embedded KRL source paths stored inside a .vcmx archive."""
    return [
        s for s in archive.namelist()
        if "/program/" in s.lower() and s.lower().endswith((".src", ".dat", ".sub"))
    ]


def parse_sim_io_maps(data: bytes) -> list[dict]:
    """Parse both compact component syntax and expanded V5 layout syntax for Bool signal maps."""
    raw = data.decode("utf-8", "replace").replace("\r", "")
    markers = re.compile(r'(?m)^Node "rSimResource"\n|^Functionality "rSimBoolSignalMap"\n')
    resource = None
    found: list[dict] = []
    for token in markers.finditer(raw):
        start = token.end()
        if token.group().startswith("Node"):
            m = re.search(r'(?m)^Name "([^"\n]{1,256})"', raw[start : start + 2048])
            resource = m[1] if m else None
            continue
        end = raw.find('\nFunctionality "', start)
        block = raw[start : min(start + 1_048_576, end if end >= 0 else len(raw))]
        name = re.search(r'(?m)^(?:Name | +Name "Name"\n +Value )"(Inputs|Outputs)"', block[:1024])
        if not name:
            continue

        def number(field: str, chunk: str = block) -> int | None:
            match = re.search(
                r'(?m)^(?:' + field + r' +| +Name "' + field + r'"\n +Value +)([0-9]{1,6})',
                chunk[:8192],
            )
            return int(match[1]) if match else None

        labels = {
            int(m[1]): m[2]
            for m in re.finditer(r"(?m)^Description (\d{1,6})\n\{\n([^\n]{1,128})\n\}", block)
        }
        ports = [int(m[1]) for m in re.finditer(r'(?m)^Signal (\d{1,6}) \d+ "', block)]
        found.append({
            "resource": resource,
            "group": name[1],
            "start": number("StartIndex"),
            "count": number("Ports"),
            "assigned": len(ports),
            "signals": [{"port": p, "label": labels.get(p)} for p in ports[:256]],
        })
        if len(found) >= 128:
            break
    return found


def inspect_sim_file(path: Path, display_path: str) -> dict:
    """Inspect a .vcmx layout or component completely offline."""
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        result: dict = {
            "path": display_path,
            "kind": "layout" if "layout.rsc" in names else "component",
            "entries": len(names),
            "krl_files": krl_members(z)[:300],
            "robots": [],
            "has_embedded_wvs": any(s.lower().endswith(".wvs") for s in names),
        }
        if "model.xml" in names:
            result["model"] = {
                n.get("name"): (n.text or "")[:256]
                for n in safe_xml(safe_zip_member(z, "model.xml")).iter()
                if n.get("name") in {
                    "Name", "ModelType", "Type", "Manufacturer",
                    "VCID", "DetailedRevision", "Reach", "MaxPayLoad", "MaxPayload",
                }
            }
        if "package.dat" in names:
            result["packaged_components"] = [
                n.get("ecat") for n in safe_xml(safe_zip_member(z, "package.dat")).findall("File")
            ][:300]
        resource = result["kind"] + ".rsc"
        if resource in names and z.getinfo(resource).file_size <= 32 * MB:
            result["resources"] = [
                s.decode("utf-8", "replace")
                for s in re.findall(
                    rb'Node "rSimResource"\s*{\s*(?:(?:ProductFamily|AuthoringHash) [^\n]{1,1024}\n\s*){0,2}Name "([^"\n]{1,256})"',
                    safe_zip_member(z, resource, 32 * MB),
                )[:300]
            ]
        records = sorted(s for s in names if s.lower().endswith("/generationinfo.xml"))
        primary = [s for s in records if s.lower().startswith("packfolder/layoutitem_projectbag/")]
        for key in (primary or records)[:32]:
            data = safe_xml(safe_zip_member(z, key))

            def decoded(tag: str, node=data) -> str:
                return base64.b64decode(node.findtext(tag) or "").decode("utf-8", "replace").strip()

            record = decoded("RobotGenerationDetector")
            fields = record.split(",", 6)
            robot: dict = {
                "entry": key,
                "generation_record": record[:1000],
                "project_options": decoded("OptionsListDetector")[:4000],
            }
            if len(fields) == 7 and fields[0].startswith("DetectionRevision: 1") and fields[3] == "Robot":
                robot.update(model=fields[2], software_version=fields[5])
            result["robots"].append(robot)
        return result


def inspect_sim_io_file(path: Path, display_path: str) -> dict:
    """Read saved Inputs/Outputs Bool maps, ports, and labels from a .vcmx."""
    with zipfile.ZipFile(path) as z:
        key = "layout.rsc" if "layout.rsc" in z.namelist() else "component.rsc"
        if key not in z.namelist():
            raise ValueError("Archive does not contain layout.rsc or component.rsc.")
        return {
            "path": display_path,
            "kind": key.split(".")[0],
            "live": False,
            "maps": parse_sim_io_maps(safe_zip_member(z, key, 32 * MB)),
        }


def extract_sim_preview_png(path: Path) -> bytes:
    """Extract a non-blank embedded TGA preview from a .vcmx and return PNG bytes."""
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        for key in (
            "layout_icon_preview.tga",
            "component_icon_preview.tga",
            "layout_icon.tga",
            "component_icon.tga",
        ):
            if key not in names:
                continue
            with PILImage.open(io.BytesIO(safe_zip_member(z, key, 16 * MB)), formats=("TGA",)) as icon:
                if icon.width * icon.height > 4_194_304:
                    raise ValueError("Preview exceeds image limit.")
                if len(icon.convert("RGB").getcolors(1) or []) == 1:
                    continue
                out = io.BytesIO()
                icon.save(out, format="PNG")
                return out.getvalue()
        raise ValueError("No usable embedded preview. The saved images are missing or blank.")


def read_vcmx_krl_sources(path: Path) -> tuple[dict[str, str], list[str]]:
    """Extract embedded KRL source files from a .vcmx archive."""
    with zipfile.ZipFile(path) as z:
        sources: dict[str, str] = {}
        notes: list[str] = []
        total = 0
        for name in krl_members(z):
            size = z.getinfo(name).file_size
            if size > 2 * MB or total + size > 12 * MB or len(sources) >= 500:
                notes.append("Skipped one or more KRL files due to size limits.")
                break
            data = safe_zip_member(z, name)
            total += len(data)
            try:
                sources[name] = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                sources[name] = data.decode("cp1252", "replace")
    return sources, notes
