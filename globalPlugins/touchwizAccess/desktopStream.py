# This file is covered by the GNU General Public License version 2 or later.
"""One opt-in, memory-only virtual desktop stream shared by GPT Live and Computer Use."""

from threading import Event
from time import monotonic

import api
import winUser
import wx

from . import analysisImage as capture


class DesktopStream:
	def __init__(self, task):
		self.task = task
		self.stop = Event()
		self.hasFrame = Event()
		self.latest = None
		self.lastAction = 0

	def close(self):
		self.stop.set()
		self.latest = None

	def running(self):
		return not self.stop.is_set() and not self.task.cancel.is_set()

	def _state(self):
		# Called only on NVDA's main thread. Never transmit our own approval dialogs.
		if (not self.running() or not self.task.active() or self.task.plugin._aiDialog
			or not capture.isDesktopSafe()):
			return None
		return api.getFocusObject(), winUser.getForegroundWindow(), capture.desktopBounds()

	def _guiState(self):
		done = Event()
		result = []

		def check():
			try:
				result.append(self._state())
			except Exception:
				pass
			finally:
				done.set()

		wx.CallAfter(check)
		return result[0] if done.wait(0.75) and result else None

	@staticmethod
	def _matches(before, after):
		return bool(before and after and before[0] is after[0] and before[1:] == after[1:])

	def frame(self):
		"""The browser requests the next frame. Do not queue old images if NVDA is busy."""
		if not self.running():
			return None
		started = monotonic()
		before = self._guiState()
		if not before:
			self.latest = None
			return None
		try:
			png = capture.captureDesktopPixels(before[2])
		except (ValueError, OSError, RuntimeError):
			self.latest = None
			return None
		if not self._matches(before, self._guiState()) or not self.running():
			self.latest = None
			return None
		if started <= self.lastAction:
			return None
		self.latest = (started, before, png)
		self.hasFrame.set()
		return png

	def changed(self):
		self.lastAction = monotonic()
		self.latest = None

	def observation(self):
		"""Read the newest verified stream frame on the GUI thread, never a stale target."""
		state = self._state()
		if not state:
			return None, None, "blocked"
		current = self.latest
		if current and current[0] > self.lastAction and monotonic() - current[0] < 0.4 and self._matches(current[1], state):
			return current[2], state[2], None
		return capture.getDesktopObservation()
