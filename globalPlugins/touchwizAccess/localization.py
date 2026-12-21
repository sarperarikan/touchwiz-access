# Copyright (C) 2026 AccessiMind Contributors
# This file is covered by the GNU General Public License version 2 or later.

"""Shared locale choices for TouchWiz Access and its offline guide."""

import builtins
from gettext import GNUTranslations, NullTranslations
from pathlib import Path

import languageHandler

ADDON_ROOT = Path(__file__).resolve().parents[2]
LANGUAGE_NAMES = {
	"tr": "Türkçe", "en": "English", "de": "Deutsch", "fr": "Français",
	"es": "Español", "it": "Italiano", "pt": "Português", "ar": "العربية",
	"ru": "Русский", "uk": "Українська", "pl": "Polski", "zh_CN": "简体中文",
}
LANGUAGES = ("auto", *LANGUAGE_NAMES)

# A few NVDA catalogs omit the standard spoken Top or Bottom message.
_DOCUMENT_EDGE_FALLBACKS = {
	"af": ("Begin", "Einde"),
	"am": ("መጀመሪያ", "መጨረሻ"),
	"da": ("Øverst", "Nederst"),
	"id": ("Awal", "Akhir"),
	"is": ("Upphaf", "Endir"),
	"kn": ("ಆರಂಭ", "ಅಂತ್ಯ"),
	"ne": ("सुरु", "अन्त्य"),
	"pa": ("ਸ਼ੁਰੂ", "ਅੰਤ"),
	"sq": ("Fillimi", "Fundi"),
	"th": ("จุดเริ่มต้น", "จุดสิ้นสุด"),
	"ur": ("آغاز", "اختتام"),
}


def localeCodes(language):
	"""Return exact and base locale codes for gettext and guide lookup."""
	if language == "auto":
		language = languageHandler.getLanguage()
	language = language.replace("-", "_")
	base = language.split("_", 1)[0]
	if language.lower() in ("zh", "zh_sg", "zh_cn") or language.lower().startswith("zh_hans"):
		return ("zh_CN", "zh")
	return tuple(dict.fromkeys((language, base)))


def interfaceLanguage(language):
	return next((code for code in localeCodes(language) if code in LANGUAGE_NAMES), "en")


def interfaceTranslator(language):
	"""Read the current catalog on load, even when NVDA reloads an updated add-on."""
	# gettext.translation caches by filename for the lifetime of the NVDA process.
	# Loading our own MO avoids stale strings without changing other add-ons' caches.
	code = interfaceLanguage(language)
	path = ADDON_ROOT / "locale" / code / "LC_MESSAGES" / "nvda.mo"
	try:
		with path.open("rb") as source:
			return GNUTranslations(source).gettext
	except (OSError, EOFError, ValueError):
		return NullTranslations().gettext


def taskPrompt(request, settings):
	"""Keep preferences and the current request together at user priority."""
	instructions = settings.get("aiInstructions", "").strip()
	code = localeCodes(settings["language"])[0]
	parts = []
	if code in LANGUAGE_NAMES or code.split("_")[0] in LANGUAGE_NAMES:
		parts.append(f"Use {code} for progress and results unless the user specifies otherwise.")
	if instructions:
		parts.append(f"Standing user preferences (apply only within this task):\n{instructions}")
	if not parts:
		return request
	parts.append(f"Current user request (takes precedence):\n{request}")
	return "\n\n".join(parts)


def documentEdgeAnnouncement(language, atEnd, translate):
	"""Return the announcement and the language to pass to the synthesizer."""
	codes = localeCodes(language)
	base = codes[-1]
	if codes[0] in LANGUAGE_NAMES or base in LANGUAGE_NAMES:
		message = "Focused at the end" if atEnd else "Focused at the beginning"
		return translate(message), codes[0]
	message = "Bottom" if atEnd else "Top"
	localized = builtins._(message)
	if localized == message and base in _DOCUMENT_EDGE_FALLBACKS:
		localized = _DOCUMENT_EDGE_FALLBACKS[base][atEnd]
	return localized, codes[0]


def guidePath(language):
	"""Use NVDA's exact-locale, base-language and English fallback order."""
	for candidate in dict.fromkeys((*localeCodes(language), "en")):
		path = ADDON_ROOT / "doc" / candidate / "readme.html"
		if path.is_file():
			return path
	return None
