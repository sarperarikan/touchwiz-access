# Copyright (C) 2026 AccessiMind Contributors
# This file is covered by the GNU General Public License version 2 or later.

"""Identify top-level application windows and request normal window operations."""

import ctypes
import ntpath
import os
from ctypes import wintypes as w

_user = ctypes.WinDLL("user32")
_kernel = ctypes.WinDLL("kernel32")
_dwm = ctypes.WinDLL("dwmapi")
_EnumProc = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
_SHELL = {"progman", "workerw", "#32769", "shell_traywnd", "shell_secondarytraywnd"}
_GA_ROOT = 2
_GA_ROOTOWNER = 3
_DWMWA_CLOAKED = 14
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SW_RESTORE = 9
_SW_MAXIMIZE = 3
_GWL_STYLE = -16
_GWL_EXSTYLE = -20
_WS_THICKFRAME = 0x00040000
_WS_MAXIMIZEBOX = 0x00010000
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_NOACTIVATE = 0x08000000
_WM_CLOSE = 0x0010


def _bind(dll, name, result, *args):
	fn = getattr(dll, name)
	fn.argtypes = args
	fn.restype = result
	return fn


_enum = _bind(_user, "EnumWindows", w.BOOL, _EnumProc, w.LPARAM)
_visible = _bind(_user, "IsWindowVisible", w.BOOL, w.HWND)
_ancestor = _bind(_user, "GetAncestor", w.HWND, w.HWND, w.UINT)
_owner = _bind(_user, "GetWindowThreadProcessId", w.DWORD, w.HWND, ctypes.POINTER(w.DWORD))
_className = _bind(_user, "GetClassNameW", ctypes.c_int, w.HWND, w.LPWSTR, ctypes.c_int)
_title = _bind(_user, "GetWindowTextW", ctypes.c_int, w.HWND, w.LPWSTR, ctypes.c_int)
_iconic = _bind(_user, "IsIconic", w.BOOL, w.HWND)
_current = _bind(_user, "GetForegroundWindow", w.HWND)
_zoomed = _bind(_user, "IsZoomed", w.BOOL, w.HWND)
_style = _bind(_user, "GetWindowLongW", w.LONG, w.HWND, ctypes.c_int)
_show = _bind(_user, "ShowWindowAsync", w.BOOL, w.HWND, ctypes.c_int)
_foreground = _bind(_user, "SetForegroundWindow", w.BOOL, w.HWND)
_post = _bind(_user, "PostMessageW", w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
_attribute = _bind(_dwm, "DwmGetWindowAttribute", w.LONG, w.HWND, w.DWORD, ctypes.c_void_p, w.DWORD)
_open = _bind(_kernel, "OpenProcess", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
_query = _bind(_kernel, "QueryFullProcessImageNameW", w.BOOL, w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD))
_release = _bind(_kernel, "CloseHandle", w.BOOL, w.HANDLE)


def _pid(hwnd):
	pid = w.DWORD()
	return pid.value if _owner(hwnd, ctypes.byref(pid)) else 0


def _executable(pid):
	handle = _open(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
	if not handle:
		return ""
	try:
		buffer = ctypes.create_unicode_buffer(32768)
		size = w.DWORD(len(buffer))
		if _query(handle, 0, buffer, ctypes.byref(size)):
			return ntpath.basename(buffer.value)
		return ""
	finally:
		_release(handle)


def _eligible(hwnd, pid):
	if type(hwnd) is not int or type(pid) is not int or hwnd <= 0 or pid <= 0 or pid == os.getpid():
		return False
	if _ancestor(hwnd, _GA_ROOT) != hwnd or not _visible(hwnd):
		return False
	name = ctypes.create_unicode_buffer(256)
	if not _className(hwnd, name, len(name)) or name.value.casefold() in _SHELL:
		return False
	cloak = w.DWORD()
	if _attribute(hwnd, _DWMWA_CLOAKED, ctypes.byref(cloak), ctypes.sizeof(cloak)) != 0 or cloak.value:
		return False
	return _pid(hwnd) == pid


def windows():
	"""Return visible windows in Z order. Keep minimized windows and never read our own titles."""
	result = []
	executables = {}

	@_EnumProc
	def visit(hwnd, _):
		try:
			pid = _pid(hwnd)
			if _eligible(hwnd, pid):
				if pid not in executables:
					executables[pid] = _executable(pid)
				title = ctypes.create_unicode_buffer(1024)
				_title(hwnd, title, len(title))
				if _pid(hwnd) == pid:
					result.append((hwnd, pid, executables[pid], title.value))
		except OSError:
			pass  # A window may disappear during enumeration.
		return True

	return result if _enum(visit, 0) else []


def activate(hwnd, pid):
	"""Request foreground activation. Windows may refuse it or finish restoring later."""
	try:
		if not _eligible(hwnd, pid):
			return False
		if _iconic(hwnd) and (not _show(hwnd, _SW_RESTORE) or not _eligible(hwnd, pid)):
			return False
		return bool(_foreground(hwnd))
	except (OSError, OverflowError, ctypes.ArgumentError):
		return False


def maximize(hwnd):
	"""Request normal maximization of a resizable foreground main window."""
	try:
		if type(hwnd) is not int or not hwnd or _current() != hwnd:
			return False
		pid = _pid(hwnd)
		if not _eligible(hwnd, pid) or _ancestor(hwnd, _GA_ROOTOWNER) != hwnd:
			return False
		required = _WS_THICKFRAME | _WS_MAXIMIZEBOX
		if _style(hwnd, _GWL_STYLE) & required != required:
			return False
		if _style(hwnd, _GWL_EXSTYLE) & (_WS_EX_TOOLWINDOW | _WS_EX_NOACTIVATE):
			return False
		if _iconic(hwnd) or _zoomed(hwnd) or _pid(hwnd) != pid or _current() != hwnd:
			return False
		return bool(_show(hwnd, _SW_MAXIMIZE))
	except (OSError, OverflowError, ctypes.ArgumentError):
		return False


def close(hwnd, pid):
	"""Request a normal close. The application may show a save dialog or cancel."""
	try:
		return _eligible(hwnd, pid) and bool(_post(hwnd, _WM_CLOSE, 0, 0))
	except (OSError, OverflowError, ctypes.ArgumentError):
		return False


def related(hwnd, original):
	"""Return whether the two windows share a valid root owner, including owned dialogs."""
	try:
		if type(hwnd) is not int or type(original) is not int or hwnd <= 0 or original <= 0:
			return False
		root = _ancestor(original, _GA_ROOTOWNER)
		return bool(root) and _ancestor(hwnd, _GA_ROOTOWNER) == root
	except (OSError, OverflowError, ctypes.ArgumentError):
		return False
