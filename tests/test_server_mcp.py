"""End-to-end MCP stdio integration tests on synthetic fixtures (no KUKA installation required)."""
from __future__ import annotations

import asyncio
import base64
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from tests.test_parsers_and_audit import make_synthetic_asz, make_synthetic_vcmx

SRC_DIR = str((Path(__file__).resolve().parents[1] / "src").resolve())


class McpStdioIntegrationTests(unittest.TestCase):
    def test_stdio_handshake_and_tools_in_read_only_mode(self) -> None:
        asyncio.run(self._run_stdio_scenario())

    async def _run_stdio_scenario(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            ws = base / "workspace"
            rcpt = base / "receipts"
            ws.mkdir()
            make_synthetic_vcmx(ws / "sample_cell.vcmx")
            make_synthetic_asz(ws / "controller_backup.asz")

            env = {**os.environ, "PYTHONPATH": SRC_DIR}
            params = StdioServerParameters(
                command=sys.executable,
                args=[
                    "-B", "-X", "utf8", "-m", "kuka_mcp.cli",
                    "--workspace", str(ws),
                    "--receipts-dir", str(rcpt),
                    "--read-only",
                ],
                cwd=str(ws),
                env=env,
            )
            async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
                init = await session.initialize()
                self.assertEqual(init.serverInfo.name, "kuka-engineering-mcp")
                self.assertEqual(init.serverInfo.version, "1.2.0")

                tools = {t.name: t for t in (await session.list_tools()).tools}
                # Under --read-only, mutating tools must NOT be registered.
                self.assertNotIn("open_kuka_app", tools)
                self.assertNotIn("create_sim_layout", tools)
                self.assertNotIn("replay_sim_io", tools)
                for core in (
                    "kuka_status", "list_projects", "inspect_sim", "sim_preview",
                    "inspect_sim_io", "inspect_kuka_archive", "read_krl", "search_krl",
                    "audit_krl_channel",
                ):
                    self.assertIn(core, tools)
                    self.assertTrue(tools[core].annotations.readOnlyHint)

                async def call(tool: str, **kwargs):
                    res = await session.call_tool(tool, kwargs)
                    self.assertFalse(res.isError, (tool, str(res.content)[:500]))
                    return res.structuredContent or json.loads(res.content[0].text)

                status = await call("kuka_status")
                self.assertTrue(status["read_only"])
                self.assertEqual(status["version"], "1.2.0")

                projects = await call("list_projects")
                self.assertEqual(
                    [item["path"] for item in projects["items"]],
                    ["controller_backup.asz", "sample_cell.vcmx"],
                )

                sim = await call("inspect_sim", path="sample_cell.vcmx")
                self.assertEqual(sim["robots"][0]["model"], "DemoBot 10")

                preview = await session.call_tool("sim_preview", {"path": "sample_cell.vcmx"})
                self.assertFalse(preview.isError)
                self.assertTrue(base64.b64decode(preview.content[0].data).startswith(b"\x89PNG\r\n"))

                audit = await call("audit_krl_channel", path="controller_backup.asz", channel=5, plc_start_byte=100)
                self.assertEqual(audit["plc_mapping"]["plc_to_robot_q"], "%Q100.4")
                self.assertFalse(audit["no_static_conflict"])

                bad = await session.call_tool("inspect_sim", {"path": "../escape.vcmx"})
                self.assertTrue(bad.isError)


if __name__ == "__main__":
    unittest.main()
