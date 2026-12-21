"""Exercise saved AI preferences and locale resolution without NVDA or a network."""
import importlib
import struct
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

root = Path(__file__).resolve().parents[1]
package = ModuleType("localeTest")
package.__path__ = [str(root / "globalPlugins/touchwizAccess")]
with patch.dict(sys.modules, {"localeTest": package, "languageHandler": SimpleNamespace(getLanguage=lambda: "pt-BR")}):
	loc = importlib.import_module("localeTest.localization")
	prefs = importlib.import_module("localeTest.preferences")


with patch.dict(sys.modules, {
	"localeTest": package, "localeTest.localization": loc, "localeTest.preferences": prefs,
	"localeTest.actions": Mock(), "localeTest.gestureWizard": Mock(), "localeTest.shortcutChoices": Mock(),
	"wx": SimpleNamespace(Dialog=object, adv=Mock(), ID_OK=1), "wx.adv": Mock(), "ui": Mock(),
	"gui.guiHelper": Mock(), "keyboardHandler": Mock(), "localeTest.apiKeyStore": Mock(),
}):
	dialog = importlib.import_module("localeTest.settingsDialog").TouchWizSettingsDialog
	package.apiKeyStore = Mock()


class LanguageTests(unittest.TestCase):
	def testLayoutCannotExportOrReplaceInstructions(self):
		with TemporaryDirectory() as tmp:
			path = Path(tmp) / "layout.json"
			obj = dialog.__new__(dialog)
			obj.data = dict(prefs.defaultSettings(), aiInstructions="private")
			obj._layoutPath = Mock(return_value=path)
			obj._notice = obj._refreshProfiles = Mock()
			obj.language = Mock()
			obj.language.GetSelection.return_value = 1
			obj.startEnabled = Mock()
			obj.startEnabled.IsChecked.return_value = True
			obj.shortcut = Mock()
			obj.shortcut.GetValue.return_value = prefs.DEFAULT_KEY
			obj.instructions = Mock()
			obj.instructions.GetValue.return_value = "local"
			obj._export(None)
			self.assertNotIn("aiInstructions", prefs.readSettings(path))
			self.assertNotIn("startEnabled", prefs.readSettings(path))
			prefs.writeSettings(path, dict(obj.data, aiInstructions="external", startEnabled=False))
			obj._import(None)
			obj.instructions.ChangeValue.assert_called_once_with("local")
			self.assertEqual(obj.data["aiInstructions"], "local")
			self.assertTrue(obj.data["startEnabled"])

	def testStartupPreference(self):
		with TemporaryDirectory() as tmp:
			path = Path(tmp) / "settings.json"
			settings = prefs.Settings(path)
			self.assertFalse(settings.data["startEnabled"])
			del settings.data["startEnabled"]
			settings.save(settings.data)
			self.assertFalse(prefs.Settings(path).data.get("startEnabled", False))
			settings.save(dict(settings.data, startEnabled=True))
			self.assertTrue(prefs.Settings(path).data["startEnabled"])
			with self.assertRaises(ValueError):
				settings.save(dict(settings.data, startEnabled="false"))

	def testReservedKeys(self):
		with TemporaryDirectory() as tmp:
			path = Path(tmp) / "layout.json"
			for key in ("shift+NVDA+Alt+x", "nvda+alt+shift+c", "NVDA+Shift+ALT+T"):
				prefs.writeSettings(path, dict(prefs.defaultSettings(), toggleKey=key))
				expected = key if key.endswith("T") else prefs.DEFAULT_KEY
				self.assertEqual(prefs.readSettings(path)["toggleKey"], expected)

	def testEveryGuideAndSetting(self):
		self.assertEqual(len(loc.LANGUAGES), 13)
		for code in loc.LANGUAGE_NAMES:
			prefs.validateSettings(dict(prefs.defaultSettings(), language=code))
			self.assertEqual(loc.guidePath(code), root / "doc" / code / "readme.html")

	def testDescriptionFollowsInterface(self):
		self.assertEqual(loc.interfaceLanguage("auto"), "pt")
		for language in loc.LANGUAGE_NAMES:
			self.assertEqual(loc.interfaceLanguage(language), language)
		for nvda, expected in (("tr_TR", "tr"), ("zh-Hans-CN", "zh_CN"), ("ja", "en")):
			with patch.object(loc.languageHandler, "getLanguage", return_value=nvda):
				self.assertEqual(loc.interfaceLanguage("auto"), expected)
				self.assertEqual(loc.interfaceLanguage("de"), "de")

	def testReloadReadsUpdatedCatalogAtSamePath(self):
		def catalog(key, value):
			# Minimal GNU MO with a single ASCII message and no external build dependency.
			key, value = key.encode(), value.encode()
			header = struct.pack("<11I", 0x950412DE, 0, 1, 28, 36, 0, 0,
				len(key), 44, len(value), 45 + len(key))
			return header + key + b"\0" + value + b"\0"

		with TemporaryDirectory() as tmp, patch.object(loc, "ADDON_ROOT", Path(tmp)), patch.object(
			loc.languageHandler, "getLanguage", return_value="tr_TR"
		):
			path = Path(tmp) / "locale/tr/LC_MESSAGES/nvda.mo"
			path.parent.mkdir(parents=True)
			message = "Estimated description progress: {percent}%"
			path.write_bytes(catalog("Ready", "Hazir"))
			self.assertEqual(loc.interfaceTranslator("auto")(message), message)
			path.write_bytes(catalog(message, "Tahmini ilerleme: {percent}%"))
			for language in ("tr", "auto"):
				self.assertEqual(loc.interfaceTranslator(language)(message).format(percent=60), "Tahmini ilerleme: 60%")
			self.assertEqual(loc.interfaceTranslator("en")(message), message)

	def testRegions(self):
		for code, expected in (("auto", "pt"), ("zh-Hans-CN", "zh_CN"), ("zh-SG", "zh_CN"),
				("de-AT", "de"), ("es_MX", "es"), ("ja", "en")):
			self.assertEqual(loc.guidePath(code).parent.name, expected)

	def testPersistentInstructions(self):
		with TemporaryDirectory() as tmp:
			path = Path(tmp) / "settings.json"
			settings = prefs.Settings(path)
			settings.save(dict(settings.data, language="tr", aiInstructions="Özetle.\n简体中文"))
			saved = prefs.Settings(path).data
			for task in ("Word", "Chrome"):
				message = loc.taskPrompt(task, saved)
				self.assertEqual(message.count("Özetle.\n简体中文"), 1)
				self.assertTrue(message.endswith(task))
				self.assertIn("tr", message)
			settings.save(dict(saved, aiInstructions=""))
			self.assertNotIn("Özetle", loc.taskPrompt("Word", prefs.Settings(path).data))

	def testLegacyAndInvalid(self):
		self.assertNotIn("Standing", loc.taskPrompt("Word", prefs.defaultSettings()))
		for invalid in (True, {}, "x"*2001, "\x00"):
			with self.assertRaises(ValueError):
				prefs.validateSettings(dict(prefs.defaultSettings(), aiInstructions=invalid))
