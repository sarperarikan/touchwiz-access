# This file is covered by the GNU General Public License version 2 or later.

import importlib.util
import unittest
import json
from http.client import HTTPConnection
from pathlib import Path
from threading import Event, Thread
from unittest.mock import Mock

SOURCE = Path(__file__).resolve().parents[1] / "globalPlugins/touchwizAccess/liveTransport.py"
spec = importlib.util.spec_from_file_location("liveTransport", SOURCE)
transport = importlib.util.module_from_spec(spec)
spec.loader.exec_module(transport)


class StreamTests(unittest.TestCase):
	def setUp(self):
		s = self.server = transport._Server(("127.0.0.1", 0), transport._Handler)
		s.host = "127.0.0.1:%d" % s.server_port
		s.origin = "http://" + s.host
		s.token = "test-session"
		s.closed, s.failed, s.offered, s.negotiated, s.ready = (Event() for _ in range(5))
		s.stop, s.hasFrame = Event(), Event()
		s.bridge = Mock()
		s.connect = Mock(return_value="answer")
		s.frame = Mock(side_effect=[b"image", None])
		self.headers = {"X-TouchWiz": s.token, "Sec-Fetch-Site": "same-origin", "Origin": s.origin}
		self.worker = Thread(target=s.serve_forever, args=(0.02,), daemon=True)
		self.worker.start()

	def tearDown(self):
		self.server.shutdown()
		self.worker.join()
		self.server.server_close()

	def request(self, path, body=None, **override):
		client = HTTPConnection(self.server.host, timeout=2)
		try:
			client.request("POST" if body is not None else "GET", path, body, self.headers | override)
			r = client.getresponse()
			return r.status, r.read()
		finally:
			client.close()

	def testRejectsForeignRequests(self):
		for headers in ({"X-TouchWiz": "wrong"}, {"Sec-Fetch-Site": "cross-site"},
						{"Origin": "https://example.com"}, {"Host": "example.com"}):
			self.assertEqual(self.request("/offer", "sdp", **headers)[0], 403)
		self.assertEqual(self.request("/frame")[0], 404)
		self.server.connect.assert_not_called()
		self.server.frame.assert_not_called()

	def testOfferOnceAndClearFrame(self):
		self.assertEqual(self.request("/offer", "sdp"), (200, b"answer"))
		self.assertEqual(self.request("/offer", "sdp")[0], 404)
		self.server.connect.assert_called_once_with("sdp")
		self.assertFalse(self.server.ready.is_set())
		self.assertEqual(self.request("/frame"), (200, b"image"))
		self.assertEqual(self.request("/ready", "")[0], 204)
		self.assertTrue(self.server.ready.is_set())
		self.assertEqual(self.request("/frame"), (204, b""))
		self.server.closed.set()
		self.assertEqual(self.request("/frame")[0], 403)

	def testNoCapturePermissionsOrCredentials(self):
		code, page = self.request("/")
		self.assertEqual(code, 200)
		for marker in (b"getUserMedia", b"getDisplayMedia", self.server.token.encode()):
			self.assertNotIn(marker, page)

	def testPreCancelled(self):
		stop = Event()
		stop.set()
		transport.run(None, None, Event(), stop, None)

	def testOrderedEventsAndLargeOutput(self):
		self.request("/offer", "sdp")
		events = [{"type": "error", "message": "retry"}, {"type": "session.started"}]
		for event in events:
			self.assertEqual(self.request("/receive", json.dumps(event))[0], 204)
		self.assertEqual([c.args[0] for c in self.server.bridge.receive.call_args_list], events)
		self.assertFalse(self.server.failed.is_set())
		out = [{"type": "input_image", "data": "A" * 61440}]
		self.server.bridge.drain.return_value = out
		status, data = self.request("/drain")
		self.assertEqual(status, 200)
		self.assertEqual(json.loads(data), out)

	def testNoFrameNoReady(self):
		self.request("/offer", "sdp")
		self.server.frame.side_effect = [None]
		self.assertEqual(self.request("/frame")[0], 204)
		self.assertNotEqual(self.request("/ready", "")[0], 204)
		self.assertFalse(self.server.ready.is_set())

	def testRejectInvalidEvents(self):
		self.assertEqual(self.request("/receive", "{}")[0], 404)
		self.request("/offer", "sdp")
		for data in ("[]", "null", "{"):
			self.assertEqual(self.request("/receive", data)[0], 400)
		for path, data in (("/receive", "{}"), ("/drain", None)):
			self.assertEqual(self.request(path, data, **{"X-TouchWiz": "bad"})[0], 403)
		self.server.stop.set()
		self.assertEqual(self.request("/receive", "{}")[0], 403)
		self.server.bridge.receive.assert_not_called()
		self.server.bridge.drain.assert_not_called()
