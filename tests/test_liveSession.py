"""Simulated Live data channel events. No real API key, OS input, or desktop pixels."""
import importlib
import io
import json
from pathlib import Path
import sys
import threading
from types import ModuleType
import unittest
from unittest.mock import Mock, patch

from PIL import Image

pkg = ModuleType("twLiveSession")
pkg.__path__ = [str(Path(__file__).resolve().parents[1] / "globalPlugins/touchwizAccess")]
with patch.dict(sys.modules, {"twLiveSession": pkg}):
	mod = importlib.import_module("twLiveSession.liveSession")


class Tests(unittest.TestCase):
	def setUp(self):
		self.s = mod.Session("test-token", threading.Event())
		self.invoke = Mock(return_value=("ok", None))
		self.call = {"type":"function_call", "call_id":"a", "name":"desktop_observe", "arguments":"{}"}
		self.answer = {"type":"message", "role":"assistant", "content":[{"type":"output_text", "text":"Ready"}]}

	def deliver(self, item):
		for e in ({"type":"response.output_item.done", "item":item}, {"type":"response.completed"}):
			self.s.receive({"type":"response.event", "event":e})

	def testShareBeforePrompt(self):
		def serve(frame):
			self.assertEqual(self.s.drain(), [])
			self.s.receive({"type":"session.started"})
			self.assertEqual(self.s.drain(), [])
			self.s.ready.set()
			self.deliver(self.answer)
		self.s._serve = serve
		self.assertEqual("Ready", self.s.run("hello", Mock(), self.invoke, Mock()))
		self.assertTrue(self.s.stop.is_set())

	def testRoundTrip(self):
		buf = io.BytesIO()
		Image.new("RGB", (200, 100), "blue").save(buf, "PNG")
		self.invoke.return_value = "Current screenshot 200x100.", buf.getvalue()
		self.deliver(self.call)
		self.deliver(self.answer)
		self.assertEqual(self.s.drive("task", self.invoke, Mock()), "Ready")
		self.invoke.assert_called_once_with("desktop_observe", {})
		events = self.s.drain()
		self.assertEqual([e["type"] for e in events], ["response.item.create", "response.create"]*2)
		self.assertEqual(events[2]["item"]["call_id"], "a")
		self.assertEqual(events[2]["item"]["output"][1]["type"], "input_image")
		self.assertNotIn("test-token", json.dumps(events))

	def testLargeFrameCoordinates(self):
		img = Image.effect_noise((1600, 900), 100)
		buf = io.BytesIO()
		img.save(buf, format="PNG")
		url, size = mod.picture(buf.getvalue())
		self.assertLess(len(url), 55000)
		self.s.mapping = img.size, size
		click = {"name":"desktop_click", "arguments":json.dumps({"x":size[0]//2,"y":size[1]//2})}
		self.assertAlmostEqual(self.s.arguments(click)["x"], 800, delta=4)

	def testNoReplay(self):
		self.deliver(self.call)
		self.deliver(self.call)
		with self.assertRaises(mod.Failure):
			self.s.drive("task", self.invoke, Mock())
		self.invoke.assert_called_once()

	def testCancel(self):
		self.deliver(self.call)
		self.s.cancel.set()
		with self.assertRaises(mod.Failure):
			self.s.drive("task", self.invoke, Mock())
		self.assertEqual(self.s.drain(), [])
		self.invoke.assert_not_called()

	def testMissingKey(self):
		self.s.key = ""
		with self.assertRaisesRegex(mod.Failure, "API key"):
			self.s.run("task", Mock(), self.invoke, Mock())

	def testVideoSession(self):
		with patch.object(mod.http.client, "HTTPSConnection") as create:
			res = create.return_value.getresponse.return_value
			res.status = 201
			res.read.return_value = b'{"transport":{"sdp":"answer"}}'
			self.assertEqual(self.s.connect("offer"), "answer")
			args = create.return_value.request.call_args.args
			self.assertEqual(args[:2], ("POST", "/v1/live/sessions"))
			cfg = json.loads(args[2])["session"]
			self.assertEqual(cfg["model"], "gpt-live-1.2")
			self.assertFalse(cfg["delegation"]["responses"]["parallel_tool_calls"])
			self.assertEqual(self.s.key, "")

	def testAuthFailure(self):
		with patch.object(mod.http.client, "HTTPSConnection") as create:
			create.return_value.getresponse.return_value.status = 403
			with self.assertRaisesRegex(mod.Failure, "access"):
				self.s.connect("offer")

	def testDisconnected(self):
		self.s.receive({"type":"session.closed"})
		self.assertTrue(self.s.stop.is_set())
		self.assertEqual(self.s.drain(), [])
