"""Chrome/Edge'i ayrı bir profille açar ve sayfaların oynattığı video akışlarını yakalar (DevTools Protocol)."""
import itertools
import json
import os
import queue
import subprocess
import threading
import time
from urllib.parse import urlsplit

from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

from downloader import known_site

PROFILE = os.path.join(os.environ["LOCALAPPDATA"], "MedyaAtolyesi", "tarayici")
MANIFEST_TYPES = ("mpegurl", "dash+xml")
SENT_HEADERS = ("Referer", "Origin", "Authorization")


def find_browser():
    roots = [os.environ.get(v, "") for v in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
    for exe in (r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe",
                r"BraveSoftware\Brave-Browser\Application\brave.exe"):
        for root in roots:
            if os.path.exists(path := os.path.join(root, exe)):
                return path
    raise RuntimeError("Chrome, Edge ya da Brave bulunamadı.")


def classify(url, mime):
    """'manifest', 'file' ya da video değilse / tek bir parçaysa None."""
    if not url.startswith("http"):
        return None
    path, mime = urlsplit(url).path.lower(), mime.lower()
    if path.endswith((".m3u8", ".mpd")) or any(t in mime for t in MANIFEST_TYPES):
        return "manifest"
    if path.endswith((".ts", ".m4s")) or "mp2t" in mime:
        return None
    if mime.startswith("video/") or path.endswith((".mp4", ".webm", ".mov", ".m4v")):
        return "file"
    return None


class Browser:
    def __init__(self, url, profile=PROFILE, extra_args=()):
        self.is_open = False
        self._ids = itertools.count(1)
        self._replies = {}
        self._pages = {}      # sekme oturumu -> {medya adresi: bilgi}
        self._roots = {}      # iframe/worker oturumu -> ait olduğu sekme oturumu
        self._paths = {}      # sekme oturumu -> adres (SPA içi geçişi anlamak için)
        self._requests = {}   # (oturum, istek) -> istek başlıkları
        self._start_url = url
        self._port_file = os.path.join(profile, "DevToolsActivePort")
        os.makedirs(profile, exist_ok=True)

        reused = self._connect()  # önceki oturumdan açık kalmış olabilir
        if not reused:
            subprocess.Popen([find_browser(), f"--user-data-dir={profile}", "--remote-debugging-port=0",
                              "--no-first-run", "--no-default-browser-check", *extra_args, "about:blank"])
            deadline = time.monotonic() + 20
            while not self._connect():
                if time.monotonic() > deadline:
                    raise RuntimeError("Tarayıcı başlatılamadı.")
                time.sleep(0.2)
        self.is_open = True
        threading.Thread(target=self._read, daemon=True).start()
        self.user_agent = self.call("Browser.getVersion")["userAgent"].replace("Headless", "")
        if reused:
            self._start_url = None
        self._send("Target.setAutoAttach", self._ATTACH)
        if reused:
            self.call("Target.createTarget", {"url": url})

    _ATTACH = {"autoAttach": True, "waitForDebuggerOnStart": True, "flatten": True}

    def _connect(self):
        try:
            with open(self._port_file) as f:
                port, path = f.read().split()
            self._ws = connect(f"ws://127.0.0.1:{port}{path}", max_size=None, open_timeout=3, proxy=None)
            return True
        except (OSError, ValueError, TimeoutError):
            return False

    def _send(self, method, params=None, session=None, reply=None):
        message = {"id": next(self._ids), "method": method, "params": params or {}}
        if session:
            message["sessionId"] = session
        if reply is not None:
            self._replies[message["id"]] = reply
        self._ws.send(json.dumps(message))

    def call(self, method, params=None, session=None):
        reply = queue.SimpleQueue()
        try:
            self._send(method, params, session, reply)
            data = reply.get(timeout=15)  # sayfa yüklenirken geç yanıt verebilir
        except (queue.Empty, ConnectionClosed):
            raise RuntimeError("Tarayıcı yanıt vermedi.") from None
        if "error" in data:
            raise RuntimeError(data["error"]["message"])
        return data["result"]

    def _read(self):
        try:
            for raw in self._ws:
                data = json.loads(raw)
                if "id" in data:
                    if reply := self._replies.pop(data["id"], None):
                        reply.put(data)
                else:
                    self._event(data["method"], data["params"], data.get("sessionId"))
        except ConnectionClosed:
            pass
        finally:
            self.is_open = False

    def _event(self, method, p, session):
        if method == "Target.attachedToTarget":
            child, kind = p["sessionId"], p["targetInfo"]["type"]
            if kind == "page":
                self._pages[child] = {}
                self._send("Page.enable", session=child)
            elif session:
                self._roots[child] = self._roots.get(session, session)
            self._send("Network.enable", session=child)
            self._send("Target.setAutoAttach", self._ATTACH, child)
            self._send("Runtime.runIfWaitingForDebugger", session=child)
            if kind == "page" and self._start_url:
                self._send("Page.navigate", {"url": self._start_url}, child)
                self._start_url = None
        elif method == "Target.detachedFromTarget":
            self._pages.pop(p["sessionId"], None)
            self._roots.pop(p["sessionId"], None)
        elif method == "Page.frameNavigated" and not p["frame"].get("parentId") and session in self._pages:
            self._pages[session] = {}
            self._paths[session] = urlsplit(p["frame"]["url"])[:4]
        elif method == "Page.navigatedWithinDocument" and session in self._pages:
            path = urlsplit(p["url"])[:4]
            if p.get("navigationType") != "fragment" and self._paths.get(session, path) != path:
                self._pages[session] = {}
            self._paths[session] = path
        elif method == "Network.requestWillBeSent":
            self._requests[session, p["requestId"]] = p["request"]["headers"]
            if p.get("type") == "Document":
                self._embed(p["request"], session)
        elif method in ("Network.loadingFinished", "Network.loadingFailed"):
            self._requests.pop((session, p["requestId"]), None)
        elif method == "Network.responseReceived":
            self._response(p, session)

    def _embed(self, request, session):
        """Sayfaya gömülü oynatıcı (iframe). Ana sayfanın kendi isteği frameNavigated ile zaten silinir."""
        media = self._pages.get(self._roots.get(session, session))
        if media is not None and known_site(request["url"]):
            headers = {k: v for k, v in request["headers"].items() if k == "Referer"}
            media.pop(request["url"], None)  # yeniden açılan ders en sona geçsin
            media[request["url"]] = {"url": request["url"], "embed": True,
                                     "headers": {"User-Agent": self.user_agent} | headers}

    def _response(self, p, session):
        response = p["response"]
        kind = classify(response["url"], response["mimeType"])
        media = self._pages.get(self._roots.get(session, session))
        if not kind or media is None or response["status"] >= 400:
            return
        sent = self._requests.get((session, p["requestId"]), {})
        headers = {"User-Agent": self.user_agent}
        headers.update({k: v for k, v in sent.items() if k in SENT_HEADERS})
        got = {k.lower(): v for k, v in response["headers"].items()}
        size = got.get("content-range", "").rpartition("/")[2] or got.get("content-length", "")
        media[response["url"]] = {"url": response["url"], "manifest": kind == "manifest", "headers": headers,
                                  "size": int(size) if size.isdigit() else 0}

    def has_media(self):
        return any(list(self._pages.values()))

    def current_page(self):
        """Kullanıcının baktığı sekme: adres, başlık, çerezler ve yakalanan medya."""
        found = None
        for session in reversed(list(self._pages)):
            try:
                value = self.call("Runtime.evaluate", {
                    "expression": "JSON.stringify([location.href, document.title, document.visibilityState])",
                }, session)["result"]["value"]
            except (RuntimeError, KeyError):
                continue
            url, title, visibility = json.loads(value)
            if url.startswith("http") and (found is None or visibility == "visible"):
                found = {"url": url, "title": title, "media": list(self._pages.get(session, {}).values())}
                if visibility == "visible":
                    break
        if not found:
            raise RuntimeError("Tarayıcıda açık bir sayfa bulunamadı.")
        return found | {"cookies": self.call("Storage.getCookies")["cookies"], "user_agent": self.user_agent}

    def close(self):
        try:
            self._send("Browser.close")
        except ConnectionClosed:
            pass
