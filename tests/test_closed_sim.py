"""Offline regression tests ensuring closed Sim never spawns VisualComponents.Engine.exe."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from kuka_mcp.bridges import sim_bridge, win_env
from kuka_mcp.config import RuntimeConfig
from kuka_mcp.server import create_server


@unittest.skipUnless(sys.platform == "win32", "Windows Sim session bridge tests require Windows")
class ClosedSimTests(unittest.TestCase):
    def setUp(self) -> None:
        import win32ts  # type: ignore[import-untyped]

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.workspace = root / "ws"
        self.receipts = root / "receipts"
        self.sim_dir = root / "Sim"
        self.workspace.mkdir()
        self.receipts.mkdir()
        self.sim_dir.mkdir()

        self.cfg = RuntimeConfig(
            workspace=self.workspace,
            receipts_dir=self.receipts,
            read_only=False,
            sim_dir=self.sim_dir,
        )
        self.mcp = create_server(self.cfg)
        self.tools = {t.name: t for t in self.mcp._tool_manager.list_tools()}

        self.session = win32ts.ProcessIdToSessionId(os.getpid())
        self.procs = patch.object(
            win32ts,
            "WTSEnumerateProcesses",
            return_value=[
                (self.session + 1, 100, "VisualComponents.Engine.exe", None),
                (self.session, 101, "VisualComponents.Engine.Launcher.exe", None),
            ],
        )
        self.procs_mock = self.procs.start()
        self.addCleanup(self.procs.stop)

        self.runner = patch.object(
            sim_bridge,
            "run_sim_script",
            side_effect=AssertionError("Unexpected SimScriptRunner launch"),
        )
        self.runner_mock = self.runner.start()
        self.addCleanup(self.runner.stop)

    def test_closed_status_does_not_launch_engine(self) -> None:
        status = self.tools["sim_api_status"].fn()
        self.assertFalse(status["engine_active"])
        self.assertFalse(status["api_ready"])
        self.assertFalse(status["running"])
        self.runner_mock.assert_not_called()

    def test_existing_session_status_queries_runner(self) -> None:
        self.procs_mock.return_value = [(self.session, 200, "VisualComponents.Engine.exe", None)]
        self.runner_mock.side_effect = None
        self.runner_mock.return_value = "demo.vcmx|False|True|2"
        with patch.object(win_env, "app_environment", return_value={}):
            status = self.tools["sim_api_status"].fn()
        self.assertTrue(status["engine_active"])
        self.assertTrue(status["api_ready"])
        self.assertTrue(status["running"])
        self.assertEqual(status["components_including_internal"], 2)
        self.runner_mock.assert_called_once()


if __name__ == "__main__":
    unittest.main()
