# This file is covered by the GNU General Public License version 2 or later.
"""Execute one desktop operation at a time on the NVDA GUI thread."""

import json
import threading

import api
import eventHandler
import winUser
import wx

from . import analysisImage as capture, desktopTools as tools, installedApps, windowManager
from .actions import runAction
from .analysisImage import _captureBlocked, _protectedBranch


class Actions:
	def __init__(self, task):
		self.task = task
		self.cancel = task.cancel
		self.t = task.t
		self.tell = task.tell
		self.hwnd = task.hwnd
		self.sized = set()
		self.focus = self.png = self.crop = self.target = None
		self.appIds = {}
		self.windowIds = {}
		self.catalog = None
		self.busy = threading.Lock()

	def active(self):
		session = getattr(self.task, "session", None)
		return not self.cancel.is_set() and self.task.active() and not (session and session.stop.is_set())

	def stop(self, message):
		self.task.stop(message)
		self.cancel.set()

	def safe(self):
		focus = api.getFocusObject()
		return bool(self.active() and focus and not _captureBlocked()
			and winUser.getForegroundWindow() == self.hwnd and not eventHandler.isPendingEvents("gainFocus")
			and winUser.isDescendantWindow(self.hwnd, focus.windowHandle)
			and not _protectedBranch(focus, self.hwnd))

	def invoke(self, name, args):
		"""Worker entry point. Never queue a concurrent request for later execution."""
		if not self.busy.acquire(blocking=False):
			return "Action already in progress. Observe again before acting.", None
		try:
			try:
				tools.validate(name, args, self.png)
			except ValueError:
				return "Invalid action or no current image. Observe again.", None
			args = dict(args)
			if name == "desktop_type":
				args["text"] = args["text"].replace("\r\n", "\n").replace("\r", "\n")
			return self._invoke(name, args)
		finally:
			self.busy.release()

	def _invoke(self, name, args):
		# Catalog lookup may take seconds. Never run PowerShell on NVDA's GUI thread.
		if name == "desktop_apps" and self.catalog is None and not self.cancel.is_set():
			wx.CallAfter(self.tell, self.t("Searching installed applications…"))
			self.catalog = installedApps.apps()
		done = threading.Event()
		reply = []
		recovery = ""

		def respond(text, image=None):
			reply.append((recovery + text, image))
			done.set()

		def schedule(callback, delay=0):
			def guard():
				if done.is_set():
					return
				if not self.active():
					if not self.cancel.is_set():
						self.stop("The GPT Live session was interrupted. Check your connection and API access.")
					self.cancel.set()
					return
				try:
					if _captureBlocked():
						return self.stop("Computer Use cancelled.")
					callback()
				except Exception:
					self.stop("The action could not be verified. Computer Use stopped.")
			if delay:
				wx.CallLater(delay, guard)
			else:
				wx.CallAfter(guard)

		def afterInput(delay):
			self.task.stream.changed()
			schedule(observe, delay)

		def observe(attempt=0):
			self.png = self.crop = self.target = None
			hwnd = winUser.getForegroundWindow()
			if not self.hwnd or (hwnd != self.hwnd and windowManager.related(hwnd, self.hwnd)):
				self.hwnd = hwnd
			if not self.hwnd or hwnd != self.hwnd:
				return respond("No selected window in foreground. Use desktop_windows and desktop_switch or desktop_apps.")
			if not self.safe():
				if attempt < 3 and eventHandler.isPendingEvents("gainFocus"):
					return schedule(lambda: observe(attempt + 1), 200)
				return respond("No accessible focus. Use desktop_windows to switch or desktop_apps to launch.")
			if hwnd not in self.sized:
				self.sized.add(hwnd)
				if windowManager.maximize(hwnd):
					self.task.stream.changed()
					self.tell(self.t("Maximizing the window…"))
					return schedule(observe, 900)
			publish(*self.task.stream.observation())

		def publish(png, crop, reason):
			self.png, self.crop = png, crop
			if reason in ("protected", "blocked") or not self.safe():
				self.png = self.crop = None
				return respond("Protected or unavailable view. No input allowed. Use desktop_apps or desktop_windows.")
			self.focus = api.getFocusObject()
			self.target = self.identity(self.focus)
			if not self.png:
				self.tell(self.t("Image unavailable. Using NVDA focus and keyboard."))
				return respond(f"NVDA focus {self.target!r}. No image. Use desktop_key, desktop_type, nvda_read, desktop_windows or desktop_apps.")
			size = tools.dimensions(self.png)
			app = getattr(getattr(self.focus, "appModule", None), "appName", "") or ""
			context = f" Application {app!r}. Editable: {self.editable()}. Word body: {self.wordDocument()}."
			respond(f"Current screenshot {size[0]}x{size[1]}. NVDA focus {self.target!r}. All monitors." + context + self.settingsState(app), self.png)

		def listing():
			self.windowIds = {f"w{i}": row for i, row in enumerate(windowManager.windows(), 1)}
			return [{"id": key, "app": exe, "title": title[:180], "active": hwnd == winUser.getForegroundWindow()}
				for key, (hwnd, pid, exe, title) in self.windowIds.items()]

		def switched(hwnd, pid, attempt=0):
			if winUser.getForegroundWindow() == hwnd and any(
				row[:2] == (hwnd, pid) for row in windowManager.windows()
			):
				self.hwnd = hwnd
				self.task.stream.changed()
				self.tell(self.t("Window selected."))
				return observe()
			if attempt < 6:
				return schedule(lambda: switched(hwnd, pid, attempt + 1), 250)
			respond("Windows did not activate this window. Refresh desktop_windows and retry.")

		def afterClose(hwnd, pid):
			self.png = self.target = self.crop = None
			if not any(row[:2] == (hwnd, pid) for row in windowManager.windows()):
				self.hwnd = None
				self.tell(self.t("Window closed."))
				return respond("Window closed. Use desktop_windows to select another window.")
			if windowManager.related(winUser.getForegroundWindow(), hwnd):
				return observe()
			respond("Close was requested but the window is still open. Check desktop_windows. Do not discard changes.")

		def authorize(label):
			app = getattr(getattr(api.getFocusObject(), "appModule", None), "appName", "") or ""
			# Use actual NVDA target semantics, not the search payload or a model-generated caption.
			if name == "desktop_type" and self.wordDocument():
				label = "Word document"
			elif name == "desktop_type" and app.casefold() == "systemsettings" and tools.searchField(self.target[1], app):
				label = self.target[1]
			elif name == "desktop_key" and args["key"] in ("Enter", "Space") and self.wordDocument():
				label = "Word document"
			elif label and tools.browser(app):
				if name == "desktop_type" and tools.searchField(self.target[1], app):
					label = self.target[1]
				elif name == "desktop_click" and self.hitLink:
					label = tools.linkLabel(self.hit[1])
				elif name == "desktop_key" and args["key"] == "Enter" and self.isLink(self.focus):
					label = tools.linkLabel(self.target[1])
			if label and name != "desktop_launch":
				label += " " + app
			if not label or tools.needsReview(name, args, label, False) or self.uncertain(name, args):
				self.tell(self.t("Action skipped. Checking other options."))
				if name == "desktop_type":
					respond("Typing skipped. Focus the writable document body first. Use a blank Word document "
						"if requested. Never type into read-only or protected controls or repeat partial text.")
				else:
					respond("Action skipped. Do not repeat it or bypass a restriction. Continue independent safe steps "
						"within the task, such as public research or locating the requested setting.")
				return False
			return self.active()

		def manage():
			focus = api.getFocusObject()
			if focus and _protectedBranch(focus, winUser.getForegroundWindow()):
				return self.stop("Computer Use cancelled.")
			if name == "desktop_apps":
				query = args["query"].casefold().replace("i̇", "i")
				found = [(label, key) for label, key in self.catalog
					if query == "*" or query in label.casefold().replace("i̇", "i")]
				self.appIds.update({key: label for label, key in found})
				return respond(json.dumps([{"name": label, "id": key} for label, key in found], ensure_ascii=False)
					if found else "No matches. Retry desktop_apps with a shorter name or *.")
			if name == "desktop_windows":
				self.tell(self.t("Reading open windows…"))
				return respond(json.dumps(listing(), ensure_ascii=False))
			if name == "desktop_launch":
				key = args["id"]
				if key not in self.appIds:
					return respond("Unknown app ID. Use desktop_apps.")
				label = self.t("Open application") + " — " + self.appIds[key]
				if not authorize(label):
					return
				self.tell(label)
				if not installedApps.launch(key):
					self.tell(self.t("Windows could not open this application."))
					return respond("Windows could not launch the selected application. Check desktop_windows for an existing instance.")
				self.task.stream.changed()
				self.tell(self.t("Application launch requested."))
				self.hwnd = self.target = self.png = self.crop = None
				return schedule(lambda: respond("Launch requested. Use desktop_switch on the matching window. "
					"If not visible yet, retry desktop_windows. " + json.dumps(listing(), ensure_ascii=False)), 1400)
			if name == "desktop_switch":
				row = self.windowIds.get(args["id"])
				if not row or row not in windowManager.windows():
					return respond("Unknown or changed window. Refresh desktop_windows.")
				hwnd, pid, exe, title = row
				self.tell(self.t("Switching to") + " — " + (title or exe))
				self.png = self.target = self.crop = None
				if winUser.getForegroundWindow() != hwnd:
					windowManager.activate(hwnd, pid)
				return schedule(lambda: switched(hwnd, pid), 900)
			if name == "desktop_close":
				row = next((row for row in windowManager.windows() if row[0] == self.hwnd), None)
				if not row or not self.safe():
					return respond("No selected foreground window. Use desktop_windows and desktop_switch.")
				hwnd, pid, exe, title = row
				label = self.t("Close window") + " — " + (title or exe)
				if not authorize(label):
					return
				self.tell(label)

				def closeSelected():
					if row not in windowManager.windows() or not self.safe():
						return respond("Window changed. Close cancelled.")
					if not windowManager.close(hwnd, pid):
						return respond("Windows refused the close request.")
					self.task.stream.changed()
					self.tell(self.t("Close requested."))
					schedule(lambda: afterClose(hwnd, pid), 750)

				return schedule(closeSelected, 1000)

		def checkTarget(resume, sent=0, attempt=0):
			nonlocal recovery
			if _captureBlocked():
				self.stop("Computer Use cancelled.")
				return False
			focus = api.getFocusObject()
			sameWindow = winUser.getForegroundWindow() == self.hwnd
			pending = eventHandler.isPendingEvents("gainFocus")
			if sameWindow and focus and _protectedBranch(focus, self.hwnd):
				self.stop("Computer Use cancelled.")
				return False
			if sameWindow and (pending or not focus) and attempt < 5:
				schedule(lambda: checkTarget(resume, sent, attempt + 1), 200)
				return False
			if (sameWindow and not pending and focus and self.safe()
				and focus is self.focus and self.identity(focus) == self.target):
				return resume()

			# Discard stale input. Only a new model decision can authorize another action.
			self.png = self.crop = self.target = None
			self.tell(self.t("Focus changed. Checking the screen again."))
			recovery = (f"Typing interrupted after {sent} character(s). Verify the field before continuing. "
				"Never retype the prefix or send the remainder to another field. " if sent else
				"No input sent. Reassess the current view before choosing another action. ")
			if not sameWindow:
				self.hwnd = None
				respond("Foreground changed. Use desktop_windows and desktop_switch to reselect the intended window.")
			elif pending or not focus:
				respond("Focus is not stable yet. Use desktop_observe again.")
			else:
				self.task.stream.changed()
				observe()
			return False

		def typeNext(index):
			# Return to the NVDA event loop between characters so stop and focus changes take effect.
			checkTarget(lambda: sendCharacter(index), index)

		def sendCharacter(index):
			text = args["text"]
			end = index + 1
			if len(text) > 180 and self.wordDocument() and text[index] != "\n":
				end = index + len(text[index:index+8].split("\n", 1)[0])
			if not self.perform(name, {"text": text[index:end]}):
				return self.stop("The action could not be verified. Computer Use stopped.")
			typed(end - 1)

		def typed(index):
			text = args["text"]
			if index + 1 < len(text):
				delay = 220 if text[index] in " ,.;:!?" else 120
				return schedule(lambda: typeNext(index + 1), delay)
			self.tell(self.t("Text typed."))
			self.png = self.target = None
			afterInput(750)

		def execute():
			if name == "desktop_type":
				return typeNext(0)
			checkTarget(sendAction)

		def sendAction():
			if not self.perform(name, args):
				return self.stop("The action could not be verified. Computer Use stopped.")
			acted()

		def acted():
			self.png = self.target = None
			if name == "desktop_key":
				key = args["key"]
				command = tools.NVDA_KEYS.get(key, "")
				if key in tools.WINDOWS_KEYS or key == "Ctrl+N" or command.startswith(("activate", "showGui")):
					# A new application/dialog is expected. Observe it before any further input.
					self.hwnd = None
					return afterInput(1300)
			afterInput(700)

		def begin():
			if name in tools.MANAGEMENT:
				if name in ("desktop_launch", "desktop_switch"):
					return schedule(manage, 1050)
				return manage()
			if name == "desktop_observe":
				self.tell(self.t("Checking the window…"))
				return observe()
			if not self.target:
				return respond("Observe the target first using desktop_observe or desktop_switch.")
			checkTarget(prepareInput)

		def prepareInput():
			if name == "desktop_click":
				point = tools.clickPoint(self.png, self.crop, args)
				if capture.desktopPointOwner(*point) != self.hwnd:
					return respond("Point outside the active window. Use desktop_windows and desktop_switch first.")
			label = self.label(name, args)
			if not authorize(label):
				return
			if name == "desktop_type":
				self.tell(self.t("Typing…"))
			else:
				self.tell(label)
			schedule(execute, 1050)

		schedule(begin)
		while not done.wait(0.1):
			if self.cancel.is_set():
				raise RuntimeError("Cancelled")
		return reply[0]

	@staticmethod
	def identity(obj):
		return (str(obj.role), (obj.name or "")[:200], obj.windowHandle)

	def label(self, name, args):
		if name == "desktop_key":
			label = self.t("Press key") + " — " + args["key"]
			if args["key"] in ("Enter", "Space"):
				label += " — " + self.target[1]
			return label
		if name == "desktop_click":
			x, y = tools.clickPoint(self.png, self.crop, args)
			hit = api.getDesktopObject().objectFromPoint(x, y)
			if not hit or not winUser.isDescendantWindow(self.hwnd, hit.windowHandle) or _protectedBranch(hit, self.hwnd):
				return None
			self.hit = self.identity(hit)
			self.hitLink = self.isLink(hit)
			return (self.t("Click") + " — " + args["target"] + "\n" + self.t("Detected control")
				+ " — " + (self.hit[1] or self.t("Unnamed control")) + f" ({x}, {y})")
		if name == "desktop_type":
			return self.t("Type into") + " — " + self.target[1] + "\n" + args["text"]
		return "NVDA — " + self.t({"title": "Read window title", "focus": "Report focus",
			"status": "Read status bar"}[args["report"]])

	@staticmethod
	def isLink(obj):
		from controlTypes import Role
		return obj.role == getattr(Role, "LINK", None)

	def uncertain(self, name, args):
		app = getattr(getattr(self.focus, "appModule", None), "appName", "") or ""
		if name == "desktop_key" and args["key"] in tools.WORD_KEYS:
			return app.casefold() != "winword" or (args["key"] != "Ctrl+N" and not self.wordDocument())
		if name == "desktop_key" and args["key"] in ("Ctrl+L", "Ctrl+T", "Alt+Left", "Ctrl+K"):
			return not tools.browser(app)
		if name == "desktop_click":
			return not self.hit[1].strip()
		if name == "desktop_type":
			if self.wordDocument():
				return not self.editable()
			if "\n" in args["text"] or len(args["text"]) > 500:
				return True
			search = tools.browser(app) and tools.searchField(self.target[1], app)
			return not self.editable() or not tools.validInput(args["text"], search)
		if name == "desktop_key" and args["key"] in ("Enter", "Space"):
			if self.wordDocument():
				return not self.editable()
			label = self.target[1]
			if not label.strip():
				return True
			if args["key"] == "Enter" and self.editable():
				return not tools.searchField(label, app)
		return False

	def settingsState(self, app):
		# Report only the focused settings control, never the contents of an edit or document.
		if app.casefold() not in ("systemsettings", "nvda", "shellexperiencehost"):
			return ""
		from controlTypes import Role, State
		role = self.focus.role
		if role in (getattr(Role, "CHECKBOX", None), getattr(Role, "SWITCH", None),
				getattr(Role, "TOGGLEBUTTON", None), getattr(Role, "RADIOBUTTON", None)):
			checked = State.CHECKED in self.focus.states or getattr(State, "PRESSED", None) in self.focus.states
			return f" checked={checked}."
		if role in (getattr(Role, "SLIDER", None), getattr(Role, "SPINBUTTON", None)):
			value = str(getattr(self.focus, "value", "") or "")[:80]
			return f" Setting value: {value!r}."
		return ""

	def wordDocument(self):
		from controlTypes import State, Role
		obj = self.focus
		app = getattr(getattr(obj, "appModule", None), "appName", "") or ""
		if app.casefold() != "winword":
			return False
		return (obj.role == Role.DOCUMENT or (obj.role == Role.EDITABLETEXT and
			(State.MULTILINE in obj.states or getattr(obj, "windowClassName", "") == "_WwG")))

	def editable(self):
		from controlTypes import State, Role
		focus = api.getFocusObject()
		return ((focus.role == Role.EDITABLETEXT or State.EDITABLE in focus.states or self.wordDocument())
			and State.READONLY not in focus.states and getattr(State, "UNAVAILABLE", None) not in focus.states
			and self.safe())

	def perform(self, name, args):
		if not self.safe() or any(winUser.getAsyncKeyState(k) & 0x8000 for k in (1, 2, 16, 17, 18, 91, 92)):
			return False
		if name == "nvda_read":
			command = "globalCommands:GlobalCommands:" + tools.READ[args["report"]]
			return runAction({"kind": "nvda", "value": command}, "TouchWiz")
		if name == "desktop_click":
			current, crop, reason = capture.getDesktopObservation()
			click = capture.clickDesktopPoint
			if (reason or not current or crop != self.crop or not self.safe()
				or api.getFocusObject() is not self.focus or self.identity(api.getFocusObject()) != self.target):
				return False
			point = tools.clickPoint(self.png, crop, args)
			if not tools.unchanged(self.png, current, args):
				return False
			hit = api.getDesktopObject().objectFromPoint(*point)
			if not hit or self.identity(hit) != self.hit or not self.active() or not click(self.hwnd, crop, *point):
				return False
			self.tell(self.t("Click sent."))
		elif name == "desktop_type":
			if not self.editable():
				return False
			if args["text"] == "\n":
				if not self.wordDocument():
					return False
				from keyboardHandler import KeyboardInputGesture
				KeyboardInputGesture.fromName("enter").send()
			else:
				tools.typeText(args["text"])
		elif name == "desktop_key":
			if args["key"] in tools.NVDA_KEYS:
				command = "globalCommands:GlobalCommands:" + tools.NVDA_KEYS[args["key"]]
				return runAction({"kind": "nvda", "value": command}, "TouchWiz")
			from keyboardHandler import KeyboardInputGesture
			KeyboardInputGesture.fromName(tools.KEYS[args["key"]]).send()
		else:
			return False
		return True
