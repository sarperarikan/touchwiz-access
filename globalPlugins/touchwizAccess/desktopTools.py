# This file is covered by the GNU General Public License version 2 or later.
"""The tools exposed to a single GPT Live session. No shell or arbitrary key sequences."""

import ctypes
import io
import re
import struct
import unicodedata
from ctypes import wintypes

from PIL import Image, ImageChops

WINDOWS_KEYS = {
	"Win+I": "windows+i", "Win+U": "windows+u", "Win+A": "windows+a",
	"Win+E": "windows+e", "Win+S": "windows+s", "Win+D": "windows+d",
	"Win+Tab": "windows+tab", "Alt+Tab": "alt+tab", "Alt+Shift+Tab": "alt+shift+tab",
}
NVDA_KEYS = {
	"NVDA+N": "showGui", "NVDA+Ctrl+G": "activateGeneralSettingsDialog",
	"NVDA+Ctrl+V": "activateVoiceDialog", "NVDA+Ctrl+S": "activateSynthesizerDialog",
	"NVDA+Ctrl+K": "activateKeyboardSettingsDialog", "NVDA+Ctrl+M": "activateMouseSettingsDialog",
	"NVDA+Ctrl+A": "activateBrailleSettingsDialog", "NVDA+Ctrl+U": "activateAudioSettingsDialog",
	"NVDA+Ctrl+O": "activateObjectPresentationDialog", "NVDA+Ctrl+D": "activateDocumentFormattingDialog",
	"NVDA+Ctrl+Up": "increaseSynthSetting", "NVDA+Ctrl+Down": "decreaseSynthSetting",
	"NVDA+Ctrl+Left": "previousSynthSetting", "NVDA+Ctrl+Right": "nextSynthSetting",
	"NVDA+Tab": "reportCurrentFocus", "NVDA+T": "title", "NVDA+F12": "dateTime",
	"NVDA+End": "reportStatusLine", "NVDA+Up": "reportCurrentLine", "NVDA+Down": "sayAll",
	"NVDA+Shift+B": "say_battery_status",
}
WORD_KEYS = {"Ctrl+N": "control+n", "Ctrl+B": "control+b", "Ctrl+I": "control+i",
	"Ctrl+U": "control+u", "Ctrl+End": "control+end", "Ctrl+Home": "control+home"}
KEYS = {
	**WINDOWS_KEYS, **WORD_KEYS, "Escape": "escape", "Ctrl+Tab": "control+tab",
	"Ctrl+Shift+Tab": "control+shift+tab",
	"Tab": "tab", "Shift+Tab": "shift+tab", "PageDown": "pageDown", "PageUp": "pageUp",
	"Up": "upArrow", "Down": "downArrow", "Left": "leftArrow", "Right": "rightArrow",
	"Home": "home", "End": "end", "Enter": "enter", "Space": "space", "Ctrl+F": "control+f",
	"Ctrl+L": "control+l", "Ctrl+T": "control+t", "Ctrl+K": "control+k", "Alt+Left": "alt+leftArrow",
}
READ = {"focus": "reportCurrentFocus", "title": "title", "status": "reportStatusLine"}
EFFECT = {
	"type": "string", "enum": ["routine", "consequential", "uncertain"],
	"description": "Drafting in a Word document, reading text, opening settings and explicitly requested reversible display, sound and accessibility adjustments are routine. Opening a public site or product detail page, typing a public search query and pressing Enter to search are routine. Sending a message, submitting private data, publishing, modifying a cart, buying, deleting, installing or granting access is consequential. Unknown effects are uncertain.",
}
_SENSITIVE = re.compile(
	r"\b(send|submit|publish|post|delete|remove|erase|discard|overwrite|pay|purchase|buy|checkout|add to cart|place order|sepete ekle|ödeme yap|sipariş ver|"
	r"transfer|share|install|uninstall|allow|authorize|password|sign in|save changes|"
	r"gönder|yayımla|yayınla|paylaş|sil|kaldır|kaydetme|üzerine yaz|öde|satın al|para gönder|"
	r"kur|izin ver|onayla|parola|şifre|oturum aç)\b"
)
_RISKY_APP = re.compile(r"\b(cmd|powershell|pwsh|terminal|komut istemi|regedit|registry editor|kayıt defteri düzenleyicisi|run|çalıştır)\b")


_BROWSERS = {"chrome", "msedge", "firefox", "brave", "opera", "vivaldi"}
_SEARCH = re.compile(
	r"\b(search|find|ara|arama|arayın|arayınız|arıyorsunuz|arıyorsun|aramıştınız|"
	r"aradığınız|aradığın|bul|adres çubuğu|address bar|url)\b"
)
_PRODUCT_FIELD = re.compile(r"\b(ürün|marka|kategori)\b.*\b(ürün|marka|kategori)\b")
_SITE_QUERY = re.compile(r"site:(?:[a-z0-9-]+\.)+[a-z]{2,63}\s+\S", re.I)


def _words(text):
	return unicodedata.normalize("NFC", text.casefold().replace("i\u0307", "i"))


def browser(app):
	return app.casefold() in _BROWSERS


def searchField(label, app):
	words = _words(label)
	if app.casefold() == "systemsettings" and re.search(r"\b(bir ayar bulun|ayarları ara|find a setting|search settings)\b", words):
		return True
	if browser(app):
		if re.search(r"\b(teslimat|fatura|ödeme|e-posta|billing|shipping|delivery|email|checkout)\b", words):
			return False
		return bool(_SEARCH.search(words) or _PRODUCT_FIELD.search(words) or words.strip() in ("adres", "address"))
	return bool(re.search(r"\b(search|find|ara|arama|bul)\b", words))


def validInput(value, search):
	text = value.strip()
	if text.startswith(("\\", "//")):
		return False
	if search and _SITE_QUERY.match(text):
		return True
	if re.match(r"(?i)^https?://", text):
		host = re.split(r"[/#?]", text.split("://", 1)[1])[0]
		if re.search(r"(?i)[?&#](token|access_token|api_key|password|authorization)=", text):
			return False
		return bool(host and "@" not in host and "\\" not in host and not re.search(r"\s", host))
	return not re.match(r"(?i)^[a-z][a-z0-9.+-]*:", text)


def linkLabel(label):
	# Some stores append marketing copy after a descriptive result title.
	words = _words(label.strip())
	title = re.sub(r"\s+[-–—|]\s+(satın al|buy)\s*$", "", words)
	if title != words and re.search(r"\b(fiyatları|fiyatı|yorumları|reviews|prices)\b", title):
		return title
	return words


def needsReview(name, args, label, review):
	if name == "nvda_read":
		return False
	if review or args.get("effect") != "routine":
		return True
	# Cross-check the model's assessment against the local label and the actual NVDA hit.
	words = _words(label)
	if name == "desktop_launch":
		return bool(_RISKY_APP.search(words))
	if name == "desktop_key" and args["key"] not in ("Enter", "Space"):
		return False
	return bool(_SENSITIVE.search(words) or _RISKY_APP.search(words))


def _tool(name, description, **properties):
	return {
		"type": "function", "name": name, "description": description,
		"inputSchema": {"type": "object", "properties": properties,
			"additionalProperties": False, "required": list(properties)},
	}


MANAGEMENT = {"desktop_apps", "desktop_launch", "desktop_windows", "desktop_switch", "desktop_close"}
TOOLS = [
	_tool("desktop_apps", "Find installed applications by name. Use * for all. Returns launch IDs.",
		query={"type":"string"}),
	_tool("desktop_launch", "Open a user-requested app by its ID from desktop_apps. Check desktop_windows afterwards.",
		id={"type":"string"}, effect=EFFECT),
	_tool("desktop_windows", "List current open application windows and IDs, including minimized windows."),
	_tool("desktop_switch", "Bring a listed window to the foreground and inspect it.", id={"type":"string"}),
	_tool("desktop_close", "Request normal close of the current app window. Never discard unsaved work.", effect=EFFECT),
	_tool("desktop_observe", "See the shared view (all monitors in live mode, otherwise the target window) and NVDA focus. For desktop tasks you can also list or launch apps first."),
	_tool("desktop_key", "Press a listed Windows, NVDA, Word or navigation shortcut. Win+I opens Settings, Win+U accessibility, NVDA+Ctrl+V speech. Verify the new state.",
		key={"type": "string", "enum": list(KEYS) + list(NVDA_KEYS)}, effect=EFFECT),
	_tool("desktop_click", "Left click in the latest screenshot, pixel origin top left. Use exact visible targets.",
		x={"type": "integer"}, y={"type": "integer"}, target={"type": "string"}, effect=EFFECT),
	_tool("desktop_type", "Write plain text in the focused editor. In Word document bodies use newlines for paragraphs, up to 4000 characters per call. Else one line only. Never enter secrets or commands.",
		text={"type": "string"}, effect=EFFECT),
	_tool("nvda_read", "Have NVDA speak a report to the user.",
		report={"type": "string", "enum": list(READ)}),
]


def dimensions(png):
	return struct.unpack(">II", png[16:24])


def validate(name, args, png):
	"""Reject unexpected fields, control characters and out-of-frame coordinates."""
	spec = next((t for t in TOOLS if t["name"] == name), None)
	if not spec or not isinstance(args, dict) or set(args) != set(spec["inputSchema"]["properties"]):
		raise ValueError
	if name == "desktop_observe":
		return
	if name == "desktop_click" and not png:
		raise ValueError
	for key, value in args.items():
		if name == "desktop_type" and key == "text":
			if (not isinstance(value, str) or not value.strip() or len(value) > 4000
				or any(not c.isprintable() and c not in "\r\n\u00a0\u202f" for c in value)):
				raise ValueError
			continue
		if key == "effect" and value not in EFFECT["enum"]:
			raise ValueError
		if key in ("x", "y"):
			if type(value) is not int or not 0 <= value < dimensions(png)[key == "y"]:
				raise ValueError
		elif not isinstance(value, str) or not value.strip() or not value.isprintable() or len(value) > 500:
			raise ValueError
		elif key == "key" and value not in KEYS and value not in NVDA_KEYS or key == "report" and value not in READ:
			raise ValueError


def clickPoint(png, crop, args):
	w, h = dimensions(png)
	left, top, right, bottom = crop
	return (left + int((args["x"] + 0.5) * (right - left) / w),
		top + int((args["y"] + 0.5) * (bottom - top) / h))


def unchanged(before, after, args):
	"""Ignore a blinking caret elsewhere but never click a changed target."""
	if dimensions(before) != dimensions(after):
		return False
	x, y = args["x"], args["y"]
	box = (x - 28, y - 16, x + 29, y + 17)
	with Image.open(io.BytesIO(before)) as a, Image.open(io.BytesIO(after)) as b:
		return ImageChops.difference(a.crop(box), b.crop(box)).getbbox() is None


class _Keyboard(ctypes.Structure):
	_fields_ = (("vk", wintypes.WORD), ("scan", wintypes.WORD), ("flags", wintypes.DWORD),
		("time", wintypes.DWORD), ("extra", ctypes.c_size_t))


class _Mouse(ctypes.Structure):
	_fields_ = (("x", wintypes.LONG), ("y", wintypes.LONG), ("data", wintypes.DWORD),
		("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ctypes.c_size_t))


class _Payload(ctypes.Union):
	_fields_ = (("key", _Keyboard), ("mouse", _Mouse))


class _Input(ctypes.Structure):
	_fields_ = (("kind", wintypes.DWORD), ("payload", _Payload))


def typeText(text):
	# Unicode SendInput avoids clipboard exposure and keyboard layout assumptions.
	units = text.encode("utf-16-le")
	events = (_Input * len(units))()
	for i, (code,) in enumerate(struct.iter_unpack("<H", units)):
		for up in range(2):
			event = events[2 * i + up]
			event.kind = 1
			event.payload.key = _Keyboard(0, code, 4 | (2 * up), 0, 0)
	send = ctypes.WinDLL("user32").SendInput
	send.argtypes = (wintypes.UINT, ctypes.POINTER(_Input), ctypes.c_int)
	send.restype = wintypes.UINT
	if send(len(events), events, ctypes.sizeof(_Input)) != len(events):
		raise OSError("Incomplete keyboard input")
