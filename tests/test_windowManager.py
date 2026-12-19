# Copyright (C) 2026 AccessiMind Contributors
# This file is covered by the GNU General Public License version 2 or later.

"""Simulated window operations and an isolated, nonactivating Win32 test window."""

import importlib.util
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

SOURCE = Path(__file__).resolve().parents[1] / "globalPlugins" / "touchwizAccess" / "windowManager.py"
SPEC = importlib.util.spec_from_file_location("windowManager", SOURCE)
wm = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(wm)


class WindowTests(unittest.TestCase):
	def setUp(self):
		self.pid = os.getpid() + 7

		def setClass(hwnd, name, size):
			name.value = "Progman" if hwnd == 3 else "App"
			return len(name.value)

		def attribute(hwnd, key, ptr, size):
			ptr._obj.value = int(hwnd == 4)
			return 0

		def enumerateFake(visit, context):
			return all(visit(hwnd, context) for hwnd in range(1, 8))

		patches = patch.multiple(
			wm, _pid=Mock(side_effect=lambda hwnd: os.getpid() if hwnd == 1 else self.pid),
			_ancestor=lambda hwnd, flag: 2 if hwnd == 5 else hwnd, _visible=lambda hwnd: hwnd != 6,
			_className=setClass, _attribute=attribute, _executable=Mock(return_value="app.exe"),
			_enum=enumerateFake, _title=Mock(side_effect=lambda hwnd, text, size: setattr(text, "value", "Test")),
			_iconic=Mock(return_value=True), _show=Mock(return_value=True), _foreground=Mock(return_value=True),
			_post=Mock(return_value=True), _current=Mock(return_value=2), _zoomed=Mock(return_value=False),
			_style=Mock(side_effect=lambda hwnd, index: 0x00050000 if index == -16 else 0),
		)
		patches.start()
		self.addCleanup(patches.stop)

	def testEnumeration(self):
		self.assertEqual(wm.windows(), [(2, self.pid, "app.exe", "Test"), (7, self.pid, "app.exe", "Test")])
		wm._executable.assert_called_once_with(self.pid)
		self.assertEqual(wm._title.call_count, 2)

	def testIdentityAndEligibilityGuard(self):
		for hwnd, pid in [(2, self.pid + 1), (1, os.getpid()), (3, self.pid), (4, self.pid), (5, self.pid), (6, self.pid)]:
			self.assertFalse(wm.activate(hwnd, pid))
			self.assertFalse(wm.close(hwnd, pid))
		wm._post.assert_not_called()
		wm._foreground.assert_not_called()
		wm._show.assert_not_called()

	def testRestoreAndNormalClose(self):
		self.assertTrue(wm.activate(2, self.pid))
		wm._show.assert_called_once_with(2, 9)
		wm._foreground.assert_called_once_with(2)
		self.assertTrue(wm.close(2, self.pid))
		wm._post.assert_called_once_with(2, 0x10, 0, 0)

	def testReusedHandleAfterRestore(self):
		wm._pid.side_effect = [self.pid, self.pid + 1]
		self.assertFalse(wm.activate(2, self.pid))
		wm._foreground.assert_not_called()

	def testForegroundDenialAndCloseDenial(self):
		wm._iconic.return_value = False
		wm._foreground.return_value = False
		wm._post.return_value = False
		self.assertFalse(wm.activate(2, self.pid))
		self.assertFalse(wm.close(2, self.pid))
		wm._show.assert_not_called()

	def testMaximizeMainWindow(self):
		wm._iconic.return_value = False
		self.assertTrue(wm.maximize(2))
		wm._show.assert_called_once_with(2, 3)
		wm._show.return_value = False
		self.assertFalse(wm.maximize(2))
		wm._foreground.assert_not_called()

	def testMaximizeRejectsUnsafeTargets(self):
		self.assertFalse(wm.maximize(2))  # minimized
		wm._iconic.return_value = False
		wm._zoomed.return_value = True
		self.assertFalse(wm.maximize(2))
		wm._zoomed.return_value = False
		with patch.object(wm, "_ancestor", side_effect=lambda hwnd, flag: hwnd if flag == 2 else 7):
			self.assertFalse(wm.maximize(2))
		for hwnd in (1, 3, 4, 5, 6):
			wm._current.return_value = hwnd
			self.assertFalse(wm.maximize(hwnd))
		wm._current.side_effect = [2, 7]
		self.assertFalse(wm.maximize(2))
		wm._show.assert_not_called()

	def testMaximizeRequiresBothStylesAndSkipsTools(self):
		wm._iconic.return_value = False
		for styles in ([0], [0x10000], [0x40000], [0x50000, 0x80], [0x50000, 0x08000000]):
			wm._style.side_effect = styles
			self.assertFalse(wm.maximize(2))
		wm._show.assert_not_called()

	def testDialogRelationship(self):
		with patch.object(wm, "_ancestor", side_effect=lambda hwnd, flag: {2: 2, 5: 2, 7: 7}.get(hwnd)):
			self.assertTrue(wm.related(5, 2))
			self.assertFalse(wm.related(7, 2))
			self.assertFalse(wm.related(20, 21))


_CHILD = """
import ctypes
from ctypes import wintypes as w
user = ctypes.WinDLL("user32")
create = user.CreateWindowExW
create.argtypes = (w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                   ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, ctypes.c_void_p)
create.restype = w.HWND
# WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW, WS_POPUP | WS_VISIBLE. Off-screen and never focused.
hwnd = create(0x08000080, "STATIC", "TouchWiz isolated test", 0x90000000, -32000, -32000, 1, 1, None, None, None, None)
assert hwnd
print(hwnd, flush=True)
user.IsWindow.argtypes = (w.HWND,)
msg = w.MSG()
while user.IsWindow(hwnd) and user.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
    user.DispatchMessageW(ctypes.byref(msg))
"""


class NativeTests(unittest.TestCase):
	def testOnlyTemporaryChild(self):
		with subprocess.Popen(
			[sys.executable, "-c", _CHILD], stdout=subprocess.PIPE, text=True, creationflags=subprocess.CREATE_NO_WINDOW,
		) as child:
			try:
				hwnd = int(child.stdout.readline())
				# Only the child window enters the callback. Never enumerate user window titles.
				with patch.object(wm, "_enum", lambda visit, context: visit(hwnd, context)):
					self.assertEqual(wm.windows(), [(hwnd, child.pid, Path(sys.executable).name, "TouchWiz isolated test")])
				self.assertTrue(wm.related(hwnd, hwnd))
				self.assertFalse(wm.maximize(hwnd))
				self.assertFalse(wm.close(hwnd, os.getpid()))
				self.assertTrue(wm.close(hwnd, child.pid))
				self.assertEqual(child.wait(timeout=5), 0)
			finally:
				if child.poll() is None:
					child.kill()
