"""Synthetic unit tests for .vcmx, .asz, PROFINET mapping, and KRL channel auditing."""
from __future__ import annotations

import base64
import gzip
import io
import tempfile
import unittest
import zipfile
from pathlib import Path

from PIL import Image as PILImage

from kuka_mcp.parsers.asz import parse_asz_archive, summarize_asz_archive
from kuka_mcp.parsers.krl_audit import (
    audit_channel_sources,
    build_plc_mapping_from_asz,
    build_plc_mapping_from_wvs,
    read_krl_lines,
    search_krl_sources,
)
from kuka_mcp.parsers.vcmx import (
    extract_sim_preview_png,
    inspect_sim_file,
    inspect_sim_io_file,
    read_vcmx_krl_sources,
)


def make_synthetic_vcmx(path: Path, blank_preview: bool = False) -> None:
    rsc = (
        'Node "rSimResource"\n'
        '{\n'
        'Name "DemoBot 10"\n'
        'Functionality "rSimBoolSignalMap"\n'
        'Name "Inputs"\n'
        'StartIndex 1\n'
        'Ports 8192\n'
        'Description 1\n{\nPLC %Q46.0\n}\n'
        'Signal 1 10 "in1"\n'
        '\nFunctionality "rSimBoolSignalMap"\n'
        'Name "Outputs"\n'
        'StartIndex 1\n'
        'Ports 8192\n'
        'Description 3\n{\nPLC %I46.2\n}\n'
        'Signal 3 11 "out3"\n'
        '}\n'
    )
    gen_record = base64.b64encode(b"DetectionRevision: 1,KUKA,DemoBot 10,Robot,KRC5,8.7.7,OK").decode()
    opts = base64.b64encode(b"PROFINET MS 6.0").decode()
    gen_xml = (
        f"<Info><RobotGenerationDetector>{gen_record}</RobotGenerationDetector>"
        f"<OptionsListDetector>{opts}</OptionsListDetector></Info>"
    )
    img = PILImage.new("RGB", (16, 16), (10, 20, 30))
    if not blank_preview:
        img.putpixel((0, 0), (240, 120, 40))
    tga_buf = io.BytesIO()
    img.save(tga_buf, format="TGA")

    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr(
            "model.xml",
            '<Model><Prop name="Name">DemoBot 10</Prop><Prop name="Manufacturer">KUKA</Prop>'
            '<Prop name="ModelType">Layout</Prop></Model>',
        )
        z.writestr("layout.rsc", rsc)
        z.writestr("PackFolder/LayoutItem_ProjectBag/Controller/GenerationInfo.xml", gen_xml)
        z.writestr("layout_icon_preview.tga", tga_buf.getvalue())
        z.writestr("KRC/R1/Program/main.src", "DEF main()\n  WAIT FOR $IN[1]\nEND\n")


def _asz_entry(rel_path: str, payload: bytes, compressed: bool = True) -> bytes:
    data = gzip.compress(payload) if compressed else payload
    header = b"ExternalFiles\\" + rel_path.replace("/", "\\").encode("latin1")
    return header + bytes([1 if compressed else 0]) + len(data).to_bytes(4, "little") + data


def make_synthetic_asz(path: Path, include_gzip_bomb: bool = False) -> None:
    pnio_driver = b'<Root><PROFINET PNIODeviceName="krc-demo-01" DeviceID="0x0010"/></Root>'
    pndev1 = (
        b'<Root><Module Number="2" ModuleIdentNumber="0x100">'
        b'<Submodule Number="1" SubmoduleIdentNumber="0x1" InDataLen="64" OutDataLen="64"/>'
        b"</Module></Root>"
    )
    krc_io = (
        b"<Root>"
        b'<ProcessData>'
        b'<Segment segmentID="1" drvName="PNIO" busInstanceName="PNIO-DEV" byteOffset="0" byteSize="64"/>'
        b"</ProcessData>"
        b"<Mapping>"
        b'<Input><Digital><In segmentID="1" krcStartIndex="1">'
        b'<Start segmentByteOffset="0" segmentBitOffset="0"/>'
        b'<End segmentByteOffset="7" segmentBitOffset="7"/>'
        b"</In></Digital></Input>"
        b'<Output><Digital><Out segmentID="1" krcStartIndex="1">'
        b'<Start segmentByteOffset="0" segmentBitOffset="0"/>'
        b'<End segmentByteOffset="7" segmentBitOffset="7"/>'
        b"</Out></Digital></Output>"
        b"</Mapping></Root>"
    )
    config_dat = (
        b"DEFDAT $CONFIG\n"
        b"SIGNAL GRIPPER_CMD $OUT[5] TO $OUT[6]\n"
        b"; $IN[12] comment must be ignored\n"
        b"ENDDAT\n"
    )
    cell_src = (
        b"DEF CELL()\n"
        b"  IF $IN[5] THEN\n"
        b"    $OUT[IDX] = TRUE\n"
        b"  ENDIF\n"
        b"END\n"
    )
    parts = [
        b"ASZ_SYNTHETIC_HEADER\x00\x00",
        _asz_entry("Config/User/Common/PNIODriver.xml", pnio_driver, compressed=True),
        _asz_entry("Config/User/Common/pndev1.xml", pndev1, compressed=False),
        _asz_entry("Config/User/Common/KRC_IO.xml", krc_io, compressed=True),
        _asz_entry("KRC/STEU/Mada/$config.dat", config_dat, compressed=True),
        _asz_entry("KRC/R1/Program/cell.src", cell_src, compressed=True),
    ]
    if include_gzip_bomb:
        parts.append(_asz_entry("KRC/R1/Program/bomb.src", b"A" * (3 * 1024 * 1024), compressed=True))
    path.write_bytes(b"".join(parts))


class ParserAndAuditTests(unittest.TestCase):
    def test_vcmx_inspection_io_preview_and_krl(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            vcmx = Path(td) / "cell.vcmx"
            make_synthetic_vcmx(vcmx, blank_preview=False)

            info = inspect_sim_file(vcmx, "cell.vcmx")
            self.assertEqual(info["kind"], "layout")
            self.assertEqual(info["robots"][0]["model"], "DemoBot 10")
            self.assertEqual(info["robots"][0]["software_version"], "8.7.7")
            self.assertEqual(info["krl_files"], ["KRC/R1/Program/main.src"])

            io_info = inspect_sim_io_file(vcmx, "cell.vcmx")
            self.assertEqual(len(io_info["maps"]), 2)
            self.assertEqual(io_info["maps"][0]["signals"][0], {"port": 1, "label": "PLC %Q46.0"})
            self.assertEqual(io_info["maps"][1]["signals"][0], {"port": 3, "label": "PLC %I46.2"})

            png = extract_sim_preview_png(vcmx)
            self.assertTrue(png.startswith(b"\x89PNG\r\n"))

            sources, notes = read_vcmx_krl_sources(vcmx)
            self.assertEqual(notes, [])
            read = read_krl_lines(sources, notes, "main.src", start=1, limit=10)
            self.assertEqual(read["line_count"], 3)
            found = search_krl_sources(sources, notes, "wait for", offset=0, limit=10)
            self.assertEqual(found["total"], 1)

            blank = Path(td) / "blank.vcmx"
            make_synthetic_vcmx(blank, blank_preview=True)
            with self.assertRaisesRegex(ValueError, "blank"):
                extract_sim_preview_png(blank)

    def test_asz_parser_profinet_audit_and_gzip_cap(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            asz = Path(td) / "backup.asz"
            make_synthetic_asz(asz, include_gzip_bomb=True)

            arc = parse_asz_archive(asz, "backup.asz")
            summary = summarize_asz_archive(arc)
            self.assertEqual(summary["profinet"]["device_name"], "krc-demo-01")
            self.assertEqual(summary["krl_file_count"], 2)
            self.assertTrue(any("bomb.src" in w for w in summary["warnings"]))

            # Channel 5 -> bit0 = 4 -> byte 0, bit 4 -> %Q100.4 / %I100.4
            mapping_ch5 = build_plc_mapping_from_asz(arc["profinet"], channel=5, plc_start_byte=100)
            self.assertEqual(mapping_ch5["plc_to_robot_q"], "%Q100.4")
            self.assertEqual(mapping_ch5["robot_to_plc_i"], "%I100.4")

            audit_ch5 = audit_channel_sources("backup.asz", arc["krl_sources"], mapping_ch5, 5, arc["warnings"])
            self.assertFalse(audit_ch5["no_static_conflict"])
            self.assertEqual(len(audit_ch5["signal_declarations"]), 1)
            self.assertEqual(len(audit_ch5["direct_references"]), 1)
            self.assertEqual(audit_ch5["indirect_expression_count"], 1)

            # Channel 12 only appears inside a KRL comment -> no static conflict!
            mapping_ch12 = build_plc_mapping_from_asz(arc["profinet"], channel=12, plc_start_byte=100)
            self.assertEqual(mapping_ch12["plc_to_robot_q"], "%Q101.3")
            audit_ch12 = audit_channel_sources("backup.asz", arc["krl_sources"], mapping_ch12, 12, [])
            self.assertTrue(audit_ch12["no_static_conflict"])

    def test_wvs_link_plc_mapping(self) -> None:
        links = [
            {"controller": 1, "from": "KRC/$IN[9]", "to": "PROFINET/1:1:9"},
            {"controller": 1, "from": "PROFINET/1:1:9", "to": "KRC/$OUT[9]"},
        ]
        m = build_plc_mapping_from_wvs(links, channel=9, plc_start_byte=200)
        self.assertEqual(m["plc_to_robot_q"], "%Q201.0")
        self.assertEqual(m["robot_to_plc_i"], "%I201.0")


if __name__ == "__main__":
    unittest.main()
