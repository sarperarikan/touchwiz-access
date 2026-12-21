# Copyright (C) 2026 AccessiMind Contributors
# This file is covered by the GNU General Public License version 2 or later.

import os
from gettext import translation
from pathlib import Path

import addonHandler
import api
import eventHandler
import globalPluginHandler
import globalVars
import gui
import inputCore
import speech
import textInfos
import ui
import winUser
import wx
from browseMode import reportPassThrough
from keyboardHandler import KeyboardInputGesture
from logHandler import log
from scriptHandler import script
from speech.commands import LangChangeCommand
from speech.priorities import Spri
from utils.security import isLockScreenModeActive, isRunningOnSecureDesktop, post_sessionLockStateChanged

from .actions import runAction
from .analysisImage import getFocusedAnalysisImage
from .localization import ADDON_ROOT, documentEdgeAnnouncement, localeCodes
from .preferences import DEFAULT_KEY, GESTURES, Settings, appKey, effectiveBindings
from .rotor import WINDOWS_AI_MODE, Rotor, getDocument, windowModes
from .shellGestures import ShellGestureOverride
from .strokes import MATCH_LIMIT, distance
from .touchpad import TouchpadInput
from .windowsAI import WindowsAIAnalysis
from .windowFocus import FOCUS_ROLES, moveFocus

addonHandler.initTranslation()

_SWIPE_KEYS = {"swiperight": "downArrow", "swipeleft": "upArrow", "swipeup": "shift+tab", "swipedown": "tab"}
_WINDOW_KEYS = {
	"threeFingerSwipeRight": "alt+escape",
	"threeFingerSwipeLeft": "alt+shift+escape",
	"fourFingerSwipeDown": "windows+r",
}
_DOCUMENT_EDGE_KEYS = {"twoFingerTopDoubleTap": "control+home", "twoFingerBottomDoubleTap": "control+end"}
_TAP_KEYS = {
	"doubletap": "enter",
	**_DOCUMENT_EDGE_KEYS,
	"threeFingerDoubleTap": "control+c",
	"threeFingerTripleTap": "control+v",
}
_TAP_MESSAGES = {
	"threeFingerDoubleTap": "Content copied",
	"threeFingerTripleTap": "Content pasted",
}
_ROTOR_ANNOUNCEMENT_DELAY_MS = 35
_MODE_LABELS = {
	"default": "Default navigation",
	WINDOWS_AI_MODE: "Describe with Windows AI",
	"keyboardFocus": "Keyboard focus",
	"arrowKeys": "Arrow keys",
	"explorerTabs": "File Explorer tabs",
	"button": "Buttons",
	"link": "Links",
	"formField": "Form fields",
	"landmark": "Landmarks",
	"heading": "Headings",
	"edit": "Text fields",
	"checkBox": "Checkboxes",
	"radioButton": "Radio buttons",
	"comboBox": "Combo boxes",
	"list": "Lists",
	"listItem": "List items",
	"tree": "Tree views",
	"treeItem": "Tree items",
	"table": "Tables",
	"tableRow": "Table rows",
	"tableCell": "Table cells",
	"toolBar": "Toolbars",
	"graphic": "Images",
	"visitedLink": "Visited links",
	"unvisitedLink": "Unvisited links",
	"notLinkBlock": "Text outside links",
	"blockQuote": "Block quotes",
	"separator": "Separators",
	"frame": "Frames",
	"embeddedObject": "Embedded objects",
	"annotation": "Annotations",
	"textParagraph": "Text paragraphs",
	"error": "Spelling errors",
	**{f"heading{level}": f"Level {level} headings" for level in range(1, 10)},
}


class _TapKeyGesture(KeyboardInputGesture):
	def _get_shouldReportAsCommand(self):
		return False

	def _get_speechEffectWhenExecuted(self):
		return None


class _DocumentEdgeGesture(_TapKeyGesture):
	def executeScript(self, script):
		if winUser.getForegroundWindow() != self.foreground or getDocument() is not self.document:
			return
		super().executeScript(script)
		command = "script_bottomOfDocument" if self.atEnd else "script_topOfDocument"
		if script == getattr(self.document, command, None):
			self.announce(self.document, self.foreground, self.atEnd)

	def send(self):
		if winUser.getForegroundWindow() == self.foreground and getDocument() is self.document:
			super().send()


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
	scriptCategory = "TouchWiz Access"

	def __init__(self):
		super().__init__()
		self._touchpad: TouchpadInput | None = None
		self._rotor = Rotor()
		self._windowsAI = WindowsAIAnalysis(self._windowsAIStatus, wx.CallAfter)
		self._browseState = None
		self._announcement: wx.CallLater | None = None
		self._speakingRotor = False
		self._allowRotorActionSpeech = False
		self._recordingCallback = None
		self._recordingOnly = False
		self._testGesture = None
		self._testTimer = None
		self._testOnly = False
		self._aiTask = None
		self._aiDialog = None
		self._settingsDialog = None
		self._menuItem = None
		configPath = getattr(globalVars.appArgs, "configPath", None)
		self.settings = Settings(Path(configPath) / "touchwiz-access.json" if configPath else None)
		localAppData = os.environ.get("LOCALAPPDATA")
		self._shellGestures = ShellGestureOverride(
			Path(localAppData) / "TouchWizAccess" if configPath and localAppData else None
		)
		if not isRunningOnSecureDesktop() and not isLockScreenModeActive():
			self._shellGestures.recover()
		self._settingsChanged()
		self._tray = getattr(gui.mainFrame, "sysTrayIcon", None)
		if self._tray:
			self._menuItem = self._tray.preferencesMenu.Append(wx.ID_ANY, "TouchWiz Access…")
			self._tray.Bind(wx.EVT_MENU, self._openSettings, self._menuItem)
		post_sessionLockStateChanged.register(self._onSessionLock)
		speech.filter_speechSequence.register(self._filterRotorSpeech)
		if self.settings.data.get("startEnabled", False):
			self._startNavigation()

	def terminate(self):
		self._cancelAI()
		self._windowsAI.close()
		if self._settingsDialog:
			self._settingsDialog.EndModal(wx.ID_CANCEL)
		self._stopNavigation()
		if self._menuItem:
			self._tray.Unbind(wx.EVT_MENU, source=self._menuItem)
			self._tray.preferencesMenu.Delete(self._menuItem.GetId())
		speech.filter_speechSequence.unregister(self._filterRotorSpeech)
		post_sessionLockStateChanged.unregister(self._onSessionLock)
		super().terminate()

	def translator(self, language=None):
		selected = language or self.settings.data["language"]
		codes = localeCodes(selected)
		localeDir = ADDON_ROOT / "locale"
		if selected == "auto" and not any(
			(localeDir / code / "LC_MESSAGES" / "nvda.mo").is_file() for code in codes
		):
			return _
		return translation(
			"nvda",
			localedir=localeDir,
			languages=codes,
			fallback=True,
		).gettext

	def _settingsChanged(self):
		self._t = self.translator()
		self.clearGestureBindings()
		key = self.settings.data["toggleKey"]
		try:
			if key != DEFAULT_KEY:
				KeyboardInputGesture.fromName(key)
		except ValueError:
			key = DEFAULT_KEY
		self.bindGesture("kb:NVDA+alt+shift+c", "openAiPrompt")
		self.bindGesture("kb:NVDA+alt+shift+x", "stopComputerUse")
		self.bindGesture(f"kb:{key}", "toggleTouchpadNavigation")
		self._updateStrokeHandler()


	@script(description=_("Open TouchWiz AI prompt"), speakOnDemand=True)
	def script_openAiPrompt(self, gesture):
		self._openAiPrompt()

	@script(description=_("Stop screen sharing"), speakOnDemand=True)
	def script_stopComputerUse(self, gesture):
		if self._aiTask:
			self._cancelAI()
			self._speakRotorMessage(self._t("Screen sharing stopped."))

	def _cancelAI(self):
		if self._aiTask:
			self._aiTask.stop()
			self._aiTask = None
		if self._aiDialog and self._aiDialog.IsModal():
			self._aiDialog.EndModal(wx.ID_CANCEL)

	def _openAiPrompt(self):
		from .aiPrompt import Prompt, Task, blocked
		from .analysisImage import _captureBlocked, _protectedBranch

		if blocked() or self._settingsDialog:
			return
		if self._aiTask:
			self.script_stopComputerUse(None)
			return
		if self._aiDialog:
			self._aiDialog.Raise()
			return
		hwnd = winUser.getForegroundWindow()
		focus = api.getFocusObject()
		if not focus or _captureBlocked() or _protectedBranch(focus, hwnd):
			self._speakRotorMessage(self._t("Image description is unavailable on this screen."))
			return
		self._cancelAnnouncement()
		gui.mainFrame.prePopup()
		try:
			with Prompt(self, self._application()) as dialog:
				self._aiDialog = dialog
				if dialog.ShowModal() != wx.ID_OK or blocked():
					return
				prompt = dialog.prompt.GetValue().strip()
				if not prompt:
					return
				task = Task(self, hwnd, prompt)
		finally:
			self._aiDialog = None
			gui.mainFrame.postPopup()
		self._aiTask = task
		wx.CallLater(450, task.start)

	def _openSettings(self, event):
		if self._aiTask:
			return self.script_stopComputerUse(None)
		if self._aiDialog is not None or self._aiTask is not None:
			return
		from .settingsDialog import TouchWizSettingsDialog

		if self._settingsDialog:
			self._settingsDialog.Raise()
			return
		gui.mainFrame.prePopup()
		test = None
		try:
			with TouchWizSettingsDialog(gui.mainFrame, self) as dialog:
				self._settingsDialog = dialog
				if dialog.ShowModal() == wx.ID_OK:
					test = dialog.testAfterSave
		finally:
			self.endRecording()
			self._settingsDialog = None
			gui.mainFrame.postPopup()
		if test:
			wx.CallAfter(self.armGestureTest, *test)

	def saveSettings(self, data):
		self.settings.save(data)
		self._settingsChanged()

	def beginRecording(self, callback):
		if self._touchpad is None:
			if not self._startNavigation(announce=False):
				return False
			self._recordingOnly = True
		self._recordingCallback = callback
		receiver = self._touchpad
		receiver.startRecording()
		if self._touchpad is not receiver:
			return False
		receiver.reset()
		self._updateStrokeHandler()
		return True

	def endRecording(self):
		self._recordingCallback = None
		if self._recordingOnly:
			self._recordingOnly = False
			self._stopNavigation()
		elif self._touchpad and self._touchpad.recording:
			self._touchpad.stopRecording()
			self._touchpad.reset()
			self._updateStrokeHandler()

	def _updateStrokeHandler(self):
		if self._touchpad is not None:
			needed = self._touchpad.recording or self.settings.data["gestures"]
			self._touchpad.strokeHandler = self._handleStroke if needed else None

	@staticmethod
	def _application():
		focus = api.getFocusObject()
		return appKey(getattr(getattr(focus, "appModule", None), "appName", ""))

	def _bindings(self):
		return effectiveBindings(self.settings.data, self._application())

	def _handleStroke(self, shape, direction=None, drawing=None):
		if self._touchpad.recording:
			if self._recordingCallback:
				callback = self._recordingCallback
				if shape is not None:
					self._recordingCallback = None
				wx.CallAfter(callback, shape, direction)
			return None
		if direction == "fourFingerTap" and self._aiTask:
			return direction
		definitions = self.settings.data["gestures"]
		matches = (
			(
				min(
					distance(sample, definitions[gesture]["shape"])
					for sample in (shape, drawing)
					if sample is not None
				),
				gesture,
			)
			for gesture in self._bindings()
			if gesture in definitions
		)
		score, gesture = min(matches, default=(float("inf"), None))
		return gesture if score <= MATCH_LIMIT else None

	def armGestureTest(self, gesture, profile):
		self._finishGestureTest()
		temporary = self._touchpad is None
		if temporary and not self._startNavigation(announce=False):
			return
		self._testOnly = temporary
		self._testGesture = (gesture, profile)
		self._testTimer = wx.CallLater(30000, self._gestureTestExpired)
		ui.message(self._t("Switch to the target application and draw the gesture within 30 seconds."))

	def _clearGestureTest(self):
		self._testGesture = None
		if self._testTimer:
			self._testTimer.Stop()
			self._testTimer = None

	def _gestureTestExpired(self):
		self._finishGestureTest()
		ui.message(self._t("The action test timed out."))

	def _finishGestureTest(self):
		if self._testOnly:
			self._stopNavigation()
		else:
			self._clearGestureTest()

	def _onSessionLock(self, isNowLocked):
		if isNowLocked:
			self._cancelAI()
			self._windowsAI.close()
			self.endRecording()
		self._finishGestureTest()
		self._cancelAnnouncement()
		self._restoreBrowseSettings()
		if self._touchpad is not None:
			self._touchpad.fastHorizontal = False
			self._touchpad.reset()
			if isNowLocked:
				self._touchpad.restoreNativeGestures()
				self._shellGestures.stop()
			else:
				self._touchpad.suspendNativeGestures()
				self._shellGestures.start()
				wx.CallAfter(self._syncBrowseDocument)

	def event_foreground(self, obj, nextHandler):
		if self._touchpad is not None and self._touchpad.foregroundChanged():
			self._cancelAnnouncement()
		nextHandler()

	def event_gainFocus(self, obj, nextHandler):
		nextHandler()
		if self._touchpad is not None and not self._touchpad.recording:
			wx.CallAfter(self._syncBrowseDocument)

	def _syncBrowseDocument(self):
		if (
			self._touchpad is None
			or self._touchpad.recording
			or isLockScreenModeActive()
			or isRunningOnSecureDesktop()
			or eventHandler.isPendingEvents("gainFocus")
		):
			return
		document = getDocument()
		if self._browseState is None or self._browseState[0] is not document:
			self._useBrowseMode(document)

	def _useBrowseMode(self, document):
		if self._browseState is not None and self._browseState[0] is not document:
			self._restoreBrowseSettings()
		if document is None:
			return
		if self._browseState is None:
			self._browseState = (document, document.disableAutoPassThrough, document.singleLetterNavEnabled)
		if document.passThrough:
			document.passThrough = False
			reportPassThrough(document)
		if not document.disableAutoPassThrough:
			document.disableAutoPassThrough = True
		if not document.singleLetterNavEnabled:
			document.singleLetterNavEnabled = True

	def _restoreBrowseSettings(self):
		if self._browseState is None:
			return
		document, autoPassThroughDisabled, singleLetterNav = self._browseState
		self._browseState = None
		if document.disableAutoPassThrough and not autoPassThroughDisabled:
			document.disableAutoPassThrough = False
		if document.singleLetterNavEnabled and not singleLetterNav:
			document.singleLetterNavEnabled = False

	def _isRotorSpeechBlocked(self):
		return self._touchpad is not None and self._touchpad.rotorSpeechBlocked

	def event_mouseMove(self, obj, nextHandler, x, y):
		# NVDA's mouse event can cancel speech before speaking the hovered item.
		if self._touchpad is None or not self._touchpad.mouseReportingBlocked:
			nextHandler()

	def _filterRotorSpeech(self, sequence):
		if not self._speakingRotor and not self._allowRotorActionSpeech and self._isRotorSpeechBlocked():
			return []
		return sequence

	def _stopNavigation(self):
		self._testOnly = False
		self._clearGestureTest()
		self._cancelAnnouncement()
		self._restoreBrowseSettings()
		try:
			if self._touchpad is not None:
				self._touchpad.close()
		finally:
			self._touchpad = None
			self._shellGestures.stop()
		self._rotor = Rotor()

	def _cancelAnnouncement(self):
		if self._announcement is not None:
			self._announcement.Stop()
			self._announcement = None

	def _announceRotorMode(self, mode):
		self._announcement = None
		if mode.startswith("heading") and mode != "heading":
			label = self._t("Level {level} headings").format(level=mode.removeprefix("heading"))
		else:
			label = self._t(_MODE_LABELS[mode])
		if mode == WINDOWS_AI_MODE:
			if self._touchpad is not None and self._touchpad.tapActivation and "doubletap" not in self._bindings():
				label += ". " + self._t("Double-tap with one finger to describe a screenshot of the focused area.")
			else:
				label += ". " + self._t("You can assign a shortcut for this command in NVDA Input Gestures.")
		self._speakRotorMessage(label)

	def _speakRotorMessage(self, text):
		self._speakingRotor = True
		try:
			ui.message(text, speechPriority=Spri.NOW)
		finally:
			self._speakingRotor = False

	def _announceFeedback(self, text):
		self._announcement = None
		self._speakRotorMessage(text)

	def _announceDocumentEdge(self, document, foreground, atEnd):
		if (
			self._touchpad is None
			or self._touchpad.recording
			or isLockScreenModeActive()
			or isRunningOnSecureDesktop()
			or winUser.getForegroundWindow() != foreground
			or getattr(api.getFocusObject(), "treeInterceptor", None) is not document
			or not document.isReady
		):
			return
		position = textInfos.POSITION_LAST if atEnd else textInfos.POSITION_FIRST
		try:
			caret = document.makeTextInfo(textInfos.POSITION_CARET)
			edge = document.makeTextInfo(position)
			if caret.compareEndPoints(edge, "startToStart") != 0:
				return
		except (NotImplementedError, LookupError, OSError, RuntimeError):
			return
		message, language = documentEdgeAnnouncement(self.settings.data["language"], atEnd, self._t)
		speech.speak([LangChangeCommand(language), message], priority=Spri.NORMAL)

	def _windowsAIStatus(self, status, description=None):
		if isRunningOnSecureDesktop() or isLockScreenModeActive():
			return
		if status == "ok" and description:
			self._speakRotorMessage(description)
			return
		messages = {
			"describing": "Describing the focused area.",
			"preparing": "Preparing the Windows AI model.",
			"busy": "A Windows AI request is already in progress.",
			"missing": "Install the TouchWiz Windows AI helper to use image description.",
			"ready": "Windows AI is ready to describe images.",
			"notReady": "The Windows AI model is not ready. Run Prepare Windows AI image description from NVDA Input Gestures.",
			"unsupported": "Windows AI image description is not available on this PC.",
			"hardwareUnsupported": "This PC does not support Windows AI image description.",
			"osUpdateNeeded": "Update Windows to use AI image description.",
			"capabilityMissing": "The Windows AI helper does not have permission to use the system model.",
			"disabled": "Windows AI image description is disabled in Windows.",
			"unavailable": "Windows AI image description is temporarily unavailable.",
			"invalidImage": "Windows AI could not read the captured image.",
			"timeout": "The Windows AI request timed out.",
			"error": "Windows AI could not complete the request.",
		}
		self._speakRotorMessage(self._t(messages.get(status, messages["error"])))

	@script(description=_("Describe a screenshot of the focused area with Windows AI"), speakOnDemand=True)
	def script_describeWithWindowsAI(self, gesture):
		if self._settingsDialog or isRunningOnSecureDesktop() or isLockScreenModeActive():
			return
		self._cancelAnnouncement()
		originHwnd = winUser.getForegroundWindow()
		image, reason = getFocusedAnalysisImage()
		if not reason and (not image or not originHwnd or winUser.getForegroundWindow() != originHwnd):
			reason = "imageUnavailable"
		if reason:
			messages = {
				"blocked": "Image description is unavailable on this screen.",
				"protected": "Image description is unavailable in protected fields.",
				"imageUnavailable": "The focused area could not be captured. Bring it into view and try again.",
			}
			self._speakRotorMessage(self._t(messages.get(reason, messages["imageUnavailable"])))
		elif not isRunningOnSecureDesktop() and not isLockScreenModeActive():
			self._windowsAIStatus(self._windowsAI.start("describe", image))

	# Keep previously assigned NVDA input gestures working after the command is renamed.
	def script_analyzeWithCopilot(self, gesture):
		self.script_describeWithWindowsAI(gesture)

	@script(description=_("Prepare Windows AI image description"), speakOnDemand=True)
	def script_prepareWindowsAI(self, gesture):
		if self._settingsDialog or isRunningOnSecureDesktop() or isLockScreenModeActive():
			return
		result = gui.messageBox(
			self._t("Windows may download the image description model. Prepare it now?"),
			self._t("Prepare Windows AI image description"),
			wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
		)
		if result == wx.YES and not isRunningOnSecureDesktop() and not isLockScreenModeActive():
			self._windowsAIStatus(self._windowsAI.start("prepare"))

	def _emulateTap(self, gesture):
		self._cancelAnnouncement()
		speech.cancelSpeech()
		document = getDocument() if gesture in _DOCUMENT_EDGE_KEYS else None
		if document is not None:
			self._useBrowseMode(document)
			key = _DocumentEdgeGesture.fromName(_TAP_KEYS[gesture])
			key.document = document
			key.foreground = winUser.getForegroundWindow()
			key.atEnd = gesture == "twoFingerBottomDoubleTap"
			key.announce = self._announceDocumentEdge
		else:
			key = _TapKeyGesture.fromName(_TAP_KEYS[gesture])
		scriptCopy = (
			gesture == "threeFingerDoubleTap"
			and getattr(getattr(key, "script", None), "__name__", None) == "script_copyToClipboard"
			and not getattr(getattr(key.script, "__self__", None), "_nativeAppSelectionMode", False)
		)
		inputCore.manager.emulateGesture(key)
		if not scriptCopy and (feedback := _TAP_MESSAGES.get(gesture)):
			self._announcement = wx.CallLater(
				_ROTOR_ANNOUNCEMENT_DELAY_MS,
				self._announceFeedback,
				self._t(feedback),
			)

	def _handleGesture(self, gesture):
		if gesture == "rotorStarted":
			self._allowRotorActionSpeech = False
			if self._isRotorSpeechBlocked():
				speech.cancelSpeech()
			return
		if gesture == "fourFingerTap" and self._aiTask:
			self.script_stopComputerUse(None)
			return
		if eventHandler.isPendingEvents("gainFocus"):
			return
		early = gesture.endswith("Early")
		gesture = gesture.removesuffix("Early")
		if self._touchpad is not None and self._touchpad.recording:
			return
		action = self._bindings().get(gesture)
		if action:
			if gesture in ("clockwise", "counterclockwise"):
				self._allowRotorActionSpeech = True
			definition = self.settings.data["gestures"].get(gesture)
			name = definition["name"] if definition else self._t(GESTURES[gesture])
			test = self._testGesture in ((gesture, ""), (gesture, self._application()))
			if test:
				self._clearGestureTest()
			try:
				if not runAction(action, name):
					ui.message(self._t("This NVDA action is unavailable in the current application."))
				elif test:
					ui.message(self._t("Test gesture recognized. The assigned action was sent."))
			except (OSError, ValueError, inputCore.NoInputGestureAction):
				ui.message(self._t("The assigned action could not be run."))
			finally:
				if test:
					self._finishGestureTest()
			return
		if gesture == "fourFingerTap":
			self._cancelAnnouncement()
			self._openAiPrompt()
			return
		if gesture in _WINDOW_KEYS:
			self._cancelAnnouncement()
			KeyboardInputGesture.fromName(_WINDOW_KEYS[gesture]).send()
			return
		if gesture == "doubletap":
			document = getDocument()
			if self._rotor.mode(document, windowModes(winUser.getForegroundWindow())) == WINDOWS_AI_MODE:
				if not early:
					self.script_describeWithWindowsAI(None)
				return
		if gesture in _TAP_KEYS:
			self._emulateTap(gesture)
			return
		document = getDocument()
		hwnd = winUser.getForegroundWindow()
		nativeModes = None if document else windowModes(hwnd)
		mode = self._rotor.mode(document, nativeModes)
		if gesture in ("clockwise", "counterclockwise"):
			self._cancelAnnouncement()
			mode = self._rotor.advance(document, forward=gesture == "clockwise", nativeModes=nativeModes)
			if mode != WINDOWS_AI_MODE:
				self._useBrowseMode(document)
			# Coalesce closely spaced steps so speech follows the latest selection.
			self._announcement = wx.CallLater(_ROTOR_ANNOUNCEMENT_DELAY_MS, self._announceRotorMode, mode)
		elif mode in ("default", WINDOWS_AI_MODE):
			if mode == "default":
				self._useBrowseMode(document)
			if not early:
				inputCore.manager.emulateGesture(KeyboardInputGesture.fromName(_SWIPE_KEYS[gesture]))
		elif document is None:
			if mode in FOCUS_ROLES:
				if gesture in ("swiperight", "swipeleft"):
					forward = gesture == "swiperight"
					if not moveFocus(hwnd, mode, forward):
						ui.message(
							self._t(
								"No next control of this type in the active window."
								if forward
								else "No previous control of this type in the active window."
							)
						)
			else:
				self._rotor.moveInWindow(hwnd, mode, gesture)
		elif gesture in ("swiperight", "swipeleft"):
			self._useBrowseMode(document)
			self._rotor.move(document, forward=gesture == "swiperight")
		if self._touchpad is not None:
			self._touchpad.fastHorizontal = mode not in ("default", WINDOWS_AI_MODE)

	@script(
		description=_("Toggles touchpad navigation"),
		gesture="kb:NVDA+alt+shift+t",
	)
	def script_toggleTouchpadNavigation(self, gesture):
		if isRunningOnSecureDesktop() or isLockScreenModeActive():
			return
		if self._touchpad is not None:
			self._stopNavigation()
			ui.message(self._t("Touchpad navigation off."))
			return
		self._startNavigation()

	def _startNavigation(self, announce=True):
		if isRunningOnSecureDesktop() or isLockScreenModeActive():
			return False
		try:
			touchpad = TouchpadInput(self._handleGesture, lambda: self._aiTask)
		except (OSError, RuntimeError):
			log.debugWarning("Could not start TouchWiz Access raw input", exc_info=True)
			ui.message(self._t("Could not start touchpad navigation."))
			return False
		if not touchpad.hasCompatibleDevice():
			touchpad.close()
			ui.message(self._t("No compatible Windows Precision Touchpad found."))
			return False
		self._touchpad = touchpad
		self._updateStrokeHandler()
		if announce:
			self._syncBrowseDocument()
		message = self._t("Touchpad navigation on. Swipe with one finger to use the arrow and tab keys.")
		if not touchpad.suspendNativeGestures():
			message += " " + self._t("Windows tap and scroll gestures could not be suspended.")
		if not self._shellGestures.start():
			message += " " + self._t("Windows three- and four-finger gestures could not be suspended.")
		if announce:
			ui.message(message)
		return True
