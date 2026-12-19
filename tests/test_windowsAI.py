# Copyright (C) 2026 AccessiMind Contributors
# This file is covered by the GNU General Public License version 2 or later.

"""Check that the focus image stays within the verified local helper."""

import importlib.util
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

SOURCE = Path(__file__).resolve().parents[1] / "globalPlugins" / "touchwizAccess" / "windowsAI.py"
SPEC = importlib.util.spec_from_file_location("touchwizWindowsAI", SOURCE)
assert SPEC is not None and SPEC.loader is not None
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)

PNG = b"\x89PNG\r\n\x1a\nfixture"
FAMILY = "TouchWizAccess.WindowsAI_fixture"


class WindowsAITransportTests(unittest.TestCase):
	def setUp(self):
		self.status = Mock()
		self.pending = []
		self.bridge = mod.WindowsAIAnalysis(self.status, lambda callback, *args: self.pending.append((callback, args)))
		self.process = MagicMock()
		self.process.returncode = 0
		self.process.communicate.return_value = (b'{"status":"ok","description":"Green square"}', None)

	def runDescribe(self, processFamily):
		with (
			patch.object(mod, "_packageFamily", return_value=processFamily),
			patch.object(mod.subprocess, "Popen", return_value=self.process),
			patch.object(mod.subprocess, "CREATE_NO_WINDOW", 0, create=True),
		):
			request = self.bridge._request = object()
			self.bridge._run(request, (Path("helper.exe"), FAMILY), "describe", PNG)

	def deliver(self):
		callback, args = self.pending.pop()
		callback(*args)

	def test_screenshot_sent_only_to_matching_package(self):
		self.runDescribe(FAMILY)
		self.process.communicate.assert_called_once_with(input=PNG, timeout=45)
		self.deliver()
		self.status.assert_called_once_with("ok", "Green square")

	def test_different_package_never_receives_image(self):
		self.runDescribe("DifferentFamily")
		self.process.communicate.assert_not_called()
		self.process.kill.assert_called_once()
		self.deliver()
		self.status.assert_called_once_with("missing", None)

	def test_lock_discards_already_queued_description(self):
		self.runDescribe(FAMILY)
		self.bridge.close()
		self.deliver()
		self.status.assert_not_called()

	def test_failed_worker_start_allows_retry(self):
		with (
			patch.object(mod, "_findAlias", return_value=(Path("helper.exe"), FAMILY)),
			patch.object(mod, "Thread") as thread,
		):
			thread.return_value.start.side_effect = RuntimeError
			self.assertEqual(self.bridge.start("describe", PNG), "error")
			thread.return_value.start.side_effect = None
			self.assertEqual(self.bridge.start("describe", PNG), "describing")

	def test_preparation_cannot_carry_an_image(self):
		with patch.object(mod, "_findAlias") as findAlias:
			self.assertEqual(self.bridge.start("prepare", PNG), "error")
			findAlias.assert_not_called()
