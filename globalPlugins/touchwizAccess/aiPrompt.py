# This file is covered by the GNU General Public License version 2 or later.
"""Native prompt and NVDA feedback for one GPT Live session."""
import threading

import api
import gui
import winUser
import wx
from gui.guiHelper import BoxSizerHelper
from utils.security import isLockScreenModeActive, isRunningOnSecureDesktop

from . import apiKeyStore, liveSession
from .desktopStream import DesktopStream
from .localization import localeCodes, taskPrompt
from .liveActions import Actions
from .analysisImage import _captureBlocked, _protectedBranch


def blocked():
	return isRunningOnSecureDesktop() or isLockScreenModeActive()


class Prompt(wx.Dialog):
	def __init__(self, plugin, application):
		t = plugin.translator()
		super().__init__(gui.mainFrame, title="TouchWiz · GPT Live 1.2",
			style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
		self.plugin = plugin
		if localeCodes(plugin.settings.data["language"])[-1] == "ar":
			self.SetLayoutDirection(wx.Layout_RightToLeft)
		form = BoxSizerHelper(self, orientation=wx.VERTICAL)
		self.prompt = form.addLabeledControl(t("What would you like to do?"), wx.TextCtrl, size=(500, -1))
		self.prompt.SetMaxLength(3000)
		note = wx.StaticText(self, label=application + "\n" + t("All monitors will be shared live with OpenAI. Hide private information. GPT Live and GPT-6.3 Astra can operate your computer. No audio is captured. API charges apply. Tap again with four fingers to stop."))
		note.Wrap(490)
		form.addItem(note)
		start = wx.Button(self, id=wx.ID_OK, label=t("Share screen and send command"))
		start.SetDefault()
		form.addItem(start)
		form.addItem(wx.Button(self, id=wx.ID_CANCEL, label=t("Cancel")))
		self.SetSizerAndFit(form.sizer)
		self.prompt.SetFocus()

	def Validate(self):
		if self.prompt.GetValue().strip():
			return True
		self.prompt.SetFocus()
		self.plugin._speakRotorMessage(self.plugin.translator()("Enter a request."))
		return False


class Task:
	def __init__(self, plugin, hwnd, prompt):
		self.plugin = plugin
		self.t = plugin.translator()
		self.prompt = taskPrompt(prompt, plugin.settings.data)
		self.cancel = threading.Event()
		self.lines = []
		self.hwnd = hwnd
		self.stream = DesktopStream(self)
		self.session = None

	def active(self):
		return self.plugin._aiTask is self and not self.cancel.is_set()

	def start(self):
		if self.active() and self.guard():
			if self.plugin._menuItem:
				self.plugin._menuItem.SetItemLabel("TouchWiz Access — " + self.t("Stop screen sharing"))
			self.tell(self.t("Connecting to GPT Live…"))
			threading.Thread(target=self.worker, daemon=True).start()

	def guard(self):
		if not self.active():
			return False
		try:
			focus = api.getFocusObject()
			unsafe = blocked() or _captureBlocked() or (focus and _protectedBranch(focus, winUser.getForegroundWindow()))
		except Exception:
			unsafe = True
		if unsafe:
			self.plugin._cancelAI()
			if not blocked():
				self.plugin._speakRotorMessage(self.t("Sharing stopped on a protected screen."))
			return False
		wx.CallLater(250, self.guard)
		return True

	def stop(self, message=None):
		self.cancel.set()
		self.stream.close()
		if self.session:
			self.session.stop.set()
		if self.plugin._aiTask is self:
			if self.plugin._menuItem:
				self.plugin._menuItem.SetItemLabel("TouchWiz Access…")
			if message:
				self.plugin._aiTask = None
				if not blocked():
					self.plugin._speakRotorMessage(self.t(message))

	def worker(self):
		try:
			self.session = liveSession.Session(apiKeyStore.load(), self.cancel)
			answer = self.session.run(self.prompt, self.stream.frame, Actions(self).invoke,
				lambda text: wx.CallAfter(self.tell, self.t(text) if text == liveSession.SHARING else text))
			status = ""
		except liveSession.Failure as exc:
			status, answer = str(exc), ""
		except Exception:
			status, answer = liveSession.FAILED, ""
		finally:
			self.stream.close()
		wx.CallAfter(self.finish, status, answer)

	def tell(self, text):
		if self.active() and not blocked() and (not self.lines or self.lines[-1] != text):
			self.lines.append(text)
			self.plugin._speakRotorMessage(self.lines[-1])

	def finish(self, status, answer):
		if not self.active():
			return
		self.stop()
		self.plugin._aiTask = None
		if blocked():
			return
		message = self.t(status) if status else answer
		if self.stream.hasFrame.is_set():
			message = self.t(liveSession.STOPPED) + " " + message
		self.plugin._speakRotorMessage(message)
		gui.mainFrame.prePopup()
		try:
			with wx.Dialog(gui.mainFrame, title="TouchWiz · GPT Live 1.2", style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER) as dialog:
				self.plugin._aiDialog = dialog
				if localeCodes(self.plugin.settings.data["language"])[-1] == "ar":
					dialog.SetLayoutDirection(wx.Layout_RightToLeft)
				form = BoxSizerHelper(dialog, orientation=wx.VERTICAL)
				result = form.addLabeledControl(self.t("Progress and response"), wx.TextCtrl,
					style=wx.TE_MULTILINE | wx.TE_READONLY, size=(490, 280))
				result.ChangeValue("\n\n".join([message, *self.lines]))
				form.addItem(wx.Button(dialog, id=wx.ID_CANCEL, label=self.t("Close")))
				dialog.SetSizerAndFit(form.sizer)
				result.SetFocus()
				dialog.ShowModal()
		finally:
			self.plugin._aiDialog = None
			gui.mainFrame.postPopup()
