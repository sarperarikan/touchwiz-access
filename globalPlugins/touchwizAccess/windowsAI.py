# Copyright (C) 2026 AccessiMind Contributors
# This file is covered by the GNU General Public License version 2 or later.

"""Describe a focused screenshot through the packaged Windows AI helper."""

import ctypes
import json
import os
import subprocess
from pathlib import Path
from threading import Lock, Thread

_ALIAS = "TouchWizWindowsAI.exe"
_PACKAGE_FAMILIES = (
	"TouchWizAccess.WindowsAI_3bc848jh1njap",  # Signed publisher
	"TouchWizAccess.WindowsAI_mw7wbm852vr0r",  # Unsigned local development publisher
)
_APPEXECLINK = 0x8000001B
_MAX_IMAGE = 8 * 1024 * 1024
_MAX_REPLY = 64 * 1024
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_STATUSES = {
	"ready", "notReady", "unsupported", "unavailable", "invalidImage", "error",
	"osUpdateNeeded", "capabilityMissing", "hardwareUnsupported", "disabled",
}


def _packageFamily(process):
	from ctypes import wintypes

	getFamily = ctypes.WinDLL("kernel32").GetPackageFamilyName
	getFamily.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.UINT), wintypes.LPWSTR)
	getFamily.restype = wintypes.LONG
	buffer = ctypes.create_unicode_buffer(128)
	length = wintypes.UINT(len(buffer))
	if getFamily(int(process._handle), ctypes.byref(length), buffer) == 0:
		return buffer.value


def _findAlias():
	localAppData = os.environ.get("LOCALAPPDATA")
	if not localAppData:
		return None
	root = Path(localAppData) / "Microsoft" / "WindowsApps"
	for family in _PACKAGE_FAMILIES:
		alias = root / family / _ALIAS
		try:
			if os.lstat(alias).st_reparse_tag == _APPEXECLINK:
				return alias, family
		except (OSError, AttributeError):
			continue
	return None


def _readReply(command, output):
	if not output or len(output) > _MAX_REPLY:
		return "error", None
	try:
		data = json.loads(output.decode("utf-8"))
	except (ValueError, RecursionError):
		return "error", None
	if not isinstance(data, dict):
		return "error", None
	status = data.get("status")
	if status == "ok" and command == "describe":
		description = data.get("description")
		if isinstance(description, str) and description.strip():
			return "ok", description.strip()
	if isinstance(status, str) and status in _STATUSES and (status != "ready" or command == "prepare"):
		return status, None
	return "error", None


class WindowsAIAnalysis:
	def __init__(self, onStatus, dispatch):
		self._onStatus = onStatus
		self._dispatch = dispatch
		self._lock = Lock()
		self._request = None
		self._process = None

	def start(self, command, image=None):
		if command not in ("describe", "prepare") or (command == "prepare" and image is not None):
			return "error"
		if command == "describe" and (
			not isinstance(image, bytes) or len(image) > _MAX_IMAGE or not image.startswith(_PNG_SIGNATURE)
		):
			return "invalidImage"
		with self._lock:
			if self._request is not None:
				return "busy"
			helper = _findAlias()
			if helper is None:
				return "missing"
			request = self._request = object()
			try:
				Thread(
					target=self._run,
					args=(request, helper, command, image),
					name="TouchWiz Windows AI",
					daemon=True,
				).start()
			except RuntimeError:
				self._request = None
				return "error"
		return "preparing" if command == "prepare" else "describing"

	def close(self):
		with self._lock:
			self._request = None
			if self._process is not None:
				try:
					self._process.kill()
				except OSError:
					pass
				self._process = None

	def _run(self, request, helper, command, image):
		alias, family = helper
		status, description = "error", None
		process = None
		try:
			with self._lock:
				if self._request is not request:
					return
				process = self._process = subprocess.Popen(
					[str(alias), command],
					stdin=subprocess.PIPE,
					stdout=subprocess.PIPE,
					stderr=subprocess.DEVNULL,
					creationflags=subprocess.CREATE_NO_WINDOW,
				)
			with process:
				try:
					if _packageFamily(process) != family:
						status = "missing"
						process.kill()
					else:
						output, _ = process.communicate(input=image, timeout=900 if command == "prepare" else 45)
						if process.returncode == 0:
							status, description = _readReply(command, output)
				except subprocess.TimeoutExpired:
					status = "timeout"
					process.kill()
					process.communicate()
				except OSError:
					process.kill()
		except OSError:
			pass
		finally:
			with self._lock:
				if self._process is process:
					self._process = None
			self._dispatch(self._deliver, request, status, description)

	def _deliver(self, request, status, description):
		with self._lock:
			if self._request is not request:
				return
			self._request = None
		self._onStatus(status, description)
