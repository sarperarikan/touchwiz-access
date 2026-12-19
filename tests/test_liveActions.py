"""Scripted desktop events. Never sends keys or captures a real window."""

import importlib
import io
import threading
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

package = ModuleType("twLiveActions")
package.__path__ = [str(Path(__file__).resolve().parents[1] / "globalPlugins" / "touchwizAccess")]
with patch.dict(sys.modules, {
	"twLiveActions": package, "wx": Mock(Dialog=object), "wx.adv": Mock(), "gui": Mock(),
	"gui.guiHelper": Mock(), "api": Mock(), "eventHandler": Mock(), "winUser": Mock(),
	"utils.security": Mock(), "twLiveActions.actions": Mock(), "twLiveActions.analysisImage": Mock(),
}):
	ui = importlib.import_module("twLiveActions.liveActions")


def image(color):
	data = io.BytesIO()
	Image.new("RGB", (200, 100), color).save(data, format="PNG")
	return data.getvalue()


class TaskTests(unittest.TestCase):
	def setUp(self):
		self.focus = SimpleNamespace(name="Find", role="edit", windowHandle=15, states=set())
		self.host = SimpleNamespace(cancel=threading.Event(), active=lambda: True, t=lambda value: value,
			tell=Mock(), stream=Mock(), stop=Mock(), hwnd=15)
		self.task = ui.Actions(self.host)
		maximize = patch.object(ui.windowManager, "maximize", return_value=False)
		self.maximize = maximize.start()
		self.addCleanup(maximize.stop)
		self.keyboard = Mock()
		modules = patch.dict(sys.modules, {
			"keyboardHandler": self.keyboard,
			"controlTypes": SimpleNamespace(State=SimpleNamespace(EDITABLE=1, READONLY=2),
				Role=SimpleNamespace(EDITABLETEXT="edit")),
		})
		modules.start()
		self.addCleanup(modules.stop)
		ui.api.getFocusObject.return_value = self.focus
		ui.api.getDesktopObject.return_value.objectFromPoint.return_value = self.focus
		ui.winUser.getForegroundWindow.return_value = 15
		ui.winUser.getAsyncKeyState.return_value = 0
		ui.winUser.isDescendantWindow.return_value = True
		ui.wx.CallAfter.side_effect = lambda callback, *args: callback(*args)
		ui.wx.CallLater.side_effect = lambda delay, callback: callback()
		for method in (ui.eventHandler.isPendingEvents, ui._protectedBranch, ui._captureBlocked):
			method.side_effect = None
			method.return_value = False
		ui.capture.desktopPointOwner.return_value = 15
		ui.capture.clickDesktopPoint.reset_mock()
		ui.capture.clickDesktopPoint.return_value = True
		self.png = image("green")
		self.crop = (-400, 0, 0, 200)

		self.host.stream.observation.return_value = self.png, self.crop, None
		ui.capture.getDesktopObservation.return_value = self.png, self.crop, None
		self.click = {"effect": "routine", "x": 25, "y": 10, "target": "Find"}
		self.task.invoke("desktop_observe", {})

	def testObserveActObserve(self):
		self.host.stream.observation.return_value = image("red"), self.crop, None
		text, png = self.task.invoke("desktop_key", {"effect": "routine", "key": "Tab"})
		self.assertIn("Find", text)
		self.assertNotEqual(self.png, png)
		self.keyboard.KeyboardInputGesture.fromName.assert_called_once_with("tab")
		self.keyboard.KeyboardInputGesture.fromName.return_value.send.assert_called_once()

	def testGuardedMouse(self):
		self.task.invoke("desktop_click", self.click)
		ui.capture.clickDesktopPoint.assert_called_once_with(15, self.crop, -349, 21)

	def testChangedPixels(self):
		ui.capture.getDesktopObservation.return_value = image("blue"), self.crop, None
		with self.assertRaises(RuntimeError):
			self.task.invoke("desktop_click", self.click)
		ui.capture.clickDesktopPoint.assert_not_called()

	def testRejectInput(self):
		for key in ("alt+F4", "control+v", "windows+r"):
			with self.assertRaises(ValueError):
				ui.tools.validate("desktop_key", {"effect": "routine", "key": key}, self.png)
		for invalid in (True, 1.2, -1, 200):
			with self.assertRaises(ValueError):
				ui.tools.validate("desktop_click", dict(self.click, x=invalid), self.png)
		with self.assertRaises(ValueError):
			ui.tools.validate("desktop_type", {"effect": "routine", "text": "abc\x00"}, self.png)
		with self.assertRaises(ValueError):
			ui.tools.validate("desktop_click", self.click, None)

	def testTypeApproved(self):
		with patch.object(ui.tools, "typeText") as send:
			self.task.invoke("desktop_type", {"effect": "routine", "text": "İstanbul"})
			self.assertEqual("".join(c.args[0] for c in send.call_args_list), "İstanbul")
			self.assertEqual(send.call_count, 8)

	def testSearchAndSensitiveEnter(self):
		for name in ("Send", "Gönder", "Message", ""):
			self.focus.name = name
			self.task.invoke("desktop_observe", {})
			text, _ = self.task.invoke("desktop_key", {"effect": "routine", "key": "Enter"})
			self.assertIn("skipped", text)
		self.keyboard.KeyboardInputGesture.fromName.assert_not_called()
		self.focus.name = "Ara"
		self.task.invoke("desktop_observe", {})
		self.task.invoke("desktop_key", {"effect": "routine", "key": "Enter"})
		self.keyboard.KeyboardInputGesture.fromName.assert_called_once_with("enter")

	def testNoLateAction(self):
		self.task.cancel.set()
		with self.assertRaises(RuntimeError):
			self.task.invoke("desktop_click", self.click)
		ui.capture.clickDesktopPoint.assert_not_called()

	def testChangedWindow(self):
		ui.winUser.getForegroundWindow.return_value = 16
		text, png = self.task.invoke("desktop_key", {"effect": "routine", "key": "Tab"})
		self.assertIn("desktop_switch", text)
		self.assertIsNone(png)
		self.assertIsNone(self.task.target)
		self.assertFalse(self.task.cancel.is_set())
		self.keyboard.KeyboardInputGesture.fromName.assert_not_called()

	def testTargetRenamed(self):
		self.focus.name = "Delete"
		text, png = self.task.invoke("desktop_click", self.click)
		self.assertIn("Delete", text)
		self.assertIn("No input sent", text)
		self.assertEqual(png, self.png)
		ui.capture.clickDesktopPoint.assert_not_called()

	def testPendingFocusSettles(self):
		with patch.object(ui.eventHandler, "isPendingEvents", side_effect=iter([True, True] + [False]*30)):
			self.task.invoke("desktop_key", {"effect": "routine", "key": "Tab"})
		self.keyboard.KeyboardInputGesture.fromName.return_value.send.assert_called_once()

	def testPendingFocusTimeout(self):
		ui.eventHandler.isPendingEvents.return_value = True
		text, _ = self.task.invoke("desktop_key", {"effect": "routine", "key": "Tab"})
		self.assertIn("No input sent", text)
		self.keyboard.KeyboardInputGesture.fromName.assert_not_called()
		self.assertFalse(self.task.cancel.is_set())

	def testDelayedFocusChange(self):
		def delayed(delay, callback):
			if delay == 1050:
				self.focus.name = "Submit"
			callback()
		ui.wx.CallLater.side_effect = delayed
		text, _ = self.task.invoke("desktop_key", {"effect": "routine", "key": "Enter"})
		self.assertIn("Submit", text)
		self.keyboard.KeyboardInputGesture.fromName.assert_not_called()

	def testInterruptedTyping(self):
		with patch.object(ui.tools, "typeText", side_effect=lambda char: setattr(self.focus, "name", "New")) as send:
			text, _ = self.task.invoke("desktop_type", {"effect": "routine", "text": "abc"})
		send.assert_called_once_with("a")
		self.assertIn("1 character", text)
		self.assertFalse(self.task.cancel.is_set())

	def testProtectedTargetStillStops(self):
		ui._protectedBranch.return_value = True
		with self.assertRaises(RuntimeError):
			self.task.invoke("desktop_key", {"effect": "routine", "key": "Tab"})
		self.keyboard.KeyboardInputGesture.fromName.assert_not_called()

	def testLocked(self):
		ui._captureBlocked.return_value = True
		with self.assertRaises(RuntimeError):
			self.task.invoke("desktop_observe", {})
		self.assertEqual(self.host.stream.observation.call_count, 1)


	def testUnavailableWindowKeepsAppToolsUsable(self):
		self.host.stream.observation.return_value = None, None, "imageUnavailable"
		text, png = self.task.invoke("desktop_observe", {})
		self.assertIsNone(png)
		self.assertIn("desktop_apps", text)
		self.assertFalse(self.task.cancel.is_set())

	def testLaunchFromDesktop(self):
		with patch.object(ui.windowManager, "windows", return_value=[]), patch.object(ui.installedApps, "apps", return_value=[("Not Defteri", "token")]), patch.object(
			ui.installedApps, "launch", return_value=True
		) as launch:
			listing, _ = self.task.invoke("desktop_apps", {"query": "Not Defteri"})
			self.assertIn("token", listing)
			self.task.invoke("desktop_launch", {"id": "token", "effect": "routine"})
			launch.assert_called_once_with("token")

	def testSwitchAndClose(self):
		rows = [(15, 111, "A.exe", "One"), (16, 222, "B.exe", "Two")]
		def switch(hwnd, pid):
			ui.winUser.getForegroundWindow.return_value = hwnd
			self.focus.windowHandle = hwnd
			return True
		with patch.object(ui.windowManager, "windows", return_value=rows), patch.object(
			ui.windowManager, "activate", side_effect=switch
		), patch.object(ui.windowManager, "close", side_effect=lambda *a: bool(rows.pop())) as close:
			listing, _ = self.task.invoke("desktop_windows", {})
			self.assertIn("Two", listing)
			self.task.invoke("desktop_switch", {"id": "w2"})
			self.assertEqual(self.task.hwnd, 16)
			self.task.invoke("desktop_close", {"effect": "routine"})
			close.assert_called_once_with(16, 222)

	def testConsequentialActionsAndMisclassifiedSend(self):
		for arg in ({"effect": "consequential"}, {"effect": "uncertain"}, {"target": "Gönder"}):
			text, _ = self.task.invoke("desktop_click", dict(self.click, **arg))
			self.assertIn("skipped", text)
		ui.capture.clickDesktopPoint.assert_not_called()

	def testInterruptWhileTyping(self):
		with patch.object(ui.tools, "typeText", side_effect=lambda char: self.task.cancel.set()) as send:
			with self.assertRaises(RuntimeError):
				self.task.invoke("desktop_type", {"effect": "routine", "text": "abc"})
			send.assert_called_once_with("a")

	def testSizeBeforeImageAndPace(self):
		self.task.sized.clear()
		self.maximize.return_value = True
		delays = []
		ui.wx.CallLater.side_effect = lambda ms, callback: (delays.append(ms), callback())
		self.task.invoke("desktop_observe", {})
		self.task.invoke("desktop_key", {"effect": "routine", "key": "Tab"})
		self.assertEqual(delays, [900, 1050, 700])
		self.assertEqual(self.maximize.call_count, 2)

	def testTypeDelays(self):
		delays = []
		ui.wx.CallLater.side_effect = lambda ms, callback: (delays.append(ms), callback())
		with patch.object(ui.tools, "typeText"):
			self.task.invoke("desktop_type", {"effect": "routine", "text": "a b"})
		self.assertEqual(delays, [1050, 120, 220, 750])

	def testLiveBackground(self):
		ui.capture.desktopPointOwner.return_value = 20
		text, png = self.task.invoke("desktop_click", self.click)
		self.assertIn("desktop_switch", text)
		ui.capture.clickDesktopPoint.assert_not_called()

	def testLiveDistinctControlSameLabel(self):
		self.host.stream.observation.reset_mock()
		class Control:
			states = set()
			name = "Find"
			role = "edit"
			windowHandle = 15
		ui.api.getFocusObject.return_value = Control()
		text, _ = self.task.invoke("desktop_key", {"effect": "routine", "key": "Enter"})
		self.assertIn("No input sent", text)
		self.host.stream.observation.assert_called_once()
		self.keyboard.KeyboardInputGesture.fromName.assert_not_called()

	def testCancelDuringFocusWait(self):
		def cancel(delay, callback):
			self.task.cancel.set()
			callback()
		ui.wx.CallLater.side_effect = cancel
		ui.eventHandler.isPendingEvents.return_value = True
		with self.assertRaises(RuntimeError):
			self.task.invoke("desktop_key", {"effect": "routine", "key": "Tab"})
		self.keyboard.KeyboardInputGesture.fromName.assert_not_called()

	def testTypingWaitsWithoutRepeating(self):
		def pause(char):
			if char == "a":
				ui.eventHandler.isPendingEvents.return_value = True
		def delayed(delay, callback):
			if delay == 200:
				ui.eventHandler.isPendingEvents.return_value = False
			callback()
		ui.wx.CallLater.side_effect = delayed
		with patch.object(ui.tools, "typeText", side_effect=pause) as send:
			self.task.invoke("desktop_type", {"effect": "routine", "text": "abc"})
		self.assertEqual([c.args[0] for c in send.call_args_list], list("abc"))

	def testProtocolLaunchIsRefused(self):
		with patch.object(ui.tools, "typeText") as send:
			for text in ("javascript:alert(1)", "file:///example", "ms-settings:display"):
				reply, _ = self.task.invoke("desktop_type", {"effect": "routine", "text": text})
				self.assertIn("skipped", reply)
			send.assert_not_called()

	def testSensitiveHitRefusedWithoutSendingInput(self):
		ui.api.getDesktopObject.return_value.objectFromPoint.return_value = SimpleNamespace(
			name="Submit", role="button", windowHandle=15)
		reply, _ = self.task.invoke("desktop_click", self.click)
		self.assertIn("skipped", reply)
		ui.capture.clickDesktopPoint.assert_not_called()

	def testUncertainHitRefusedWithoutSendingInput(self):
		ui.api.getDesktopObject.return_value.objectFromPoint.return_value = None
		reply, _ = self.task.invoke("desktop_click", self.click)
		self.assertIn("skipped", reply)
		ui.capture.clickDesktopPoint.assert_not_called()

	def testConcurrentActionDiscarded(self):
		with self.task.busy:
			reply, _ = self.task.invoke("desktop_click", self.click)
		self.assertIn("already in progress", reply)
		ui.capture.clickDesktopPoint.assert_not_called()

	def browser(self, name):
		self.focus.appModule = SimpleNamespace(appName="chrome")
		self.focus.name = name
		self.task.invoke("desktop_observe", {})

	def testShopSearchText(self):
		self.browser("Adres ve arama çubuğu")
		for query in ("döviz kur ekranı", "https://shop.example/share/item", "site:shop.example ayakkabı", "buy wireless mouse"):
			with self.subTest(query=query), patch.object(ui.tools, "typeText") as send:
				self.task.invoke("desktop_type", {"effect":"routine","text":query})
				self.assertEqual("".join(c.args[0] for c in send.call_args_list), query)

	def testTurkishShopEnter(self):
		for field in ("Google’da arayın", "Ne aramıştınız?", "Ürün, kategori veya marka", "Ürün arayın", "Aradığınız ürünü yazın"):
			with self.subTest(field=field):
				self.browser(field)
				self.keyboard.KeyboardInputGesture.fromName.reset_mock()
				self.task.invoke("desktop_key", {"effect":"routine","key":"Enter"})
				self.keyboard.KeyboardInputGesture.fromName.assert_called_once_with("enter")

	def testShopResultLink(self):
		self.browser("Ara")
		with patch("controlTypes.Role.LINK", "link", create=True):
			ui.api.getDesktopObject.return_value.objectFromPoint.return_value = SimpleNamespace(
				name="Kablosuz kulaklık fiyatları ve yorumları - Satın Al", role="link", windowHandle=15)
			self.task.invoke("desktop_click", dict(self.click, target="Kablosuz kulaklık"))
			ui.capture.clickDesktopPoint.assert_called_once()

	def testProductLinkDescription(self):
		self.browser("Ara")
		with patch("controlTypes.Role.LINK", "link", create=True):
			ui.api.getDesktopObject.return_value.objectFromPoint.return_value = SimpleNamespace(
				name="Kablosuz kulaklık ürün detayları", role="link", windowHandle=15)
			self.task.invoke("desktop_click", dict(self.click, target="Buy wireless headphones search result"))
			ui.capture.clickDesktopPoint.assert_called_once()

	def testNoPurchase(self):
		self.browser("Ara")
		with patch("controlTypes.Role.LINK", "link", create=True):
			for role in ("link", "button"):
				for title in ("Satın Al", "Buy now", "Ödeme yap", "Sepete ekle", "Siparişi onayla"):
					ui.api.getDesktopObject.return_value.objectFromPoint.return_value = SimpleNamespace(
						name=title, role=role, windowHandle=15)
					result, _ = self.task.invoke("desktop_click", self.click)
					self.assertIn("skipped", result)
		ui.capture.clickDesktopPoint.assert_not_called()

	def testBlockedActionCanContinueSearch(self):
		self.browser("Ara")
		text, _ = self.task.invoke("desktop_click", dict(self.click,effect="consequential"))
		self.assertIn("public",text)
		self.assertFalse(self.task.cancel.is_set())
		self.task.invoke("desktop_key", {"key":"Ctrl+L","effect":"routine"})
		self.keyboard.KeyboardInputGesture.fromName.assert_called_once_with("control+l")

	def testNoUnsafeSearchInput(self):
		self.browser("Adres ve arama çubuğu")
		with patch.object(ui.tools,"typeText") as send:
			for query in ("file:///local", "javascript:alert(1)", "ms-settings:display", "site:bad", "https://user:password@example.org", "https://shop.example/?access_token=abc"):
				self.task.invoke("desktop_type", {"effect":"routine","text":query})
			send.assert_not_called()

	def testBrowserProductJourney(self):
		self.browser("Adres ve arama çubuğu")
		keys = []
		self.keyboard.KeyboardInputGesture.fromName.side_effect = lambda name: Mock(send=lambda:keys.append(name))
		typed = []
		with patch.object(ui.tools, "typeText", side_effect=typed.append):
			for field, value in (("Adres ve arama çubuğu", "https://shop.example/share"),
					("Ne aramıştınız?", "kablosuz kulaklık")):
				self.browser(field)
				self.task.invoke("desktop_type", {"effect":"routine","text":value})
				self.task.invoke("desktop_key", {"effect":"routine","key":"Enter"})
		self.assertEqual(keys, ["enter", "enter"])
		self.assertEqual("".join(typed), "https://shop.example/sharekablosuz kulaklık")
		self.focus.role = "link"
		self.focus.name = "Kablosuz kulaklık fiyatı - Satın Al"
		with patch("controlTypes.Role.LINK", "link", create=True):
			self.task.invoke("desktop_observe", {})
			self.task.invoke("desktop_key", {"effect":"routine","key":"Enter"})
		self.assertEqual(keys, ["enter"]*3)
		self.assertFalse(self.task.cancel.is_set())

	def testCheckoutFieldsAreNotSearch(self):
		for field in ("Teslimat adres bilgileri", "Ödeme adresi", "E-posta adres", "Billing address"):
			self.browser(field)
			self.task.invoke("desktop_key", {"effect":"routine","key":"Enter"})
		self.keyboard.KeyboardInputGesture.fromName.assert_not_called()

	def word(self, role="document", states=()):
		from controlTypes import Role, State
		Role.DOCUMENT = "document"
		State.MULTILINE = 3
		self.focus.appModule = SimpleNamespace(appName="winword")
		self.focus.name = ""
		self.focus.role = role
		self.focus.states = set(states)
		self.task.invoke("desktop_observe", {})

	def testWordDocument(self):
		self.word()
		with patch.object(ui.tools, "typeText") as send:
			self.task.invoke("desktop_type", {"effect":"routine","text":"Hazırladığım metin"})
			self.assertEqual("".join(c.args[0] for c in send.call_args_list),"Hazırladığım metin")

	def testWordMultiline(self):
		self.word("edit", [3])
		entered = []
		self.keyboard.KeyboardInputGesture.fromName.side_effect = lambda key: Mock(send=lambda:entered.append("\n" if key=="enter" else "?"))
		with patch.object(ui.tools, "typeText", side_effect=entered.append):
			self.task.invoke("desktop_type", {"effect":"routine","text":"Not: Bugün gönder.\r\nİkinci satır."})
		self.assertEqual("".join(entered),"Not: Bugün gönder.\nİkinci satır.")

	def testWordPlainDraft(self):
		self.word("edit", [3])
		with patch.object(ui.tools,"typeText") as send:
			self.task.invoke("desktop_type", {"effect":"routine","text":"Not: Yarın paylaş"})
			send.assert_called()

	def testWordReadOnly(self):
		self.word("document", [2])
		with patch.object(ui.tools,"typeText") as send:
			self.task.invoke("desktop_type", {"effect":"routine","text":"No"})
			send.assert_not_called()

	def testNotWordParagraph(self):
		self.browser("Ara")
		with patch.object(ui.tools,"typeText") as send:
			self.task.invoke("desktop_type", {"effect":"routine","text":"first\nsecond"})
			send.assert_not_called()
		self.keyboard.KeyboardInputGesture.fromName.assert_not_called()

	def testSettingsSearch(self):
		self.focus.appModule = SimpleNamespace(appName="systemsettings")
		self.focus.name = "Bir ayar bulun"
		self.task.invoke("desktop_observe", {})
		self.task.invoke("desktop_key", {"effect":"routine","key":"Enter"})
		self.keyboard.KeyboardInputGesture.fromName.assert_called_once_with("enter")

	def testWindowsSettings(self):
		def opened():
			ui.winUser.getForegroundWindow.return_value = self.focus.windowHandle = 19
			self.focus.appModule = SimpleNamespace(appName="systemsettings")
			self.focus.name = "Bir ayar bulun"
		self.keyboard.KeyboardInputGesture.fromName.return_value.send.side_effect = opened
		text, _ = self.task.invoke("desktop_key", {"effect":"routine","key":"Win+I"})
		self.keyboard.KeyboardInputGesture.fromName.assert_called_once_with("windows+i")
		self.assertIn("Bir ayar bulun", text)

	def testNVDASpeechDialog(self):
		with patch.object(ui,"runAction",return_value=True) as send:
			self.task.invoke("desktop_key", {"effect":"routine","key":"NVDA+Ctrl+V"})
			send.assert_called_once_with({"kind":"nvda","value":"globalCommands:GlobalCommands:activateVoiceDialog"},"TouchWiz")
		self.keyboard.KeyboardInputGesture.fromName.assert_not_called()

	def testLongWordDraft(self):
		self.word()
		# Simulate independent wx ticks without recursively nesting hundreds of mock calls.
		queue = []
		def tick(callback):
			queue.append(callback)
			while queue:
				queue.pop(0)()
		ui.wx.CallAfter.side_effect = tick
		ui.wx.CallLater.side_effect = lambda delay, callback: queue.append(callback)
		draft = "Hazırladığım örnek metni gönder. " * 100
		with patch.object(ui.tools, "typeText") as send:
			self.task.invoke("desktop_type", {"effect":"routine","text":draft})
		self.assertEqual("".join(c.args[0] for c in send.call_args_list),draft)

	def testWordInterruptedParagraph(self):
		self.word()
		with patch.object(ui.tools,"typeText",side_effect=lambda char:setattr(self.focus,"name","Other")) as send:
			text,_ = self.task.invoke("desktop_type", {"effect":"routine","text":"A\nB"})
		send.assert_called_once_with("A")
		self.keyboard.KeyboardInputGesture.fromName.assert_not_called()
		self.assertIn("interrupted", text)

	def testNoWordShortcutOutsideWord(self):
		self.task.invoke("desktop_key", {"effect":"routine","key":"Ctrl+N"})
		self.keyboard.KeyboardInputGesture.fromName.assert_not_called()

	def testSettingsToggle(self):
		from controlTypes import Role, State
		Role.CHECKBOX = "checkbox"
		State.CHECKED = 4
		self.focus.appModule = SimpleNamespace(appName="systemsettings")
		self.focus.name = "Gece ışığı"
		self.focus.role = Role.CHECKBOX
		before,_ = self.task.invoke("desktop_observe", {})
		self.keyboard.KeyboardInputGesture.fromName.return_value.send.side_effect = lambda:self.focus.states.add(4)
		after,_ = self.task.invoke("desktop_key", {"effect":"routine","key":"Space"})
		self.assertIn("checked=False",before)
		self.assertIn("checked=True",after)

	def testNVDASynthRate(self):
		with patch.object(ui,"runAction",return_value=True) as send:
			self.task.invoke("desktop_key", {"effect":"routine","key":"NVDA+Ctrl+Up"})
			send.assert_called_once_with({"kind":"nvda","value":"globalCommands:GlobalCommands:increaseSynthSetting"},"TouchWiz")
