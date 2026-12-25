"""Synthetic security, validation, and dynamic script rendering tests."""
from __future__ import annotations

import gzip
import io
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path, PureWindowsPath
from xml.etree import ElementTree as ET

from kuka_mcp.bridges.sim_bridge import (
    Binding,
    download_ecatalog_vcmx,
    load_template,
    render_sim_script,
    validate_bindings,
)
from kuka_mcp.bridges.wov_bridge import render_wov_script
from kuka_mcp.security import (
    resolve_project_path,
    safe_gzip_decompress,
    safe_receipt_path,
    safe_xml,
    safe_zip_member,
)


class SecurityTests(unittest.TestCase):
    def test_rejects_unsafe_project_paths(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            valid = root / "demo.vcmx"
            valid.write_bytes(b"ok")
            self.assertEqual(resolve_project_path(root, "demo.vcmx", ".vcmx"), valid.resolve())

            bad_paths = [
                "",
                "../outside.vcmx",
                r"\\server\share\model.vcmx",
                r"C:\temp\model.vcmx",
                "demo.vcmx:ads.vcmx",
                ".hidden/demo.vcmx",
                "CON.vcmx",
                "NUL.vcmx",
                "demo.vcmx.",
                "demo.vcmx ",
                "demo.txt",
            ]
            for bad in bad_paths:
                with self.subTest(bad=bad):
                    with self.assertRaises(ValueError):
                        resolve_project_path(root, bad, ".vcmx")

    @unittest.skipUnless(sys.platform == "win32", "NTFS junction test is Windows-only")
    def test_rejects_ntfs_junction_escape(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            workspace = base / "workspace"
            outside = base / "outside"
            workspace.mkdir()
            outside.mkdir()
            (outside / "secret.vcmx").write_bytes(b"secret")
            junction = workspace / "link"
            res = subprocess.run(
                ["cmd.exe", "/C", "mklink", "/J", str(junction), str(outside)],
                capture_output=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            try:
                with self.assertRaisesRegex(ValueError, "Links and reparse points"):
                    resolve_project_path(workspace, "link/secret.vcmx", ".vcmx")
            finally:
                junction.rmdir()

    def test_safe_receipt_path_outside_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            receipts = Path(td) / "appdata" / "sim-receipts"
            p = safe_receipt_path(receipts, "Sim-MCP-abcd1234")
            self.assertEqual(p.name, "Sim-MCP-abcd1234.sha256")
            self.assertTrue(p.parent.is_dir())
            for bad in ["../escape", "Sim-MCP-short", "other-dir", "Sim-MCP-ABCDEF12"]:
                with self.subTest(bad=bad):
                    with self.assertRaises(ValueError):
                        safe_receipt_path(receipts, bad)

    def test_safe_xml_rejects_dtd(self) -> None:
        xxe = b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><root>&xxe;</root>'
        with self.assertRaisesRegex(ValueError, "DTD"):
            safe_xml(xxe)
        self.assertEqual(safe_xml(b"<root><item/></root>").tag, "root")

    def test_safe_gzip_blocks_bomb(self) -> None:
        big = b"A" * (128 * 1024)
        compressed = gzip.compress(big, compresslevel=9)
        self.assertLess(len(compressed), 2048)
        self.assertEqual(len(safe_gzip_decompress(compressed, 128 * 1024)), 128 * 1024)
        with self.assertRaisesRegex(ValueError, "exceeds"):
            safe_gzip_decompress(compressed, 4096)

    def test_safe_zip_member_enforces_limit(self) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr("big.txt", b"X" * 8192)
        buf.seek(0)
        with zipfile.ZipFile(buf, "r") as z:
            with self.assertRaisesRegex(ValueError, "Oversized"):
                safe_zip_member(z, "big.txt", maximum=1024)

    def test_ecatalog_url_validation(self) -> None:
        bad_urls = [
            "http://ecat.visualcomponents.net/elib/robot.vcmx",
            "https://evil.example/elib/robot.vcmx",
            "https://ecat.visualcomponents.net/elib/robot.vcmx?x=1",
            "https://ecat.visualcomponents.net/elib/../secret.vcmx",
            "https://ecat.visualcomponents.net/other/robot.vcmx",
            "https://ecat.visualcomponents.net/elib/robot.exe",
        ]
        for url in bad_urls:
            elem = ET.Element("VcmComponent")
            ET.SubElement(elem, "File").text = url
            ET.SubElement(elem, "FileSize").text = "1024"
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    download_ecatalog_vcmx(elem)

    def test_binding_validation_and_dynamic_csx_rendering(self) -> None:
        b1 = Binding(plc="%Q46.0", port=1)
        b2 = Binding(plc="%I46.0", port=1)
        validate_bindings([b1, b2], ["00", "10", "11"])
        with self.assertRaises(ValueError):
            validate_bindings([b1, b1], [])
        with self.assertRaises(ValueError):
            validate_bindings([b1, Binding(plc="%Q46.1", port=1)], [])
        with self.assertRaises(ValueError):
            validate_bindings([b1, b2], ["0"])

        wov_script = render_wov_script("workvisual.csx", PureWindowsPath(r"D:\Custom KUKA\WorkVisual 6.1"))
        self.assertIn('#r "D:/Custom KUKA/WorkVisual 6.1/Kuka.WorkVisual.Scripting.dll"', wov_script)
        self.assertNotIn("@@", wov_script)

        build_script = render_wov_script("workvisual_build.csx", PureWindowsPath(r"D:\Custom KUKA\WorkVisual 6.1"))
        self.assertIn('#r "D:/Custom KUKA/WorkVisual 6.1/Kuka.WorkVisual.Scripting.dll"', build_script)
        self.assertNotIn("@@", build_script)

        sim_script = render_sim_script(
            load_template("sim_io.csx"),
            'KR "Test"',
            None,
            PureWindowsPath(r"D:\Work\layout.vcmx"),
            [b1, b2],
            ["01"],
            system_dll=PureWindowsPath(r"D:\Windows\Microsoft.NET\Framework64\v4.0.30319\System.dll"),
        )
        self.assertIn('#r "D:/Windows/Microsoft.NET/Framework64/v4.0.30319/System.dll"', sim_script)
        self.assertIn(r'string model = "KR \"Test\"";', sim_script)
        self.assertNotIn("@@", sim_script)


if __name__ == "__main__":
    unittest.main()
