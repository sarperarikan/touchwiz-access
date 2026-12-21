# Copyright (C) 2026 AccessiMind Contributors
# This file is covered by the GNU General Public License version 2 or later.

"""Exercise Gemma 4 image description without starting Ollama or downloading models."""

import base64
import importlib.util
import io
import json
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

SOURCE = Path(__file__).resolve().parents[1] / "globalPlugins" / "touchwizAccess" / "windowsAI.py"
SPEC = importlib.util.spec_from_file_location("touchwizWindowsAI", SOURCE)
assert SPEC is not None and SPEC.loader is not None
mod = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mod)

MODEL = "gemma4:e2b"
with io.BytesIO() as buffer:
	Image.new("RGB", (64, 32), "navy").save(buffer, "PNG")
	PNG = buffer.getvalue()


class GemmaDescriptionTests(unittest.TestCase):
	def setUp(self):
		self.status = Mock()
		self.pending = []
		self.bridge = mod.WindowsAIAnalysis(self.status, lambda callback, *args: self.pending.append((callback, args)))
		self.calls = []
		self.responses = {
			"/api/tags": [{"models": [{"name": MODEL, "model": MODEL}]}],
			"/api/show": [{"capabilities": ["completion", "vision"]}],
			"/api/chat": [
				{"message": {"content": "Lacivert"}, "done": False},
				{"message": {"content": " dikdörtgen"}, "done": False},
				{"message": {"content": ""}, "done": True, "done_reason": "stop"},
			],
		}
		self.enterContext(patch.object(mod, "_requestJson", self.request))

	def request(self, path, payload, active):
		self.calls.append((path, payload))
		for item in self.responses[path]:
			if isinstance(item, Exception):
				raise item
			yield item

	def start(self, command="describe", image=PNG, language="tr", context=None):
		# Run the worker deterministically but keep NVDA's queued delivery separate.
		with patch.object(mod, "Thread") as thread:
			self.bridge.start(command, image, language=language, context=context)
			thread.return_value.start.assert_called_once()
			worker = thread.call_args.kwargs
			worker["target"](*worker["args"])

	def deliver(self):
		while self.pending:
			callback, args = self.pending.pop(0)
			callback(*args)

	def test_installed_vision_model_receives_only_one_image_and_streams_turkish(self):
		self.start()
		self.assertEqual([path for path, _ in self.calls], ["/api/tags", "/api/show", "/api/chat"])
		self.assertIsNone(self.calls[0][1])
		self.assertEqual(self.calls[1][1]["model"], MODEL)
		chat = self.calls[-1][1]
		self.assertEqual(chat["model"], MODEL)
		self.assertTrue(chat["stream"])
		messages = chat["messages"]
		self.assertIn("Turkish", " ".join(m["content"] for m in messages))
		self.assertEqual(messages[-1]["role"], "user")
		self.assertEqual(messages[-1]["images"], [base64.b64encode(PNG).decode("ascii")])
		self.status.assert_not_called()
		self.deliver()
		self.status.assert_called_with("ok", "Lacivert dikdörtgen")

	def setMissing(self):
		self.responses["/api/tags"] = [{"models": [{"name": "gemma4:latest"}]}]
		self.responses["/api/pull"] = [
			{"status": "pulling manifest"},
			{"status": "pulling layer", "digest": "sha256:123", "total": 1000, "completed": 500},
			{"status": "pulling layer", "digest": "sha256:123", "total": 1000, "completed": 1000},
			{"status": "success"},
		]

	def test_missing_model_download_precedes_description_and_reports_progress(self):
		self.setMissing()
		self.start()
		self.assertEqual([path for path, _ in self.calls], ["/api/tags", "/api/pull", "/api/show", "/api/chat"])
		pull = self.calls[1][1]
		self.assertEqual(pull["model"], MODEL)
		self.assertTrue(pull["stream"])
		self.assertNotIn(base64.b64encode(PNG).decode("ascii"), json.dumps(self.calls[:-1]))
		self.deliver()
		statuses = [call.args[0] for call in self.status.call_args_list]
		percentages = [call.args[1] for call in self.status.call_args_list if call.args[0] == "downloadProgress"]
		self.assertIsNone(percentages[0])
		self.assertIn(50, percentages)
		self.assertEqual(percentages[-1], 100)
		self.assertNotIn(100, percentages[:-1])
		self.status.assert_any_call("describeProgress", 0)
		self.assertLess(statuses.index("downloadProgress"), statuses.index("describeProgress"))
		self.status.assert_called_with("ok", "Lacivert dikdörtgen")

	def test_prepare_missing_model_never_sends_a_chat_or_an_image(self):
		self.setMissing()
		self.start("prepare", None)
		self.assertEqual([path for path, _ in self.calls], ["/api/tags", "/api/pull", "/api/show"])
		self.assertNotIn("images", json.dumps(self.calls))
		self.deliver()
		self.status.assert_called_with("ready", None)

	def test_prepare_installed_model_only_checks_capabilities(self):
		self.start("prepare", None)
		self.assertEqual([path for path, _ in self.calls], ["/api/tags", "/api/show"])
		self.deliver()
		self.status.assert_called_with("ready", None)

	def test_no_vision_capability_never_sends_image(self):
		self.responses["/api/show"] = [{"capabilities": ["completion"]}]
		self.start()
		self.assertEqual([path for path, _ in self.calls], ["/api/tags", "/api/show"])
		self.deliver()
		self.status.assert_called_with("modelError", None)

	def test_failed_download_does_not_send_image(self):
		self.setMissing()
		self.responses["/api/pull"] = [OSError("disconnected")]
		self.start()
		self.assertEqual([path for path, _ in self.calls], ["/api/tags", "/api/pull"])
		self.deliver()
		self.status.assert_called_with("downloadError", None)

	def test_timeout_does_not_announce_partial_text(self):
		self.responses["/api/chat"] = [{"message": {"content": "Partial"}, "done": False}, TimeoutError()]
		self.start(language="en")
		self.assertIn("English", " ".join(m["content"] for m in self.calls[-1][1]["messages"]))
		self.deliver()
		self.status.assert_called_with("timeout", None)
		self.assertNotIn("Partial", str(self.status.call_args_list))

	def test_close_discards_queued_progress_and_result_even_after_restart(self):
		self.setMissing()
		self.start()
		self.assertTrue(self.pending)
		self.bridge.close()
		self.responses["/api/tags"] = [{"models": [{"name": MODEL}]}]
		self.start("prepare", None)
		self.deliver()
		self.status.assert_called_once_with("ready", None)

	def test_worker_start_failure_allows_retry_and_busy_blocks_duplicate(self):
		with patch.object(mod, "Thread") as thread:
			thread.return_value.start.side_effect = RuntimeError
			self.assertEqual(self.bridge.start("describe", PNG), "error")
			thread.return_value.start.side_effect = None
			self.assertEqual(self.bridge.start("describe", PNG), "describing")
			self.assertEqual(self.bridge.start("prepare"), "busy")
			self.assertEqual(thread.call_count, 2)

	def test_invalid_requests_never_start_a_worker(self):
		with patch.object(mod, "Thread") as thread:
			self.assertEqual(self.bridge.start("prepare", PNG), "error")
			self.assertEqual(self.bridge.start("describe", b"invalid"), "invalidImage")
			self.assertEqual(self.bridge.start("describe", PNG + bytes(8 * 1024 * 1024)), "invalidImage")
			thread.assert_not_called()

	def test_close_during_model_check_prevents_image_upload(self):
		def cancelBeforeChat():
			self.bridge.close()
			yield {"capabilities": ["completion", "vision"]}

		self.responses["/api/show"] = cancelBeforeChat()
		self.start()
		self.deliver()
		self.assertEqual([path for path, _ in self.calls], ["/api/tags", "/api/show"])
		self.status.assert_not_called()

	def test_empty_response_does_not_report_success(self):
		self.responses["/api/chat"] = [{"message": {"content": "  "}, "done": True, "done_reason": "stop"}]
		self.start()
		self.deliver()
		self.status.assert_called_with("error", None)

	def test_remote_alias_with_vision_must_not_receive_image(self):
		for key in ("remote_host", "remote_model"):
			with self.subTest(key=key):
				self.calls.clear()
				self.responses["/api/show"] = [{"capabilities": ["vision"], key: "remote"}]
				self.start()
				self.deliver()
				self.assertEqual([path for path, _ in self.calls], ["/api/tags", "/api/show"])
				self.status.assert_called_with("modelError", None)

	def test_incomplete_pull_cannot_announce_success_or_upload_image(self):
		self.setMissing()
		self.responses["/api/pull"].pop()
		self.start()
		self.deliver()
		self.assertEqual([path for path, _ in self.calls], ["/api/tags", "/api/pull"])
		self.assertNotIn(("downloadProgress", 100), [call.args for call in self.status.call_args_list])
		self.status.assert_called_with("downloadError", None)

	def test_truncated_stream_does_not_announce_partial_text(self):
		self.responses["/api/chat"].pop()
		self.start()
		self.deliver()
		self.status.assert_called_with("error", None)
		self.assertNotIn("Lacivert", str(self.status.call_args_list))

	def test_preserve_verified_icon_label_when_model_omits_it(self):
		self.start(context={"kind": "desktop icon", "label": "Example App"})
		self.deliver()
		self.status.assert_called_with("ok", "Example App. Lacivert dikdörtgen")

	def test_no_duplicate_label(self):
		self.start(context={"kind": "button", "label": "lacivert"})
		self.deliver()
		self.status.assert_called_with("ok", "Lacivert dikdörtgen")

	def test_no_percentage_completion_on_cutoff(self):
		self.responses["/api/chat"][-1]["done_reason"] = "length"
		self.start()
		self.deliver()
		self.status.assert_called_with("error", None)
