# Copyright (C) 2026 AccessiMind Contributors
# This file is covered by the GNU General Public License version 2 or later.

"""Store one OpenAI key for the current Windows user on this computer."""

import ctypes as ct
from ctypes import wintypes as wt
from functools import cache

_TARGET = "TouchWizAccess/OpenAI/APIKey"
_GENERIC = 1
_LOCAL_MACHINE = 2  # Persist across this user's logon sessions, without roaming.
_NOT_FOUND = 1168
_MAX_BYTES = 2560


class _Credential(ct.Structure):
	_fields_ = [
		("Flags", wt.DWORD),
		("Type", wt.DWORD),
		("TargetName", wt.LPWSTR),
		("Comment", wt.LPWSTR),
		("LastWritten", wt.FILETIME),
		("CredentialBlobSize", wt.DWORD),
		("CredentialBlob", ct.c_void_p),
		("Persist", wt.DWORD),
		("AttributeCount", wt.DWORD),
		("Attributes", ct.c_void_p),
		("TargetAlias", wt.LPWSTR),
		("UserName", wt.LPWSTR),
	]


@cache
def _api():
	api = ct.WinDLL("advapi32", use_last_error=True)
	api.CredReadW.argtypes = (wt.LPCWSTR, wt.DWORD, wt.DWORD, ct.POINTER(ct.POINTER(_Credential)))
	api.CredReadW.restype = wt.BOOL
	api.CredWriteW.argtypes = (ct.POINTER(_Credential), wt.DWORD)
	api.CredWriteW.restype = wt.BOOL
	api.CredDeleteW.argtypes = (wt.LPCWSTR, wt.DWORD, wt.DWORD)
	api.CredDeleteW.restype = wt.BOOL
	api.CredFree.argtypes = (ct.c_void_p,)
	api.CredFree.restype = None
	return api


def load():
	api = _api()
	result = ct.POINTER(_Credential)()
	if not api.CredReadW(_TARGET, _GENERIC, 0, ct.byref(result)):
		if ct.get_last_error() == _NOT_FOUND:
			return ""
		raise OSError("Credential read failed")
	try:
		size = result.contents.CredentialBlobSize
		blob = result.contents.CredentialBlob
		if not blob or not 0 < size <= _MAX_BYTES or size % 2:
			raise OSError("Invalid credential")
		try:
			return ct.string_at(blob, size).decode("utf-16-le")
		except UnicodeError:
			raise OSError("Invalid credential") from None
		finally:
			ct.memset(blob, 0, size)
	finally:
		api.CredFree(result)


def save(value: str):
	if not isinstance(value, str) or not value.strip() or not value.strip().isprintable():
		raise ValueError("Invalid key")
	try:
		data = bytearray(value.strip(), "utf-16-le")
	except UnicodeError:
		raise ValueError("Invalid key") from None
	try:
		if len(data) > _MAX_BYTES:
			raise ValueError("Key too long")
		buffer = (ct.c_ubyte * len(data)).from_buffer(data)
		credential = _Credential(
			Type=_GENERIC, TargetName=_TARGET, Persist=_LOCAL_MACHINE, UserName="OpenAI",
			CredentialBlobSize=len(data), CredentialBlob=ct.addressof(buffer),
		)
		if not _api().CredWriteW(ct.byref(credential), 0):
			raise OSError("Credential write failed")
	finally:
		data[:] = bytes(len(data))


def remove():
	if not _api().CredDeleteW(_TARGET, _GENERIC, 0) and ct.get_last_error() != _NOT_FOUND:
		raise OSError("Credential removal failed")
