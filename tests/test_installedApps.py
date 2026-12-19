# Copyright (C) 2026 AccessiMind Contributors
# This file is covered by the GNU General Public License version 2 or later.

"""Exercise discovery and dispatch without opening applications."""

import importlib.util
import os
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / "globalPlugins/touchwizAccess/installedApps.py"
SPEC = importlib.util.spec_from_file_location("installedApps", SOURCE)
apps = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(apps)


class AppTests(unittest.TestCase):
	def setUp(self):
		self.enterContext(patch.object(apps, "_CATALOG", {}))
		self.open = self.enterContext(patch.object(os, "startfile", create=True))

	def testAliases(self):
		rows = [{"Name": labels[0], "AppID": key} for key, labels in apps._ALIASES.items()]
		with patch.object(apps, "_readApps", return_value=rows):
			choices = dict(apps.apps())
		for key, labels in apps._ALIASES.items():
			self.assertEqual(len({choices[label] for label in labels}), 1)
			self.assertFalse(apps.launch(key))
			self.assertTrue(apps.launch(choices[labels[0]]))
			self.open.assert_called_with("shell:AppsFolder\\" + key, "open")

	def testBadTargets(self):
		unsafe = [
			"file:///test", "https://example.org", "cmd.exe /c whoami", r"C:\test.exe", r"\\share\test.exe",
			r"{6D809377-6AF0-444B-8957-A3773F02200E}\..\test.exe", "calc\n", "a;b", "foo|bar",
		]
		with patch.object(apps, "_readApps", return_value=[{"Name": "Test", "AppID": s} for s in unsafe]):
			self.assertEqual(apps.apps(), [])
		for key in [*unsafe, None, [], "notepad"]:
			self.assertFalse(apps.launch(key))
		self.open.assert_not_called()

	def testFailedRefreshInvalidatesHandles(self):
		rows = [{"Name": "Editor", "AppID": r"{6D809377-6AF0-444B-8957-A3773F02200E}\Editor\app.exe"}]
		with patch.object(apps, "_readApps", side_effect=[rows, subprocess.TimeoutExpired("powershell", 15)]):
			_, token = apps.apps()[0]
			self.assertEqual(apps.apps(), [])
			self.assertFalse(apps.launch(token))
		self.open.assert_not_called()

	def testShellError(self):
		with patch.object(apps, "_readApps", return_value=[{"Name": "App", "AppID": "Test.App"}]):
			_, token = apps.apps()[0]
		self.open.side_effect = OSError
		self.assertFalse(apps.launch(token))

	@unittest.skipUnless(os.name == "nt", "Windows only")
	def testFrozenProcessEnvironment(self):
		with (
			patch.dict(os.environ, {"PSModulePath": "untrusted", "PROCESSOR_ARCHITEW6432": "AMD64"}),
			patch.object(subprocess, "run") as run,
		):
			run.return_value.stdout = "[]".encode("utf-8-sig")
			self.assertEqual(apps._readApps(), [])
			args = run.call_args.args[0]
			self.assertIn("Sysnative", args[0])
			self.assertIn("-NonInteractive", args)
			self.assertIn("-NoProfile", args)
			self.assertNotIn("untrusted", run.call_args.kwargs["env"]["PSModulePath"])
			self.assertEqual(run.call_args.kwargs["creationflags"], subprocess.CREATE_NO_WINDOW)
