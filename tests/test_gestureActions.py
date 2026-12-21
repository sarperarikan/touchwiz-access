"""Check NVDA action search and assignment without a running screen reader."""

import importlib.util
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

path = Path(__file__).resolve().parents[1] / "globalPlugins/touchwizAccess/shortcutChoices.py"
spec = importlib.util.spec_from_file_location("shortcutChoices", path)
choices = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {
	"wx": SimpleNamespace(Dialog=object, ID_OK=1), "ui": Mock(),
	"gui.guiHelper": Mock(), "keyboardHandler": Mock(),
}):
	spec.loader.exec_module(choices)


class GestureActionTests(unittest.TestCase):
	def setUp(self):
		dialog = choices.NvdaActionDialog.__new__(choices.NvdaActionDialog)
		self.dialog = dialog
		dialog.category = Mock()
		dialog.search = Mock()
		dialog.actions = Mock()
		dialog.ok = Mock()
		dialog.EndModal = Mock()
		dialog.value = None
		dialog._keys = []
		dialog._empty = "No matching actions"
		dialog._categories = [None, "İmleç", "Eklenti"]
		dialog._entries = [
			(key, group, label, choices._searchText(label))
			for key, group, label in [
				("a:A:read", "İmleç", "İmleç — Tümünü oku"),
				("b:B:read", "Eklenti", "Eklenti — Tümünü oku"),
			]
		]

	def search(self, category, query):
		self.dialog.category.GetSelection.return_value = category
		self.dialog.search.GetValue.return_value = query
		self.dialog._refresh(Mock())

	def testSearchMatchesCategoryAndWords(self):
		self.search(0, "  OKU imleç  ")
		self.assertEqual(self.dialog._keys, ["a:A:read"])

	def testNoMatchCannotSaveAndClearingRestoresCorrectId(self):
		self.search(0, "oku")
		self.assertEqual(len(self.dialog._keys), 2)
		self.search(2, "imleç")
		self.dialog.ok.Enable.assert_called_with(False)
		self.dialog.actions.GetSelection.return_value = 0
		self.dialog._save(None)
		self.dialog.EndModal.assert_not_called()
		self.search(2, "")
		self.dialog.ok.Enable.assert_called_with(True)
		self.dialog._save(None)
		self.assertEqual(self.dialog.value, "b:B:read")
