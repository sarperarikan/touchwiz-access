# Copyright (C) 2026 AccessiMind Contributors
# This file is covered by the GNU General Public License version 2 or later.

"""Feed real touchpad strokes without registering a window or changing OS gestures."""

import importlib
import sys
import unittest
from collections import deque
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

package = ModuleType("tapTest")
package.__path__ = [str(Path(__file__).resolve().parents[1] / "globalPlugins" / "touchwizAccess")]
with patch.dict(sys.modules, {
	"tapTest": package,
	"tapTest.localization": SimpleNamespace(LANGUAGES={"auto": True}),
	"tapTest.rawInput": Mock(),
	"tapTest.rotor": SimpleNamespace(getDocument=lambda: None),
	"tapTest.windowsGestures": Mock(),
	"hidpi": Mock(),
	"winUser": Mock(getForegroundWindow=lambda: 1, getAsyncKeyState=lambda key: 0),
	"wx": Mock(),
	"hwIo.hid": Mock(),
	"logHandler": Mock(),
	"utils.security": SimpleNamespace(isRunningOnSecureDesktop=lambda: False, isLockScreenModeActive=lambda: False),
	"winAPI.winUser.constants": Mock(),
	"winBindings": Mock(),
	"windowUtils": SimpleNamespace(CustomWindow=object),
}):
	prefs = importlib.import_module("tapTest.preferences")
	tp = importlib.import_module("tapTest.touchpad")


class TapTests(unittest.TestCase):
	def setUp(self):
		self.receiver = tp.TouchpadInput.__new__(tp.TouchpadInput)
		self.receiver.__dict__.update(
			handle=1, _generation=0, strokeHandler=None, recording=False, _dispatching=False,
			_gestures=deque(), _handleGesture=Mock(), tapActivation=False,
		)
		self.device = SimpleNamespace(
			stroke=tp.Stroke(), foreground=1, document=None, aspect=1, recognizer=SimpleNamespace(inContact=False),
		)
		self.timers = []
		tp.wx.CallLater.side_effect = lambda delay, callback, *args: self.timers.append((callback, args))

	def tap(self, start=0, count=4):
		contacts = tuple(tp.Contact(i, i / 10, 0.5) for i in range(count))
		frame = tp.Frame(1, count, anyTip=True, contacts=contacts)
		tp._feedStroke(self.receiver, self.device, frame, False, False, start, None)
		tp._feedStroke(self.receiver, self.device, tp.Frame(2, 0), True, False, start + 0.1, None)

	def finish(self):
		for callback, args in self.timers:
			callback(*args)

	def test_single_tap(self):
		self.tap()
		self.finish()
		self.receiver._handleGesture.assert_called_once_with("fourFingerTap")

	def test_stop_tracks_task_across_window_change(self):
		self.receiver._activeTask = Mock(return_value=object())
		self.tap()
		with patch.object(tp.winUser, "getForegroundWindow", return_value=2):
			self.finish()
		self.receiver._handleGesture.assert_called_once_with("fourFingerTap")

	def test_old_tap_cannot_stop_replacement_task(self):
		self.receiver._activeTask = Mock(return_value=object())
		self.tap()
		self.receiver._activeTask.return_value = object()
		self.finish()
		self.receiver._handleGesture.assert_not_called()

	def test_custom_tap_wins(self):
		self.receiver.strokeHandler = Mock(return_value="custom")
		self.tap()
		self.finish()
		self.receiver._handleGesture.assert_called_once_with("custom")

	def test_recording_reports_conflict_without_opening(self):
		self.receiver.recording = True
		self.receiver.strokeHandler = Mock(return_value=None)
		self.tap()
		self.finish()
		self.receiver.strokeHandler.assert_called_once_with({"fingers": 4, "gesture": "tap"}, "fourFingerTap", None)
		self.receiver._handleGesture.assert_not_called()

	def test_double_tap_does_not_open(self):
		self.tap()
		self.tap(0.2)
		self.finish()
		self.receiver._handleGesture.assert_not_called()

	def test_lock_before_dispatch(self):
		self.tap()
		with patch.object(tp, "isLockScreenModeActive", return_value=True):
			self.finish()
		self.receiver._handleGesture.assert_not_called()

	def test_three_finger_double_tap(self):
		self.tap(count=3)
		self.tap(0.2, count=3)
		self.finish()
		self.receiver._handleGesture.assert_called_once_with("threeFingerDoubleTap")

	def swipe(self, end, count=4):
		for i, y in enumerate((0.5, end)):
			points = tuple(tp.Contact(j, j / 10, y) for j in range(count))
			frame = tp.Frame(i, count, anyTip=True, contacts=points)
			tp._feedStroke(self.receiver, self.device, frame, bool(i), False, i * 0.1, None)
		return tp._feedStroke(self.receiver, self.device, tp.Frame(3, 0), True, False, 0.25, None)

	def test_run_only_on_four_finger_down(self):
		self.assertEqual(self.swipe(0.8), "fourFingerSwipeDown")
		self.assertIsNone(self.swipe(0.2))
		self.assertIsNone(self.swipe(0.8, 3))
		self.assertEqual(self.timers, [])

	def test_custom_swipe_and_recording(self):
		self.receiver.strokeHandler = Mock(return_value="custom")
		self.assertEqual(self.swipe(0.8), "custom")
		self.receiver.recording = True
		self.assertIsNone(self.swipe(0.8))
		self.receiver.strokeHandler.assert_called_with({"fingers": 4, "gesture": "swipedown"}, "fourFingerSwipeDown", None)

	def test_old_run_assignment_moves_without_resetting_other_bindings(self):
		from tempfile import TemporaryDirectory
		settings = prefs.defaultSettings()
		settings.pop("fourFingerRunMoved")
		run = {"kind": "windows", "value": "windows+r"}
		other = {"kind": "shortcut", "value": "control+c"}
		settings["gestures"]["custom-old"] = {"name": "old", "shape": {"fingers": 4, "gesture": "tap"}}
		settings["profiles"] = {"": {"fourFingerTap": run, "swipeup": run},
			"editor": {"custom-old": {"kind": "shortcut", "value": "Windows+R"}},
			"browser": {"fourFingerTap": other, "fourFingerSwipeDown": other}}
		with TemporaryDirectory() as folder:
			path = Path(folder) / "layout.json"
			prefs.writeJson(path, settings)
			moved = prefs.readSettings(path)
			self.assertEqual(moved["profiles"][""], {"swipeup": run})
			self.assertEqual(moved["profiles"]["editor"], {})
			self.assertEqual(moved["profiles"]["browser"], settings["profiles"]["browser"])
			moved["profiles"][""]["fourFingerTap"] = run
			prefs.writeSettings(path, moved)
			self.assertEqual(prefs.readSettings(path), moved)
