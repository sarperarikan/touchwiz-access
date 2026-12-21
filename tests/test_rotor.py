"""Exercise browse-mode command dispatch with Turkish Q key translation."""
import importlib
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch


class Document:
	def script_nextList(self): pass
	def script_previousList(self): pass
	def script_nextListItem(self): pass
	def script_previousListItem(self): pass


class KeyboardGesture:
	def __init__(self, modifiers, vkCode, scanCode, isExtended):
		self.modifiers = set(modifiers)
		self.vkCode = vkCode

	@classmethod
	def fromName(cls, name):
		key = name[-1]
		modifiers = [(16, False)] if name.startswith("shift+") else []
		if key == "i":
			modifiers.extend([(17, False), (18, False)])
		return cls(modifiers, ord(key.upper()), 0, False)

	@property
	def script(self):
		if self.modifiers - {(16, False)}:
			return None
		direction = "previous" if self.modifiers else "next"
		mode = {73: "ListItem", 76: "List"}[self.vkCode]
		return getattr(rotor.getDocument(), f"script_{direction}{mode}")


package = ModuleType("rotorTest")
package.__path__ = [str(Path(__file__).resolve().parents[1] / "globalPlugins/touchwizAccess")]
with patch.dict(sys.modules, {
	"rotorTest": package, "rotorTest.windowFocus": Mock(), "api": Mock(), "eventHandler": Mock(),
	"inputCore": Mock(), "winUser": SimpleNamespace(VK_SHIFT=16, getForegroundWindow=lambda: 1),
	"browseMode": Mock(), "keyboardHandler": SimpleNamespace(KeyboardInputGesture=KeyboardGesture),
}):
	rotor = importlib.import_module("rotorTest.rotor")


class RotorTests(unittest.TestCase):
	def testTurkishListNavigation(self):
		doc = Document()
		r = rotor.Rotor()
		dispatched = []
		with patch.object(rotor, "getDocument", return_value=doc), patch.object(
			rotor.inputCore.manager, "executeGesture", lambda gesture: dispatched.append(gesture.script)
		):
			for mode in rotor.MODES[1:]:
				r.advance(doc, True)
				if mode in ("list", "listItem"):
					r.move(doc, True)
					r.move(doc, False)
		self.assertEqual(dispatched, [
			doc.script_nextList, doc.script_previousList, doc.script_nextListItem, doc.script_previousListItem,
		])
