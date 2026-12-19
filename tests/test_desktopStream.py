"""Stream life cycle with simulated NVDA state. No real pixels or network."""
import importlib
import sys
import unittest
from pathlib import Path
from threading import Event
from types import ModuleType
from unittest.mock import Mock, patch

pkg = ModuleType("twDesktop")
pkg.__path__ = [str(Path(__file__).resolve().parents[1] / "globalPlugins/touchwizAccess")]
with patch.dict(sys.modules, {
	"twDesktop": pkg, "twDesktop.analysisImage": Mock(),
	"wx": Mock(), "winUser": Mock(), "api": Mock(),
}):
	mod = importlib.import_module("twDesktop.desktopStream")


class Tests(unittest.TestCase):
	def setUp(self):
		task = Mock(cancel=Event())
		task.plugin._aiDialog = None
		self.stream = mod.DesktopStream(task)
		mod.wx.CallAfter.side_effect = lambda callback: callback()
		mod.winUser.getForegroundWindow.return_value = 27
		mod.api.getFocusObject.return_value = object()
		mod.capture.desktopBounds.return_value = (-300, 0, 900, 600)
		mod.capture.isDesktopSafe.return_value = True
		mod.capture.captureDesktopPixels.reset_mock(side_effect=True)
		mod.capture.captureDesktopPixels.return_value = b"live"

	def testFreshOnly(self):
		self.assertEqual(self.stream.frame(), b"live")
		self.assertEqual(self.stream.observation(), (b"live", (-300, 0, 900, 600), None))
		mod.capture.getDesktopObservation.return_value = b"fresh", (0, 0, 900, 600), None
		self.stream.changed()
		self.assertEqual(self.stream.observation()[0], b"fresh")

	def testProtection(self):
		self.stream.task.plugin._aiDialog = object()
		self.assertIsNone(self.stream.frame())
		self.stream.task.plugin._aiDialog = None
		mod.capture.isDesktopSafe.return_value = False
		self.assertIsNone(self.stream.frame())
		self.assertEqual(self.stream.observation()[2], "blocked")
		mod.capture.captureDesktopPixels.assert_not_called()

	def testRejectFocusChange(self):
		def switch(bounds):
			mod.api.getFocusObject.return_value = object()
			return b"reject"
		mod.capture.captureDesktopPixels.side_effect = switch
		self.assertIsNone(self.stream.frame())
		self.assertFalse(self.stream.hasFrame.is_set())

	def testStop(self):
		self.stream.close()
		self.assertIsNone(self.stream.frame())
		self.assertIsNone(self.stream.latest)
