# This file is covered by the GNU General Public License version 2 or later.
"""Isolated WebRTC sender for TouchWiz. No microphone, camera or playback."""

import ctypes as ct
import json
import os
import secrets
from contextlib import contextmanager
import subprocess
from ctypes import wintypes as wt
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep

_PAGE = r"""<!doctype html><meta charset="utf-8"><title>TouchWiz</title><script>
"use strict";
const token = location.hash.slice(1);
history.replaceState(null, "", "/");
const pc = new RTCPeerConnection(), canvas = document.createElement("canvas");
canvas.width = 1280; canvas.height = 720;
const ctx = canvas.getContext("2d", {alpha:false});
let channel, delivered = false, baseline = null, inbound = Promise.resolve();
let closed = false, audio, source, stream, ready = false, last = 0, changed = 0;
async function request(path, body) {
  const r = await fetch("/"+path, {method:body === undefined ? "GET" : "POST", body,
    headers:{"X-TouchWiz":token}, cache:"no-store", credentials:"omit", redirect:"error",
    signal:AbortSignal.timeout(["offer","receive"].includes(path) ? 50000 : 3500)});
  if (!r.ok) throw Error();
  return r;
}
function shutdown() {
  if (closed) return;
  closed = true;
  ctx.clearRect(0,0,canvas.width,canvas.height);
  pc.close();
  if (stream) stream.getTracks().forEach(t=>t.stop());
  if (audio) audio.close();
  request("failure","").catch(()=>{});
}
addEventListener("pagehide",shutdown);
async function drain() {
  if (closed || channel.readyState !== "open") return;
  if (channel.bufferedAmount < 65536) {
    for (const message of await (await request("drain")).json()) {
      const payload = JSON.stringify(message);
      const maxSize = pc.sctp?.maxMessageSize || 65536;
      if (new TextEncoder().encode(payload).length > maxSize) throw Error();
      channel.send(payload);
    }
  }
  setTimeout(()=>drain().catch(shutdown),100);
}
async function draw() {
  if (closed) return;
  const reply = await request("frame");
  const bitmap = reply.status === 204 ? null : await createImageBitmap(await reply.blob());
  if (closed) { bitmap?.close(); return; }
  if (!ready && bitmap && channel.readyState === "open" && baseline === null) {
    for (const row of (await sender.getStats()).values()) {
      if (row.type === "outbound-rtp" && row.kind === "video") {
        baseline = {bytes:row.bytesSent, frames:row.framesSent};
      }
    }
  }
  ctx.clearRect(0,0,canvas.width,canvas.height);
  if (bitmap) {
    const scale = Math.min(canvas.width/bitmap.width, canvas.height/bitmap.height);
    const w=bitmap.width*scale, h=bitmap.height*scale;
    ctx.drawImage(bitmap,(canvas.width-w)/2,(canvas.height-h)/2,w,h);
    bitmap.close();
    delivered = true;
  } else {
    baseline = null;
  }
  if (delivered) sender.track.requestFrame();
  if (pc.connectionState === "connected") {
    for (const row of (await sender.getStats()).values()) {
      if (row.type !== "outbound-rtp" || row.kind !== "video") continue;
      if (row.bytesSent > last) {
        last=row.bytesSent; changed=performance.now();
        if (!ready && bitmap && baseline && channel.readyState === "open"
            && row.bytesSent > baseline.bytes && row.framesSent > baseline.frames) {
          await request("ready",""); ready=true;
        }
      }
    }
  }
  if (pc.connectionState === "failed" || (ready && performance.now()-changed>10000)) throw Error();
  setTimeout(()=>draw().catch(shutdown),320);
}
let sender;
async function start() {
  audio = new AudioContext();
  const sink = audio.createMediaStreamDestination();
  source = audio.createConstantSource();
  source.offset.value=0; source.connect(sink); source.start();
  await audio.resume();
  pc.addTrack(sink.stream.getAudioTracks()[0],sink.stream);
  stream = canvas.captureStream(0);
  const v = pc.addTransceiver(stream.getVideoTracks()[0], {direction:"sendonly", streams:[stream]});
  sender = v.sender;
  const codecs = RTCRtpSender.getCapabilities("video").codecs.filter(c=>c.mimeType==="video/H264");
  if (!codecs.length) throw Error();
  v.setCodecPreferences(codecs);
  channel = pc.createDataChannel("oai-events");
  channel.onopen = ()=>drain().catch(shutdown);
  channel.onerror = shutdown;
  channel.onmessage = e => {
    // Forward events in wire order even when a previous tool takes time.
    inbound = inbound.then(async ()=>{
      if (!closed) await request("receive",e.data);
    }).catch(shutdown);
  };
  channel.onclose = ()=>inbound.finally(shutdown);
  await pc.setLocalDescription(await pc.createOffer());
  const sdp = await (await request("offer",pc.localDescription.sdp)).text();
  await pc.setRemoteDescription({type:"answer",sdp});
  if (v.currentDirection!=="sendonly") throw Error();
  await draw();
}
start().catch(shutdown);
</script>"""


def _edge():
	for key in ("ProgramFiles(x86)", "ProgramW6432", "ProgramFiles"):
		if root := os.environ.get(key):
			path = Path(root) / "Microsoft/Edge/Application/msedge.exe"
			if path.is_absolute() and path.is_file():
				return str(path)
	raise FileNotFoundError("Microsoft Edge")


class _Job:
	"""Closing this private Windows job kills only the temporary browser tree."""

	def __init__(self):
		kernel = ct.WinDLL("kernel32", use_last_error=True)
		kernel.CreateJobObjectW.argtypes = (ct.c_void_p, wt.LPCWSTR)
		kernel.CreateJobObjectW.restype = wt.HANDLE
		kernel.SetInformationJobObject.argtypes = (wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD)
		kernel.AssignProcessToJobObject.argtypes = (wt.HANDLE, wt.HANDLE)
		kernel.CloseHandle.argtypes = (wt.HANDLE,)
		self.kernel = kernel
		self.handle = kernel.CreateJobObjectW(None, None)
		if not self.handle:
			raise ct.WinError(ct.get_last_error())
		# JOBOBJECT_EXTENDED_LIMIT_INFORMATION, LimitFlags at offset 16.
		info = ct.create_string_buffer(112 if ct.sizeof(ct.c_void_p) == 4 else 144)
		ct.c_uint32.from_buffer(info, 16).value = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
		if not kernel.SetInformationJobObject(self.handle, 9, info, len(info)):
			error = ct.get_last_error()
			self.close()
			raise ct.WinError(error)

	def launch(self, args):
		# Edge can relaunch immediately. Attach its suspended bootstrap process
		# before any descendant can escape the job.
		import _winapi

		self.kernel.ResumeThread.argtypes = (wt.HANDLE,)
		self.kernel.ResumeThread.restype = wt.DWORD
		process, thread, _, _ = _winapi.CreateProcess(
			args[0], subprocess.list2cmdline(args), None, None, False,
			subprocess.CREATE_NO_WINDOW | 4, None, None, subprocess.STARTUPINFO(),
		)
		try:
			if not self.kernel.AssignProcessToJobObject(self.handle, process):
				raise ct.WinError(ct.get_last_error())
			if self.kernel.ResumeThread(thread) == 0xffffffff:
				raise ct.WinError(ct.get_last_error())
		except Exception:
			_winapi.TerminateProcess(process, 1)
			raise
		finally:
			self.kernel.CloseHandle(thread)
			self.kernel.CloseHandle(process)

	def close(self):
		self.kernel.TerminateJobObject.argtypes = (wt.HANDLE, wt.UINT)
		self.kernel.TerminateJobObject(self.handle, 1)
		self.kernel.CloseHandle(self.handle)


class _Handler(BaseHTTPRequestHandler):
	def log_message(self, *args):
		pass

	def _reply(self, status, data=b"", mime="text/plain"):
		# Windows can reset the socket if a rejected POST still has unread bytes.
		if self.command == "POST" and status in (403, 404):
			try:
				self.connection.settimeout(0.5)
				length = int(self.headers.get("Content-Length") or 0)
				if 0 < length <= 131072:
					self.rfile.read(length)
			except (ValueError, OSError):
				pass
		self.send_response(status)
		self.send_header("Content-Type", mime)
		self.send_header("Content-Length", str(len(data)))
		self.send_header("Cache-Control", "no-store")
		self.send_header("Permissions-Policy", "microphone=(), camera=(), display-capture=()")
		self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
		self.end_headers()
		self.wfile.write(data)

	def do_GET(self):
		self._handle(False)

	def do_POST(self):
		self._handle(True)

	def _handle(self, post):
		server = self.server
		origin = self.headers.get("Origin")
		if self.headers.get("Host") != server.host or server.closed.is_set() or server.stop.is_set():
			return self._reply(403)
		if not post and self.path == "/":
			return self._reply(200, _PAGE.encode(), "text/html; charset=utf-8")
		if (
			(post and origin != server.origin) or (origin and origin != server.origin)
			or self.headers.get("Sec-Fetch-Site") != "same-origin"
			or self.headers.get("X-TouchWiz") != server.token
		):
			return self._reply(403)
		if post and self.path == "/offer" and not server.offered.is_set():
			server.offered.set()
			length = int(self.headers.get("Content-Length") or 0)
			if not 1 <= length <= 131072:
				return self._reply(400)
			sdp = self.rfile.read(length).decode()
			answer = server.connect(sdp)
			if not answer or server.closed.is_set():
				return self._reply(503)
			server.negotiated.set()
			return self._reply(200, answer.encode(), "application/sdp")
		if post and self.path == "/failure":
			server.failed.set()
			return self._reply(204)
		if server.negotiated.is_set():
			if post and self.path == "/receive":
				try:
					size = int(self.headers.get("Content-Length") or 0)
					if not 0 < size <= 1024 * 1024:
						return self._reply(413)
					event = json.loads(self.rfile.read(size))
					if not isinstance(event, dict):
						return self._reply(400)
				except (ValueError, RecursionError):
					return self._reply(400)
				if not server.closed.is_set() and not server.stop.is_set():
					server.bridge.receive(event)
				return self._reply(204)
			if not post and self.path == "/drain":
				events = server.bridge.drain()
				data = json.dumps(events, ensure_ascii=False, allow_nan=False).encode()
				return self._reply(200, data, "application/json")
			if not post and self.path == "/frame":
				png = server.frame()
				server.lastFrame = monotonic()
				if not png or server.closed.is_set():
					return self._reply(204)
				server.hasFrame.set()
				return self._reply(200, png, "image/png")
			if post and self.path == "/ready" and server.hasFrame.is_set():
				server.ready.set()
				return self._reply(204)
		self._reply(404)


class _Server(ThreadingHTTPServer):
	def handle_error(self, request, address):
		self.failed.set()


@contextmanager
def _profile():
	# Windows can hold profile files open briefly while browser children exit.
	profile = TemporaryDirectory()
	try:
		yield profile.name
	finally:
		for attempt in range(10):
			try:
				profile.cleanup()
				break
			except OSError:
				if attempt == 9:
					raise
				sleep(0.15)


def run(connect, frame, ready, stop, bridge):
	"""Run until stopped. Callbacks execute on HTTP workers, never the GUI thread."""
	if stop.is_set():
		return
	with _Server(("127.0.0.1", 0), _Handler) as server, _profile() as profile:
		server.bridge, server.stop, server.hasFrame = bridge, stop, Event()
		server.host = "127.0.0.1:%s" % server.server_port
		server.origin = "http://" + server.host
		server.token = secrets.token_urlsafe(32)
		server.closed, server.failed, server.offered, server.negotiated = Event(), Event(), Event(), Event()
		server.connect, server.frame, server.ready = connect, frame, ready
		server.lastFrame = monotonic()
		args = [
			_edge(), "--headless=new", "--inprivate", "--no-first-run", "--no-default-browser-check",
			"--user-data-dir=" + profile, "--disable-extensions", "--disable-background-networking",
			"--disable-sync", "--disable-component-update", "--disable-default-apps",
			"--autoplay-policy=no-user-gesture-required", "--mute-audio", server.origin + "/#" + server.token,
		]
		job = _Job()
		worker = Thread(target=server.serve_forever, args=(0.1,), daemon=True)
		worker.start()
		try:
			job.launch(args)
			deadline = monotonic() + 60
			while not stop.wait(0.1):
				if server.failed.is_set():
					raise RuntimeError("WebRTC sender failed")
				if not ready.is_set() and monotonic() >= deadline:
					raise TimeoutError("WebRTC startup")
				if ready.is_set() and monotonic() - server.lastFrame > 8:
					raise RuntimeError("WebRTC frames stalled")
		finally:
			server.closed.set()
			job.close()
			server.shutdown()
			worker.join()
			sleep(0.15)
