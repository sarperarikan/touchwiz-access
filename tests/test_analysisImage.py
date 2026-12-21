# Copyright (C) 2026 AccessiMind Contributors
# This file is covered by the GNU General Public License version 2 or later.

"""Exercise focused crop safety without a desktop or NVDA process."""

import importlib.util
import io
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

SOURCE = Path(__file__).resolve().parents[1] / "globalPlugins" / "touchwizAccess" / "analysisImage.py"
SPEC = importlib.util.spec_from_file_location("fakeTouchWiz.analysisImage", SOURCE)
assert SPEC is not None and SPEC.loader is not None
mod = importlib.util.module_from_spec(SPEC)
SECURITY = SimpleNamespace(isLockScreenModeActive=lambda: False, isRunningOnSecureDesktop=lambda: False)
ROLE = SimpleNamespace(GRAPHIC=1, LINK=2, BUTTON=3, DOCUMENT=4, PARAGRAPH=5, EDITABLETEXT=6, WINDOW=7, PANE=8, APPLICATION=9, FRAME=10, SCROLLPANE=11, GROUPING=12, SECTION=13, DESKTOP=14, LISTITEM=15, LIST=16)
STATE = SimpleNamespace(EDITABLE=1, PROTECTED=2, INVISIBLE=3, OFFSCREEN=4)
FAKES = {
	"api": SimpleNamespace(),
	"comtypes": SimpleNamespace(COMError=OSError),
	"controlTypes": SimpleNamespace(Role=ROLE, State=STATE),
	"eventHandler": SimpleNamespace(),
	"fakeTouchWiz": ModuleType("fakeTouchWiz"),
	"fakeTouchWiz.rotor": SimpleNamespace(getDocument=lambda: None),
	"screenBitmap": SimpleNamespace(),
	"textInfos": SimpleNamespace(POSITION_CARET="caret", POSITION_SELECTION="selection", UNIT_LINE="line"),
	"utils": SimpleNamespace(security=SECURITY),
	"utils.security": SECURITY,
	"winBindings": SimpleNamespace(user32=SimpleNamespace()),
	"winUser": SimpleNamespace(),
}
with patch.dict(sys.modules, FAKES):
	SPEC.loader.exec_module(mod)


def rectangle(left, top, right, bottom):
	return SimpleNamespace(left=left, top=top, right=right, bottom=bottom)


def graphic():
	return SimpleNamespace(
		windowHandle=12, role=ROLE.GRAPHIC, states=set(), location=rectangle(-1000, 20, -500, 300),
		isProtected=False, next=None,
	)


class FocusedImageTests(unittest.TestCase):
	def setUp(self):
		self.image = graphic()
		self.focus = self.image
		self.hwnd = 10
		self.windows = [10]
		self.bounds = {10: (-1280, 0, 0, 1024), 12: (-1200, 10, -100, 900)}
		self.monitor = (-1280, 0, 0, 1024)
		self.hit = self.image
		self.capture = Mock(return_value=b"verified PNG")
		self.patchModule("api", SimpleNamespace(
			getFocusObject=lambda: self.focus,
			getDesktopObject=lambda: SimpleNamespace(objectFromPoint=lambda x, y: self.hit),
		))
		self.patchModule("eventHandler", SimpleNamespace(isPendingEvents=lambda event: False))
		self.patchModule("winUser", SimpleNamespace(
			getForegroundWindow=lambda: self.hwnd,
			isDescendantWindow=lambda parent, child: parent == 10 and child in (10, 12),
			getTopWindow=lambda _: self.windows[0],
			getWindow=lambda hwnd, relation: self.windows[self.windows.index(hwnd) + 1],
			isWindowVisible=lambda hwnd: True,
			GW_HWNDNEXT=2,
		))
		self.patchModule("user32", SimpleNamespace(GetAncestor=lambda hwnd, flags: 10 if hwnd == 12 else 0))
		self.patchModule("_clientBounds", lambda hwnd: self.bounds[hwnd])
		self.patchModule("_windowBounds", lambda hwnd: self.bounds[hwnd])
		self.patchModule("_monitorBounds", lambda crop: self.monitor)
		self.patchModule("_captureBlocked", lambda: False)
		self.patchModule("_png", self.capture)

	def patchModule(self, name, value):
		patcher = patch.object(mod, name, value)
		patcher.start()
		self.addCleanup(patcher.stop)

	def testExplicitScreenshotCapturesNativeEditableText(self):
		self.focus.role = ROLE.EDITABLETEXT
		self.focus.states.add(STATE.EDITABLE)
		self.assertEqual(mod.getFocusedAnalysisImage(), (b"verified PNG", None))
		self.capture.assert_called_once_with((-1000, 20, -500, 300))

	def testExplicitScreenshotCapturesBrowseParagraphBeforeTheDocument(self):
		self.hit.role = ROLE.PARAGRAPH
		self.focus = SimpleNamespace(
			windowHandle=12, role=ROLE.DOCUMENT, states=set(), isProtected=False,
			location=rectangle(-1100, 10, -110, 890),
		)
		document = SimpleNamespace(
			passThrough=False, rootNVDAObject=self.focus,
			makeTextInfo=lambda position: SimpleNamespace(NVDAObjectAtStart=self.image, isCollapsed=True),
		)
		with patch.object(mod, "getDocument", return_value=document):
			self.assertEqual(mod.getFocusedAnalysisImage(), (b"verified PNG", None))
		self.capture.assert_called_once_with((-1000, 20, -500, 300))

	def testExplicitScreenshotReturnsReasonWhenNoFocus(self):
		self.focus = None
		self.assertEqual(mod.getFocusedAnalysisImage(), (None, "imageUnavailable"))
		self.capture.assert_not_called()

	def testPhysicalCropOnNegativeOriginMonitor(self):
		self.assertEqual(mod.getFocusedAnalysisImage(), (b"verified PNG", None))
		self.capture.assert_called_once_with((-1000, 20, -500, 300))

	def testOffscreenIsRejectedAndVisibleIntersectionIsCropped(self):
		self.image.states.add(STATE.OFFSCREEN)
		self.assertEqual(mod.getFocusedAnalysisImage(), (None, "imageUnavailable"))
		self.capture.assert_not_called()
		self.image.states.clear()
		self.monitor = (-900, 0, 0, 1024)
		self.assertEqual(mod.getFocusedAnalysisImage(), (b"verified PNG", None))
		self.capture.assert_called_once_with((-900, 20, -500, 300))
		self.capture.reset_mock()
		self.monitor = (-1280, 0, 0, 1024)
		self.bounds[12] = (-850, 50, -100, 900)
		self.assertEqual(mod.getFocusedAnalysisImage(), (b"verified PNG", None))
		self.capture.assert_called_once_with((-850, 50, -500, 300))

	def testScrollAncestorClipsAndCanBeTheSemanticHit(self):
		self.hit = self.image.parent = SimpleNamespace(
			windowHandle=12, role=ROLE.SCROLLPANE, location=rectangle(-900, 50, -180, 350),
		)
		self.assertEqual(mod.getFocusedAnalysisImage(), (b"verified PNG", None))
		self.capture.assert_called_once_with((-900, 50, -500, 300))


	def testProtectedAncestorBlocksBeforeCaptureAndIfItChangesDuringCopy(self):
		parent = SimpleNamespace(
			windowHandle=12, role=ROLE.EDITABLETEXT, states={STATE.PROTECTED}, isProtected=False, parent=None,
		)
		self.image.parent = parent
		self.assertEqual(mod.getFocusedAnalysisImage(), (None, "protected"))
		self.capture.assert_not_called()

		pending = False
		parent.states.clear()

		def invalidate():
			if pending:
				parent.states.add(STATE.PROTECTED)

		def changed(_crop):
			nonlocal pending
			pending = True
			return b"discard me"

		parent.invalidateCache = invalidate
		self.capture.side_effect = changed
		self.assertEqual(mod.getFocusedAnalysisImage(), (None, "protected"))
		self.capture.assert_called_once()

	def testDesktopRoleWithASmallRectangleRemainsOutOfScope(self):
		self.focus.role = ROLE.DESKTOP
		self.assertEqual(mod.getFocusedAnalysisImage(), (None, "imageUnavailable"))
		self.capture.assert_not_called()


	def testNativeDesktopHandleWithASmallRectangleRemainsOutOfScope(self):
		with patch.object(mod.winUser, "getDesktopWindow", return_value=12, create=True):
			self.assertEqual(mod.getFocusedAnalysisImage(), (None, "imageUnavailable"))
		self.capture.assert_not_called()

	def testSourceCheckDoesNotFollowForeignAncestorsOrHangOnACycle(self):
		parent = SimpleNamespace(
			windowHandle=12, role=ROLE.EDITABLETEXT, states=set(), isProtected=False, parent=None,
		)
		self.image.parent = parent
		parent.parent = parent
		self.assertEqual(mod.getFocusedAnalysisImage(), (b"verified PNG", None))
		self.capture.reset_mock()
		parent.parent = SimpleNamespace(
			windowHandle=30, role=ROLE.EDITABLETEXT, states={STATE.PROTECTED}, isProtected=True, parent=None,
		)
		self.assertEqual(mod.getFocusedAnalysisImage(), (b"verified PNG", None))
		self.capture.assert_called_once()

	def testFullForegroundClientRemainsOutOfScope(self):
		self.focus.windowHandle = 10
		self.focus.location = rectangle(*self.bounds[10])
		self.assertEqual(mod.getFocusedAnalysisImage(), (None, "imageUnavailable"))
		self.capture.assert_not_called()

	def testOverlapEvenAtSinglePixelFromAnotherWindowBlocksCapture(self):
		self.windows = [30, 10]
		self.bounds[30] = (-501, 299, -400, 320)
		self.assertEqual(mod.getFocusedAnalysisImage(), (None, "imageUnavailable"))
		self.capture.assert_not_called()

	def testEmptyIntersectionWithTopmostWindowDoesNotBlockCapture(self):
		self.windows = [30, 10]
		self.bounds[30] = (-500, 20, -400, 320)
		self.assertEqual(mod.getFocusedAnalysisImage(), (b"verified PNG", None))

	def testDesktopIconWithDifferentNvdaWrappers(self):
		self.image.role = ROLE.LISTITEM
		self.image.processID = 42
		self.image.IAccessibleChildID = 7
		self.image.IAccessibleIdentity = {"windowHandle": 12, "objectID": -4, "childID": 7}
		self.hit = SimpleNamespace(**vars(self.image), wrapper="hit")
		self.assertNotEqual(self.hit, self.image)
		self.assertEqual(mod.getFocusedAnalysisImage(), (b"verified PNG", None))
		self.capture.assert_called_once_with((-1000, 20, -500, 300))
		for change in (
			{"IAccessibleChildID": 8}, {"IAccessibleIdentity": {"childID": 8}},
			{"IAccessibleIdentity": None}, {"windowHandle": 10}, {"processID": 43},
			{"location": rectangle(-999, 20, -500, 300)}, {"states": {STATE.PROTECTED}},
		):
			with self.subTest(change=change):
				self.capture.reset_mock()
				self.hit = SimpleNamespace(**(vars(self.image) | change), wrapper="hit")
				self.assertEqual(mod.getFocusedAnalysisImage(), (None, "imageUnavailable"))
				self.capture.assert_not_called()

	def testListBackgroundOnlyAtIconMargins(self):
		self.image.role = ROLE.LISTITEM
		parent = self.image.parent = SimpleNamespace(role=ROLE.LIST, windowHandle=12, states=set())
		with patch.object(mod.winUser, "getClassName", return_value="SysListView32", create=True):
			self.hit = parent
			self.assertEqual(mod.getFocusedAnalysisImage(), (None, "imageUnavailable"))
			self.capture.assert_not_called()
			desktop = SimpleNamespace(objectFromPoint=lambda x, y: self.image if y == 90 else self.hit)
			with patch.object(mod.api, "getDesktopObject", return_value=desktop):
				self.assertEqual(mod.getFocusedAnalysisImage(), (b"verified PNG", None))
				self.hit = graphic()
				self.assertEqual(mod.getFocusedAnalysisImage(), (None, "imageUnavailable"))

	def testOnlyVerifiedNonEditableLabelGoesToGemma(self):
		context = {}
		self.image.role = ROLE.LISTITEM
		self.image.name = "Test application"
		with patch.object(mod.winUser, "getClassName", return_value="Progman", create=True):
			self.assertIsNone(mod.getFocusedAnalysisImage(context=context)[1])
		self.assertEqual(context, {"kind": "desktop icon", "label": "Test application"})
		context.clear()
		self.image.role = ROLE.EDITABLETEXT
		self.assertIsNone(mod.getFocusedAnalysisImage(context=context)[1])
		self.assertFalse(context)
		self.image.role = ROLE.BUTTON
		self.image.states.add(STATE.PROTECTED)
		self.assertEqual(mod.getFocusedAnalysisImage(context=context), (None, "protected"))
		self.assertFalse(context)

	def testBrowserControlWithDifferentNvdaWrappers(self):
		self.image.role = ROLE.EDITABLETEXT
		self.image.processID = 35
		self.image.IAccessibleChildID = 0
		self.image.IA2UniqueID = -123
		self.hit = SimpleNamespace(**vars(self.image), wrapper="hit")
		self.assertEqual(mod.getFocusedAnalysisImage(), (b"verified PNG", None))
		self.hit.IA2UniqueID = -124
		self.assertEqual(mod.getFocusedAnalysisImage(), (None, "imageUnavailable"))

	def testOwnWindowObscuredHitIsNotCaptured(self):
		self.hit = SimpleNamespace(parent=None)
		self.assertEqual(mod.getFocusedAnalysisImage(), (None, "imageUnavailable"))
		self.capture.assert_not_called()

	def testFocusOrLockChangeDuringCaptureDiscardsBytes(self):
		for result in ("imageUnavailable", "blocked"):
			with self.subTest(result=result):
				self.hwnd = 10
				blocked = False

				def changed(_crop):
					nonlocal blocked
					if result == "blocked":
						blocked = True
					else:
						self.hwnd = 25
					return b"discard me"

				with patch.object(mod, "_captureBlocked", lambda: blocked):
					self.capture.side_effect = changed
					self.assertEqual(mod.getFocusedAnalysisImage(), (None, result))


	def testNewProtectionOrInvisibilityDuringCaptureDiscardsBytes(self):
		pending = None

		def invalidate():
			if pending is not None:
				self.image.states.add(pending)

		def changed(_crop):
			nonlocal pending
			pending = state
			return b"discard me"

		self.image.invalidateCache = invalidate
		self.capture.side_effect = changed
		for state, reason in (
			(STATE.PROTECTED, "protected"),
			(STATE.INVISIBLE, "imageUnavailable"),
			(STATE.OFFSCREEN, "imageUnavailable"),
		):
			with self.subTest(state=state):
				pending = None
				self.image.states.clear()
				self.assertEqual(mod.getFocusedAnalysisImage(), (None, reason))
		self.assertEqual(self.capture.call_count, 3)

	def testNewProtectionOnBrowseAnchorDuringCaptureDiscardsPixels(self):
		self.focus = SimpleNamespace(
			windowHandle=12, role=ROLE.DOCUMENT, states=set(), isProtected=False,
			location=rectangle(-1100, 10, -110, 890),
		)
		document = SimpleNamespace(
			passThrough=False, rootNVDAObject=self.focus,
			makeTextInfo=lambda position: SimpleNamespace(NVDAObjectAtStart=self.image),
		)

		def changed(_crop):
			self.focus.isProtected = True
			return b"discard me"

		self.capture.side_effect = changed
		with patch.object(mod, "getDocument", return_value=document):
			self.assertEqual(mod.getFocusedAnalysisImage(), (None, "protected"))
		self.capture.assert_called_once()

	def testProtectedFieldsAndCurtainDoNotCapture(self):
		self.focus.isProtected = True
		self.assertEqual(mod.getFocusedAnalysisImage(), (None, "protected"))
		self.focus.isProtected = False
		with patch.object(mod, "_captureBlocked", return_value=True):
			self.assertEqual(mod.getFocusedAnalysisImage(), (None, "blocked"))
		self.capture.assert_not_called()

	def testExplicitScreenshotDoesNotReplaceGraphicWithSelectedText(self):
		self.focus = SimpleNamespace(
			windowHandle=12, role=ROLE.DOCUMENT, states=set(), isProtected=False,
			location=rectangle(-1100, 10, -110, 890),
		)
		document = SimpleNamespace(
			passThrough=False, rootNVDAObject=self.focus,
			makeTextInfo=lambda position: SimpleNamespace(NVDAObjectAtStart=self.image, isCollapsed=False),
		)
		with patch.object(mod, "getDocument", return_value=document):
			self.assertEqual(mod.getFocusedAnalysisImage(), (b"verified PNG", None))
		self.capture.assert_called_once()

	def testBrowseCaretOnRootUsesLineInsteadOfFullViewport(self):
		self.focus = self.hit = SimpleNamespace(
			windowHandle=12, role=ROLE.DOCUMENT, states=set(), isProtected=False,
			location=rectangle(-1100, 10, -110, 890),
		)
		info = SimpleNamespace(
			NVDAObjectAtStart=self.focus,
			expand=Mock(), boundingRects=[rectangle(-950, 30, -800, 55), rectangle(-790, 30, -700, 55)],
		)
		document = SimpleNamespace(
			passThrough=False, rootNVDAObject=self.focus, makeTextInfo=lambda position: info,
		)
		with patch.object(mod, "getDocument", return_value=document):
			self.assertEqual(mod.getFocusedAnalysisImage(), (b"verified PNG", None))
		self.capture.assert_called_once_with((-950, 30, -700, 55))
		info.expand.assert_called_with("line")

	def testExplicitScreenshotCapturesFocusedButtonRectangle(self):
		self.focus = SimpleNamespace(
			windowHandle=12, role=ROLE.BUTTON, states=set(), isProtected=False,
			location=rectangle(-1050, 15, -480, 340),
		)
		self.image.parent = self.focus
		self.assertEqual(mod.getFocusedAnalysisImage(), (b"verified PNG", None))
		self.capture.assert_called_once_with((-1050, 15, -480, 340))


	def setUpWindow(self):
		mod.winUser.getClassName = lambda hwnd: "Notepad"
		self.style = Mock(return_value=0)
		self.patchModule("ctypes", SimpleNamespace(
			WinDLL=lambda *args, **kwargs: SimpleNamespace(GetWindowLongW=self.style),
			set_last_error=lambda value: None, get_last_error=lambda: 0, c_int=int,
		))

	def testHighlighterOnlyWhenTransparentAndOwnedByNvda(self):
		import os
		self.setUpWindow()
		self.windows = [30, 10]
		self.bounds[30] = self.monitor
		mod.winUser.getClassName = lambda hwnd: "NVDAHighlighter" if hwnd == 30 else "Notepad"
		mod.winUser.getWindowThreadProcessID = lambda hwnd: (os.getpid(), 1)
		self.style.side_effect = lambda hwnd, index: 0x80800A8 if hwnd == 30 else 0
		self.assertEqual(mod.getWindowAnalysisImage(), (b"verified PNG", None))
		mod.winUser.getWindowThreadProcessID = lambda hwnd: (os.getpid() + 1, 1)
		self.assertEqual(mod.getWindowAnalysisImage(), (None, "imageUnavailable"))
		mod.winUser.getWindowThreadProcessID = lambda hwnd: (os.getpid(), 1)
		self.style.side_effect = lambda hwnd, index: 0
		self.assertEqual(mod.getWindowAnalysisImage(), (None, "imageUnavailable"))

	def testWindowCaptureClipsClientToVisibleMonitor(self):
		self.setUpWindow()
		self.bounds[10] = (-1400, 10, -10, 950)
		self.assertEqual(mod.getWindowAnalysisImage(), (b"verified PNG", None))
		self.capture.assert_called_once_with((-1280, 10, -10, 950))

	def testWindowCaptureRejectsDesktopLayeredAndCoveredWindows(self):
		self.setUpWindow()
		for name in ("WorkerW", "Progman", "#32769"):
			mod.winUser.getClassName = lambda hwnd: name
			self.assertEqual(mod.getWindowAnalysisImage(), (None, "imageUnavailable"))
		mod.winUser.getClassName = lambda hwnd: "Notepad"
		self.style.return_value = 0x80000
		self.assertEqual(mod.getWindowAnalysisImage(), (None, "imageUnavailable"))
		self.style.return_value = 0
		self.windows = [30, 10]
		self.bounds[30] = (-1, 10, 50, 20)
		self.assertEqual(mod.getWindowAnalysisImage(), (None, "imageUnavailable"))
		self.capture.assert_not_called()

	def testWindowCaptureRejectsProtectedParentAndCurtain(self):
		self.setUpWindow()
		self.focus.parent = SimpleNamespace(windowHandle=12, states={STATE.PROTECTED})
		self.assertEqual(mod.getWindowAnalysisImage(), (None, "protected"))
		with patch.object(mod, "_captureBlocked", return_value=True):
			self.assertEqual(mod.getWindowAnalysisImage(), (None, "blocked"))
		self.capture.assert_not_called()

	def testWindowCaptureRechecksAfterCopy(self):
		self.setUpWindow()
		for change, reason in (
			(lambda: self.bounds.update({10: (-1280, 0, 0, 940)}), "imageUnavailable"),
			(lambda: setattr(self, "focus", graphic()), "imageUnavailable"),
			(lambda: self.focus.states.add(STATE.PROTECTED), "protected"),
			(lambda: self.patchModule("_captureBlocked", lambda: True), "blocked"),
		):
			with self.subTest(reason=reason):
				self.focus = graphic()
				self.capture.side_effect = lambda crop: change() or b"discard"
				self.assertEqual(mod.getWindowAnalysisImage(), (None, reason))
		self.assertEqual(self.capture.call_count, 4)


	def testWindowObservationUsesPhysicalCrop(self):
		self.setUpWindow()
		self.assertEqual(mod.getWindowObservation(), (b"verified PNG", self.bounds[10], None))
		self.focus.isProtected = True
		self.assertEqual(mod.getWindowObservation(), (None, None, "protected"))

	def fakeMouse(self):
		self.patchModule("_applicationWindow", lambda hwnd: True)
		def readPoint(point):
			point._obj.x, point._obj.y = (-500, 200)
			return True
		mouse = Mock()
		mouse.WindowFromPoint.return_value = 12
		mouse.SetPhysicalCursorPos.return_value = True
		mouse.GetPhysicalCursorPos.side_effect = readPoint
		mouse.GetAsyncKeyState.return_value = 0
		mouse.SendInput.return_value = 2
		self.patchModule("_mouseApi", lambda: mouse)
		return mouse

	def testPhysicalClickSendsOnePair(self):
		mouse = self.fakeMouse()
		self.assertTrue(mod.clickWindowPoint(10, self.bounds[10], -500, 200))
		mouse.SetPhysicalCursorPos.assert_called_once_with(-500, 200)
		mouse.SendInput.assert_called_once()
		count, events, size = mouse.SendInput.call_args.args
		self.assertEqual((count, [e.mi.dwFlags for e in events]), (2, [2, 4]))
		self.assertIn(size, (28, 40))
		self.capture.assert_not_called()

	def testPhysicalClickFailsClosed(self):
		mouse = self.fakeMouse()
		crop = self.bounds[10]
		for x, y in ((0, 20), (-1, 1024), (-1281, 80), (-100, -1), (-500.0, 200), (-500, True)):
			self.assertFalse(mod.clickWindowPoint(10, crop, x, y))
		self.assertFalse(mod.clickWindowPoint(10, (-1200, 0, 0, 1024), -500, 200))
		self.assertFalse(mod.clickWindowPoint(30, crop, -500, 200))
		with patch.object(mod, "_captureBlocked", return_value=True):
			self.assertFalse(mod.clickWindowPoint(10, crop, -500, 200))
		mouse.WindowFromPoint.return_value = 50
		self.assertFalse(mod.clickWindowPoint(10, crop, -500, 200))
		mouse.WindowFromPoint.return_value = 12
		self.hit = graphic()
		self.hit.isProtected = True
		self.assertFalse(mod.clickWindowPoint(10, crop, -500, 200))
		mouse.SetPhysicalCursorPos.assert_not_called()
		mouse.SendInput.assert_not_called()

	def testHoverCanChangePointOwnerOrCursor(self):
		mouse = self.fakeMouse()
		mouse.WindowFromPoint.side_effect = [12, 30, 12, 12]
		self.assertFalse(mod.clickWindowPoint(10, self.bounds[10], -500, 200))
		self.assertFalse(mod.clickWindowPoint(10, self.bounds[10], -499, 200))
		mouse.SendInput.assert_not_called()

	def testPartialClickReleasesButtonAndReportsFailure(self):
		mouse = self.fakeMouse()
		mouse.SendInput.return_value = 1
		self.assertFalse(mod.clickWindowPoint(10, self.bounds[10], -500, 200))
		self.assertEqual(mouse.SendInput.call_count, 2)
		self.assertEqual(mouse.SendInput.call_args.args[1].contents.mi.dwFlags, 4)


	def useVirtualDesktop(self):
		mod.user32.GetSystemMetrics = {76: -1280, 77: -100, 78: 3200, 79: 1180}.__getitem__
		return (-1280, -100, 1920, 1080)

	def testVirtualCaptureIncludesShellAndOtherWindows(self):
		crop = self.useVirtualDesktop()
		self.focus.role = ROLE.DESKTOP
		self.windows = [30, 10]
		self.assertTrue(mod.isDesktopSafe())
		self.capture.assert_not_called()
		self.assertEqual(mod.getDesktopObservation(), (b"verified PNG", crop, None))
		self.capture.assert_called_once_with(crop, maxEdge=1600, compressLevel=1)

	def testDesktopOwnerResolvesRootAndRejectsInvalidPoints(self):
		mouse = self.fakeMouse()
		self.useVirtualDesktop()
		self.assertEqual(mod.desktopPointOwner(-500, 200), 10)
		self.assertIsNone(mod.desktopPointOwner(1920, 200))
		self.assertIsNone(mod.desktopPointOwner(True, 200))
		mouse.WindowFromPoint.return_value = 0
		self.assertIsNone(mod.desktopPointOwner(-500, 200))

	def testWorkerRequiresCurrentVirtualBounds(self):
		self.useVirtualDesktop()
		with self.assertRaises(ValueError):
			mod.captureDesktopPixels(self.monitor)
		self.capture.assert_not_called()

	def testDesktopSafetyPreventsCapture(self):
		self.useVirtualDesktop()
		with patch.object(mod, "_captureBlocked", return_value=True):
			self.assertFalse(mod.isDesktopSafe())
			self.assertEqual(mod.getDesktopObservation(), (None, None, "blocked"))
		self.focus.parent = SimpleNamespace(windowHandle=10, states={STATE.PROTECTED})
		self.assertFalse(mod.isDesktopSafe())
		self.assertEqual(mod.getDesktopObservation(), (None, None, "protected"))
		self.capture.assert_not_called()

	def testDesktopDiscardsPixelsAfterChange(self):
		for change, reason in (
			(lambda: setattr(mod.user32, "GetSystemMetrics", lambda i: 100), "imageUnavailable"),
			(lambda: setattr(self, "focus", graphic()), "imageUnavailable"),
			(lambda: self.focus.states.add(STATE.PROTECTED), "protected"),
			(lambda: self.patchModule("_captureBlocked", lambda: True), "blocked"),
		):
			self.useVirtualDesktop()
			self.focus = graphic()
			self.capture.side_effect = lambda *args, **kwargs: change() or b"discard"
			self.assertEqual(mod.getDesktopObservation(), (None, None, reason))
		self.assertEqual(self.capture.call_count, 4)

	def testDesktopPointAllowsForegroundCaptionOnly(self):
		mouse = self.fakeMouse()
		crop = self.useVirtualDesktop()
		self.patchModule("_clientBounds", lambda hwnd: (-1280, 210, 0, 1024))
		self.assertFalse(mod.clickWindowPoint(10, crop, -500, 200))
		self.assertTrue(mod.clickDesktopPoint(10, crop, -500, 200))
		mouse.SendInput.assert_called_once()

	def testDesktopPointRejectsForeignProtectedAndStaleTargets(self):
		mouse = self.fakeMouse()
		crop = self.useVirtualDesktop()
		self.assertFalse(mod.clickDesktopPoint(10, crop, 100, 200))
		self.assertFalse(mod.clickDesktopPoint(10, self.monitor, -500, 200))
		mouse.WindowFromPoint.return_value = 30
		self.assertFalse(mod.clickDesktopPoint(10, crop, -500, 200))
		mouse.WindowFromPoint.return_value = 12
		self.hit = graphic()
		self.hit.isProtected = True
		self.assertFalse(mod.clickDesktopPoint(10, crop, -500, 200))
		mouse.SetPhysicalCursorPos.assert_not_called()
		mouse.SendInput.assert_not_called()


class BitmapTests(unittest.TestCase):
	def testScalesBoundedCropAndEncodesTopDownBgrAsRgbWithoutAlpha(self):
		firstRow = bytes((0x30, 0x20, 0x10, 0x13)) * 1280
		otherRows = bytes((0x70, 0x80, 0x90, 0x29)) * (1280 * 639)
		captureImage = Mock(return_value=firstRow + otherRows)
		bitmap = Mock(return_value=SimpleNamespace(captureImage=captureImage))
		with patch.object(mod, "screenBitmap", SimpleNamespace(ScreenBitmap=bitmap)):
			png = mod._png((-4000, -1750, -1000, -250))
		bitmap.assert_called_once_with(1280, 640)
		captureImage.assert_called_once_with(-4000, -1750, 3000, 1500)
		with Image.open(io.BytesIO(png)) as reopened:
			self.assertEqual((reopened.format, reopened.mode, reopened.size), ("PNG", "RGB", (1280, 640)))
			self.assertEqual(reopened.getpixel((0, 0)), (0x10, 0x20, 0x30))
			self.assertEqual(reopened.getpixel((1279, 639)), (0x90, 0x80, 0x70))

	def testInvalidOrAllBlackBitmapFailsBeforeEncoding(self):
		for pixels in (b"\x01", bytes((0, 0, 0, 255)) * 4):
			with self.subTest(pixels=pixels):
				bitmap = SimpleNamespace(captureImage=lambda *rect: pixels)
				with (
					patch.object(mod, "screenBitmap", SimpleNamespace(ScreenBitmap=lambda *size: bitmap)),
					patch.object(Image.Image, "save") as save,
				):
					with self.assertRaises(ValueError):
						mod._png((0, 0, 2, 2))
				save.assert_not_called()
