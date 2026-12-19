# Copyright (C) 2026 AccessiMind Contributors
# This file is covered by the GNU General Public License version 2 or later.

"""Synthetic credentials only. Never call the real Windows credential store."""

import ctypes as ct
import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1] / "globalPlugins/touchwizAccess/apiKeyStore.py"
SPEC = importlib.util.spec_from_file_location("apiKeyStore", SOURCE)
store = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(store)


class CredentialTests(unittest.TestCase):
	def setUp(self):
		self.api = self.enterContext(patch.object(store, "_api")).return_value
		self.error = self.enterContext(patch.object(ct, "get_last_error", return_value=1168, create=True))

	def testMissing(self):
		self.api.CredReadW.return_value = False
		self.api.CredDeleteW.return_value = False
		self.assertEqual(store.load(), "")
		store.remove()
		store.remove()
		self.assertEqual(self.api.CredDeleteW.call_count, 2)

	def testSave(self):
		def write(pointer, flags):
			item = ct.cast(pointer, ct.POINTER(store._Credential)).contents
			self.assertEqual((item.TargetName, item.Type, item.Persist), (store._TARGET, 1, 2))
			self.assertEqual(ct.string_at(item.CredentialBlob, item.CredentialBlobSize), "fixture".encode("utf-16-le"))
			return True

		self.api.CredWriteW.side_effect = write
		store.save(" fixture ")
		self.api.CredWriteW.assert_called_once()

	def _read(self, data):
		buffer = ct.create_string_buffer(data)
		item = store._Credential(CredentialBlobSize=len(data), CredentialBlob=ct.addressof(buffer))

		def read(target, kind, flags, output):
			ct.cast(output, ct.POINTER(ct.POINTER(store._Credential)))[0] = ct.pointer(item)
			return True

		self.api.CredReadW.side_effect = read
		return buffer

	def testLoad(self):
		buffer = self._read("fixture".encode("utf-16-le"))
		self.assertEqual(store.load(), "fixture")
		self.assertFalse(any(buffer.raw))
		self.api.CredFree.assert_called_once()

	def testCorrupt(self):
		buffer = self._read(b"\x00\xd8")
		with self.assertRaises(OSError):
			store.load()
		self.assertFalse(any(buffer.raw))
		self.api.CredFree.assert_called_once()

	def testErrors(self):
		self.error.return_value = 5
		self.api.CredReadW.return_value = False
		self.api.CredWriteW.return_value = False
		self.api.CredDeleteW.return_value = False
		for call in (store.load, store.remove, lambda: store.save("fixture")):
			with self.assertRaises(OSError) as error:
				call()
			self.assertNotIn("fixture", str(error.exception))

	def testInvalid(self):
		for value in (" ", "a\nb", "x" * 1281, None):
			with self.assertRaises(ValueError):
				store.save(value)
		self.api.CredWriteW.assert_not_called()
