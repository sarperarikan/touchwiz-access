# Copyright (C) 2026 AccessiMind Contributors
# This file is covered by the GNU General Public License version 2 or later.

"""Capture the visible rectangle of the current foreground content."""

import ctypes
import io
import os
from ctypes import wintypes
from functools import cache

import api
import eventHandler
import screenBitmap
import textInfos
import winUser
from comtypes import COMError
from controlTypes import Role, State
from PIL import Image
from utils.security import isLockScreenModeActive, isRunningOnSecureDesktop
from winBindings import user32

from .rotor import getDocument

_MAX_EDGE = 1280
_MAX_INPUT_PIXELS = 24_000_000
_ERRORS = (AttributeError, COMError, LookupError, OSError, RuntimeError, TypeError, ValueError)
_DWMWA_EXTENDED_FRAME_BOUNDS = 9
_DWMWA_CLOAKED = 14
_CONTAINER_ROLES = {Role.APPLICATION, Role.DOCUMENT, Role.FRAME, Role.PANE, Role.SCROLLPANE, Role.WINDOW}
_HIT_ANCESTOR_ROLES = _CONTAINER_ROLES | {Role.GROUPING, Role.SECTION}


class _MonitorInfo(ctypes.Structure):
	_fields_ = (
		("cbSize", wintypes.DWORD),
		("rcMonitor", wintypes.RECT),
		("rcWork", wintypes.RECT),
		("dwFlags", wintypes.DWORD),
	)


@cache
def _monitorApi():
	dll = ctypes.WinDLL("user32")
	monitorFromRect = dll.MonitorFromRect
	monitorFromRect.argtypes = (ctypes.POINTER(wintypes.RECT), wintypes.DWORD)
	monitorFromRect.restype = wintypes.HMONITOR
	getMonitorInfo = dll.GetMonitorInfoW
	getMonitorInfo.argtypes = (wintypes.HMONITOR, ctypes.POINTER(_MonitorInfo))
	getMonitorInfo.restype = wintypes.BOOL
	return monitorFromRect, getMonitorInfo


@cache
def _dwmApi():
	getWindowAttribute = ctypes.WinDLL("dwmapi").DwmGetWindowAttribute
	getWindowAttribute.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
	getWindowAttribute.restype = ctypes.c_long
	return getWindowAttribute


def _region(rect):
	return rect.left, rect.top, rect.right, rect.bottom



def _intersection(first, second):
	crop = (
		max(first[0], second[0]), max(first[1], second[1]),
		min(first[2], second[2]), min(first[3], second[3]),
	)
	return crop if crop[0] < crop[2] and crop[1] < crop[3] else None


def _monitorBounds(crop):
	monitorFromRect, getMonitorInfo = _monitorApi()
	monitor = monitorFromRect(ctypes.byref(wintypes.RECT(*crop)), 0)  # MONITOR_DEFAULTTONULL
	info = _MonitorInfo(cbSize=ctypes.sizeof(_MonitorInfo))
	return _region(info.rcMonitor) if monitor and getMonitorInfo(monitor, ctypes.byref(info)) else None


def _clientBounds(hwnd):
	rect = winUser.getClientRect(hwnd)
	start = wintypes.POINT(rect.left, rect.top)
	end = wintypes.POINT(rect.right, rect.bottom)
	if not (user32.ClientToScreen(hwnd, ctypes.byref(start)) and user32.ClientToScreen(hwnd, ctypes.byref(end))):
		raise OSError("The client rectangle could not be located")
	return min(start.x, end.x), min(start.y, end.y), max(start.x, end.x), max(start.y, end.y)


def _windowBounds(hwnd):
	attribute = _dwmApi()
	cloaked = wintypes.DWORD()
	if attribute(hwnd, _DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked)) == 0 and cloaked.value:
		return None
	rect = wintypes.RECT()
	if (
		attribute(hwnd, _DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(rect), ctypes.sizeof(rect)) != 0
		and not user32.GetWindowRect(hwnd, ctypes.byref(rect))
	):
		raise OSError("An overlapping window could not be located")
	return _region(rect)


def _ownHighlighter(hwnd):
	# A screen-sized, click-through outline does not hide the focused window.
	try:
		if winUser.getClassName(hwnd) != "NVDAHighlighter" or winUser.getWindowThreadProcessID(hwnd)[0] != os.getpid():
			return False
		style = ctypes.WinDLL("user32").GetWindowLongW
		style.argtypes = (wintypes.HWND, ctypes.c_int)
		style.restype = wintypes.LONG
		flags = 0x08080020  # NOACTIVATE, LAYERED, TRANSPARENT
		return style(hwnd, -20) & flags == flags
	except _ERRORS:
		return False


def _unoccluded(hwnd, crop):
	# Scan top-level windows from the top of the Z order. Even an unfocused topmost
	# popup can cover the image and leak another application's pixels into the crop.
	window = winUser.getTopWindow(0)
	seen = set()
	while window and window != hwnd:
		if window in seen:
			return False
		seen.add(window)
		if winUser.isWindowVisible(window) and not _ownHighlighter(window):
			bounds = _windowBounds(window)
			if bounds is not None and _intersection(bounds, crop) is not None:
				return False
		window = winUser.getWindow(window, winUser.GW_HWNDNEXT)
	return window == hwnd



def _visibleCrop(hwnd, target, crop):
	ancestor = getattr(target, "parent", None)
	for _ in range(8):
		if ancestor is None or ancestor.windowHandle != target.windowHandle:
			break
		if ancestor.role == Role.SCROLLPANE and ancestor.location is not None:
			crop = _intersection(crop, _region(ancestor.location))
			if crop is None:
				return None
		ancestor = getattr(ancestor, "parent", None)

	# Native window ancestors may clip a control without changing its accessible rectangle.
	window = target.windowHandle
	seen = set()
	while window and window not in seen:
		seen.add(window)
		if not winUser.isWindowVisible(window):
			return None
		client = _clientBounds(window)
		crop = _intersection(crop, client)
		if crop is None:
			return None
		if window == hwnd:
			monitor = _monitorBounds(crop)
			crop = _intersection(crop, monitor) if monitor is not None else None
			if crop in (None, client, monitor) or not _unoccluded(hwnd, crop):
				return None
			return crop
		window = user32.GetAncestor(window, 1)  # GA_PARENT
	return None


def _sameAccessibleHit(hit, target):
	# Focus and hit testing can return distinct NVDA wrappers for one MSAA
	# child. Never infer identity from the rectangle or role alone.
	if hit == target:
		return True
	pid = getattr(target, "processID", None)
	child = getattr(target, "IAccessibleChildID", None)
	if (
		not pid or getattr(hit, "processID", None) != pid
		or child is None or getattr(hit, "IAccessibleChildID", None) != child
		or hit.windowHandle != target.windowHandle or hit.role != target.role
		or hit.location != target.location or not target.location
		or hit.states.intersection({State.PROTECTED, State.INVISIBLE, State.OFFSCREEN})
		or getattr(hit, "isProtected", False)
	):
		return False
	unique = getattr(target, "IA2UniqueID", None)
	if unique:
		return unique == getattr(hit, "IA2UniqueID", None)
	identity = getattr(target, "IAccessibleIdentity", None)
	return bool(
		target.role == Role.LISTITEM and child > 0 and identity
		and identity == getattr(hit, "IAccessibleIdentity", None)
	)


def _seenAtPoints(target, crop):
	# A screen-reader provider may expose text but hit-test to its structural ancestor.
	ancestors = []
	ancestor = getattr(target, "parent", None)
	for _ in range(8):
		if ancestor is None or ancestor.windowHandle != target.windowHandle:
			break
		if ancestor.role in _HIT_ANCESTOR_ROLES:
			ancestors.append(ancestor)
		ancestor = getattr(ancestor, "parent", None)

	left, top, right, bottom = crop
	desktop = api.getDesktopObject()
	# Explorer hit-tests the blank corners around the icon and its caption
	# to the containing list. Require a positive hit on the item as well.
	iconList = None
	if (
		target.role == Role.LISTITEM and getattr(target, "parent", None) is not None
		and target.parent.role == Role.LIST and target.parent.windowHandle == target.windowHandle
		and winUser.getClassName(target.windowHandle) == "SysListView32"
	):
		iconList = target.parent
	foundItem = False
	points = {
		(left, top),
		(right - 1, top),
		(left, bottom - 1),
		(right - 1, bottom - 1),
		((left + right - 1) // 2, (top + bottom - 1) // 2),
	}
	if iconList is not None:
		points.add(((left + right - 1) // 2, top + (bottom - top) // 4))
	for x, y in points:
		hit = desktop.objectFromPoint(x, y)
		if iconList is not None and hit is not None and hit.role == Role.LIST and (
			hit.windowHandle == iconList.windowHandle and not getattr(hit, "isProtected", False)
			and State.PROTECTED not in hit.states and (hit == iconList or (
				getattr(hit, "IAccessibleIdentity", None)
				and hit.IAccessibleIdentity == getattr(iconList, "IAccessibleIdentity", None)
			))
		):
			continue
		if any(hit == ancestor for ancestor in ancestors):
			continue
		for _ in range(8):
			if hit is None:
				return False
			if _sameAccessibleHit(hit, target):
				foundItem = True
				break
			hit = getattr(hit, "parent", None)
		else:
			return False
	return iconList is None or foundItem


def _screenCurtainActive():
	try:
		from screenCurtain import screenCurtain
	except ImportError:
		# Older supported NVDA builds expose it as a Vision provider.
		from vision import handler

		return any(info.providerId == "screenCurtain" for info in handler.getActiveProviderInfos())
	return screenCurtain is not None and screenCurtain.enabled


def _captureBlocked():
	if isRunningOnSecureDesktop() or isLockScreenModeActive() or _screenCurtainActive():
		return True
	try:
		import _magnifier
	except ImportError:
		return False
	return _magnifier.isActive()



def _lineBounds(info):
	info.expand(textInfos.UNIT_LINE)
	rects = [_region(rect) for rect in info.boundingRects if rect.left < rect.right and rect.top < rect.bottom]
	if not rects:
		return None
	return min(r[0] for r in rects), min(r[1] for r in rects), max(r[2] for r in rects), max(r[3] for r in rects)


def _focusedContent(focus):
	if focus.role not in _CONTAINER_ROLES or State.EDITABLE in focus.states:
		return focus, _region(focus.location)

	document = getDocument()
	if document is not None and not document.passThrough:
		root = document.rootNVDAObject
		viewport = _region(root.location)
		info = document.makeTextInfo(textInfos.POSITION_CARET)
		target = info.NVDAObjectAtStart
		if target is not None and target != root and target.role not in _CONTAINER_ROLES:
			bounds = _region(target.location) if target.location is not None else None
			if bounds is not None and (bounds := _intersection(bounds, viewport)) is not None:
				return target, bounds
		bounds = _lineBounds(info)
		return root, _intersection(bounds, viewport) if bounds is not None else None

	if focus.role == Role.DOCUMENT:
		return focus, _lineBounds(focus.makeTextInfo(textInfos.POSITION_CARET))
	return focus, _region(focus.location)


def _focusMatches(focus, hwnd):
	return (
		hwnd
		and api.getFocusObject() is focus
		and not eventHandler.isPendingEvents("gainFocus")
		and winUser.getForegroundWindow() == hwnd
		and winUser.isDescendantWindow(hwnd, focus.windowHandle)
	)



def _desktopObject(obj):
	desktopRole = getattr(Role, "DESKTOP", None)
	if desktopRole is not None and obj.role == desktopRole:
		return True
	desktopWindow = getattr(winUser, "getDesktopWindow", None)
	return desktopWindow is not None and obj.windowHandle == desktopWindow()


def _protectedBranch(obj, hwnd):
	# A text child can omit the protected state that its containing edit exposes.
	# Follow only this accessibility branch while it belongs to the source window.
	seen = []
	for _ in range(24):
		if obj is None or obj in seen:
			break
		window = obj.windowHandle
		if window and not winUser.isDescendantWindow(hwnd, window):
			break
		seen.append(obj)
		invalidate = getattr(obj, "invalidateCache", None)
		if invalidate is not None:
			invalidate()
		if getattr(obj, "isProtected", False) or State.PROTECTED in getattr(obj, "states", ()):
			return True
		obj = getattr(obj, "parent", None)
	return False


def _captureState(focus, hwnd, previousTarget, previousCrop):
	if _captureBlocked():
		return None, None, "blocked"
	# NVDA can cache accessibility properties for a whole core cycle.
	invalidate = getattr(focus, "invalidateCache", None)
	if invalidate is not None:
		invalidate()
	if not _focusMatches(focus, hwnd):
		return None, None, "imageUnavailable"
	if _desktopObject(focus):
		return None, None, "imageUnavailable"
	if _protectedBranch(focus, hwnd):
		return None, None, "protected"
	if previousTarget is not None and previousTarget is not focus:
		invalidate = getattr(previousTarget, "invalidateCache", None)
		if invalidate is not None:
			invalidate()

	target, bounds = _focusedContent(focus)
	if previousTarget is not None and target != previousTarget:
		return None, None, "imageUnavailable"
	if _desktopObject(target):
		return None, None, "imageUnavailable"
	if target is not focus and _protectedBranch(target, hwnd):
		return None, None, "protected"
	if not bounds or target.states.intersection({State.INVISIBLE, State.OFFSCREEN}):
		return None, None, "imageUnavailable"
	if not winUser.isDescendantWindow(hwnd, target.windowHandle):
		return None, None, "imageUnavailable"
	crop = _visibleCrop(hwnd, target, bounds)
	if crop is None or (previousCrop is not None and crop != previousCrop):
		return None, None, "imageUnavailable"
	left, top, right, bottom = crop
	if (right - left) * (bottom - top) > _MAX_INPUT_PIXELS or not _seenAtPoints(target, crop):
		return None, None, "imageUnavailable"
	if _captureBlocked():
		return None, None, "blocked"
	if not _focusMatches(focus, hwnd):
		return None, None, "imageUnavailable"
	return target, crop, None


def _png(crop, maxEdge=_MAX_EDGE, compressLevel=6):
	left, top, right, bottom = crop
	width, height = right - left, bottom - top
	scale = min(1, maxEdge / max(width, height))
	outWidth = max(1, round(width * scale))
	outHeight = max(1, round(height * scale))
	bitmap = screenBitmap.ScreenBitmap(outWidth, outHeight)
	pixels = bytes(bitmap.captureImage(left, top, width, height))
	if len(pixels) != outWidth * outHeight * 4:
		raise ValueError("Unexpected screen bitmap size")
	image = Image.frombytes("RGB", (outWidth, outHeight), pixels, "raw", "BGRX")
	if image.getbbox() is None:
		raise ValueError("The screen bitmap was blank")
	result = io.BytesIO()
	image.save(result, format="PNG", compress_level=compressLevel)
	return result.getvalue()



def getFocusedAnalysisImage(*, context=None):
	"""Return a current focus screenshot, or a reason when the crop is unavailable."""
	if isRunningOnSecureDesktop() or isLockScreenModeActive():
		return None, "blocked"
	focus = api.getFocusObject()
	hwnd = winUser.getForegroundWindow()
	if focus is None:
		return None, "imageUnavailable"
	try:
		target, crop, reason = _captureState(focus, hwnd, None, None)
		if reason is not None:
			return None, reason
		png = _png(crop)
		verified, _, reason = _captureState(focus, hwnd, target, crop)
		if reason is not None:
			return None, reason
		if context is not None and verified.role in (Role.LISTITEM, Role.BUTTON, Role.GRAPHIC, Role.LINK):
			# Only expose the verified object's label, never edit values or surrounding text.
			try:
				name = getattr(verified, "name", None)
				if isinstance(name, str) and name.strip():
					kind = "desktop icon" if verified.role == Role.LISTITEM and winUser.getClassName(hwnd) in (
						"Progman", "WorkerW"
					) else verified.role.name.lower()
					context.update(kind=kind, label=name.strip()[:180])
			except _ERRORS:
				pass
		return png, None
	except _ERRORS:
		return None, "imageUnavailable"



def _applicationWindow(hwnd):
	# Desktop icons can have ordinary list item roles under the shell's desktop window.
	if winUser.getClassName(hwnd) in ("Progman", "WorkerW", "#32769", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
		return False
	if not winUser.isWindowVisible(hwnd) or _windowBounds(hwnd) is None:
		return False
	# A transparent or layered window may reveal another application underneath.
	getStyle = ctypes.WinDLL("user32", use_last_error=True).GetWindowLongW
	getStyle.argtypes = (wintypes.HWND, ctypes.c_int)
	getStyle.restype = wintypes.LONG
	ctypes.set_last_error(0)
	style = getStyle(hwnd, -20)  # GWL_EXSTYLE
	if not style and ctypes.get_last_error():
		return False
	return not style & (0x00080000 | 0x00000020)  # WS_EX_LAYERED | WS_EX_TRANSPARENT


def _windowCaptureState(focus, hwnd):
	if _captureBlocked():
		return None, "blocked"
	if not _focusMatches(focus, hwnd) or not _applicationWindow(hwnd):
		return None, "imageUnavailable"
	if _protectedBranch(focus, hwnd):
		return None, "protected"
	if _desktopObject(focus) or focus.states.intersection({State.INVISIBLE, State.OFFSCREEN}):
		return None, "imageUnavailable"
	client = _clientBounds(hwnd)
	monitor = _monitorBounds(client)
	crop = _intersection(client, monitor) if monitor is not None else None
	if crop is None or not _unoccluded(hwnd, crop):
		return None, "imageUnavailable"
	left, top, right, bottom = crop
	if (right - left) * (bottom - top) > _MAX_INPUT_PIXELS:
		return None, "imageUnavailable"
	if _captureBlocked():
		return None, "blocked"
	if not _focusMatches(focus, hwnd):
		return None, "imageUnavailable"
	return crop, None


def getWindowObservation():
	"""For explicit window sharing only. Never fall back to a desktop screenshot."""
	try:
		if _captureBlocked():
			return None, None, "blocked"
		focus = api.getFocusObject()
		if focus is None:
			return None, None, "imageUnavailable"
		hwnd = winUser.getForegroundWindow()
		crop, reason = _windowCaptureState(focus, hwnd)
		if reason is not None:
			return None, None, reason
		png = _png(crop)
		verified, reason = _windowCaptureState(focus, hwnd)
		if reason is not None or verified != crop:
			return None, None, reason or "imageUnavailable"
		return png, crop, None
	except _ERRORS:
		return None, None, "imageUnavailable"


def getWindowAnalysisImage():
	png, _, reason = getWindowObservation()
	return png, reason


def desktopBounds():
	# SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN
	left, top, width, height = (user32.GetSystemMetrics(index) for index in range(76, 80))
	if width <= 0 or height <= 0:
		raise ValueError("Invalid virtual screen bounds")
	return left, top, left + width, top + height


def _desktopState(focus, hwnd):
	if _captureBlocked():
		return "blocked"
	if focus is None or not _focusMatches(focus, hwnd):
		return "imageUnavailable"
	if _protectedBranch(focus, hwnd):
		return "protected"
	if _captureBlocked():
		return "blocked"
	if not _focusMatches(focus, hwnd):
		return "imageUnavailable"
	return None


def isDesktopSafe():
	"""Check current desktop and focus without collecting any pixels."""
	try:
		return not _captureBlocked() and _desktopState(api.getFocusObject(), winUser.getForegroundWindow()) is None
	except _ERRORS:
		return False


def captureDesktopPixels(crop):
	"""Worker-only pixel copy. Caller must verify safety and focus on the GUI thread before and after."""
	if crop != desktopBounds():
		raise ValueError("Virtual screen bounds changed")
	png = _png(crop, maxEdge=1600, compressLevel=1)
	if crop != desktopBounds():
		raise ValueError("Virtual screen bounds changed")
	return png


def getDesktopObservation():
	"""Explicit sharing of all monitors, including unrelated visible windows."""
	try:
		if _captureBlocked():
			return None, None, "blocked"
		focus = api.getFocusObject()
		hwnd = winUser.getForegroundWindow()
		reason = _desktopState(focus, hwnd)
		if reason is not None:
			return None, None, reason
		crop = desktopBounds()
		png = captureDesktopPixels(crop)
		reason = _desktopState(focus, hwnd)
		if reason is not None or crop != desktopBounds():
			return None, None, reason or "imageUnavailable"
		return png, crop, None
	except _ERRORS:
		return None, None, "imageUnavailable"


class _MouseInput(ctypes.Structure):
	_fields_ = (
		("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
		("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t),
	)


class _Input(ctypes.Structure):
	# MOUSEINPUT is the largest member of the INPUT union on both x86 and x64.
	_fields_ = (("type", wintypes.DWORD), ("mi", _MouseInput))


@cache
def _mouseApi():
	dll = ctypes.WinDLL("user32")
	dll.WindowFromPoint.argtypes = (wintypes.POINT,)
	dll.WindowFromPoint.restype = wintypes.HWND
	dll.SetPhysicalCursorPos.argtypes = (ctypes.c_int, ctypes.c_int)
	dll.SetPhysicalCursorPos.restype = wintypes.BOOL
	dll.GetPhysicalCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
	dll.GetPhysicalCursorPos.restype = wintypes.BOOL
	dll.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(_Input), ctypes.c_int)
	dll.SendInput.restype = wintypes.UINT
	return dll


def desktopPointOwner(x, y):
	"""Return the root window at a physical point, including its non-client area."""
	try:
		if type(x) is not int or type(y) is not int or not isDesktopSafe():
			return None
		left, top, right, bottom = desktopBounds()
		if not (left <= x < right and top <= y < bottom) or not _monitorBounds((x, y, x + 1, y + 1)):
			return None
		hit = _mouseApi().WindowFromPoint(wintypes.POINT(x, y))
		root = user32.GetAncestor(hit, 2) if hit else None  # GA_ROOT
		return root if root and winUser.isWindowVisible(root) else None
	except _ERRORS:
		return None


def _safePoint(mouse, focus, hwnd, crop, x, y, desktop):
	if desktop:
		if _desktopState(focus, hwnd) or desktopBounds() != crop or not _applicationWindow(hwnd):
			return False
		# Allow the foreground frame and caption but never a different visible window.
		point = (x, y, x + 1, y + 1)
		frame = _windowBounds(hwnd)
		if not frame or not _intersection(frame, point) or not _monitorBounds(point) or not _unoccluded(hwnd, point):
			return False
	elif _windowCaptureState(focus, hwnd) != (crop, None):
		return False
	hit = api.getDesktopObject().objectFromPoint(x, y)
	if not hit or not winUser.isDescendantWindow(hwnd, hit.windowHandle) or _protectedBranch(hit, hwnd):
		return False
	window = mouse.WindowFromPoint(wintypes.POINT(x, y))
	return (
		bool(window) and winUser.isDescendantWindow(hwnd, window)
		and not any(mouse.GetAsyncKeyState(key) & 0x8000 for key in (1, 2, 4, 5, 6, 16, 17, 18, 91, 92))
		and not _captureBlocked() and _focusMatches(focus, hwnd)
	)


def clickWindowPoint(hwnd, crop, x, y):
	"""Click an approved physical pixel only if the original visible client still owns it."""
	return _clickPoint(hwnd, crop, x, y, desktop=False)


def clickDesktopPoint(hwnd, crop, x, y):
	"""Click a physical virtual-screen point only within the foreground application."""
	return _clickPoint(hwnd, crop, x, y, desktop=True)


def _clickPoint(hwnd, crop, x, y, desktop):
	if type(hwnd) is not int or type(x) is not int or type(y) is not int:
		return False
	if type(crop) is not tuple or len(crop) != 4 or any(type(v) is not int for v in crop):
		return False
	left, top, right, bottom = crop
	if not (left <= x < right and top <= y < bottom):
		return False
	try:
		if _captureBlocked() or not hwnd or winUser.getForegroundWindow() != hwnd:
			return False
		focus = api.getFocusObject()
		mouse = _mouseApi()
		if focus is None or not _safePoint(mouse, focus, hwnd, crop, x, y, desktop):
			return False
		if not mouse.SetPhysicalCursorPos(x, y):
			return False
		# Hover can open another window or change focus. Verify again before pressing.
		if not _safePoint(mouse, focus, hwnd, crop, x, y, desktop):
			return False
		point = wintypes.POINT()
		if not mouse.GetPhysicalCursorPos(ctypes.byref(point)) or (point.x, point.y) != (x, y):
			return False
		events = (_Input * 2)()
		events[0].mi.dwFlags = 0x0002  # MOUSEEVENTF_LEFTDOWN
		events[1].mi.dwFlags = 0x0004  # MOUSEEVENTF_LEFTUP
		count = mouse.SendInput(2, events, ctypes.sizeof(_Input))
		if count == 1:
			mouse.SendInput(1, ctypes.pointer(events[1]), ctypes.sizeof(_Input))
		return count == 2
	except _ERRORS:
		return False
