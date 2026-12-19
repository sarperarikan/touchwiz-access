# Copyright (C) 2026 AccessiMind Contributors
# This file is covered by the GNU General Public License version 2 or later.

"""Discover local Start menu applications. Never interpret the caller's ID as a path."""

import json
import os
import re
import subprocess
from hashlib import sha256
from pathlib import Path

_ALIASES = {
	"Microsoft.WindowsNotepad_8wekyb3d8bbwe!App": ("Notepad", "Not Defteri"),
	"Microsoft.WindowsCalculator_8wekyb3d8bbwe!App": ("Calculator", "Hesap Makinesi"),
	"Microsoft.Paint_8wekyb3d8bbwe!App": ("Paint", "MS Paint"),
	"Microsoft.Windows.Explorer": ("File Explorer", "Dosya Gezgini"),
	"windows.immersivecontrolpanel_cw5n1h2txyewy!microsoft.windows.immersivecontrolpanel": (
		"Settings", "Ayarlar", "Windows Settings", "Windows Ayarları",
	),
}
_CATALOG = {}
_QUERY = """
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
ConvertTo-Json -Compress -InputObject @(Get-StartApps | Select-Object Name,AppID)
"""


def _readApps():
	# A frozen NVDA build may be 32-bit on a 64-bit system.
	root = Path(os.environ["SystemRoot"])
	system = "Sysnative" if os.environ.get("PROCESSOR_ARCHITEW6432") else "System32"
	folder = root / system / "WindowsPowerShell" / "v1.0"
	env = os.environ.copy()
	env["PSModulePath"] = str(root / "System32/WindowsPowerShell/v1.0/Modules")
	result = subprocess.run(
		[str(folder / "powershell.exe"), "-NoLogo", "-NonInteractive", "-NoProfile", "-Command", _QUERY],
		stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
		cwd=str(root), env=env, creationflags=subprocess.CREATE_NO_WINDOW, timeout=15, check=True,
	)
	return json.loads(result.stdout.decode("utf-8-sig"))


def _validId(value):
	if not isinstance(value, str) or not 0 < len(value) <= 512 or ".." in value:
		return False
	# Desktop shortcuts may have a known-folder GUID followed by a relative executable name.
	if "\\" in value:
		base, *parts = value.split("\\")
		return bool(
			re.fullmatch(r"\{[\da-fA-F]{8}(?:-[\da-fA-F]{4}){3}-[\da-fA-F]{12}\}", base)
			and all(re.fullmatch(r"[\w+(). -]+", part) and not part.endswith((" ", ".")) for part in parts)
			and parts[-1].lower().endswith(".exe")
		)
	return bool(re.fullmatch(r"[\w][\w.!+{} -]*", value))


def apps():
	"""Refresh on a worker thread and return only labels and opaque launch handles."""
	global _CATALOG
	catalog = {}
	entries = set()
	try:
		rows = _readApps()
	except (OSError, ValueError, subprocess.SubprocessError):
		rows = []
	for row in rows if isinstance(rows, list) else ():
		if not isinstance(row, dict):
			continue
		name, appId = row.get("Name"), row.get("AppID")
		if not isinstance(name, str) or not name.strip() or not name.isprintable() or len(name) > 160:
			continue
		if not _validId(appId):
			continue
		token = sha256(appId.encode("utf-8")).hexdigest()[:24]
		catalog[token] = appId
		for label in (name.strip(), *_ALIASES.get(appId, ())):
			entries.add((label, token))
	_CATALOG = catalog
	return sorted(entries, key=lambda item: (item[0].casefold(), item[1]))


def launch(opaque_id):
	"""True means Windows accepted the request, not that focus has changed."""
	appId = _CATALOG.get(opaque_id) if isinstance(opaque_id, str) else None
	if appId is None:
		return False
	try:
		os.startfile("shell:AppsFolder\\" + appId, "open")
	except OSError:
		return False
	return True
