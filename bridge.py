"""Tarayıcı eklentisinden gelen indirme isteklerini dinler (yalnızca bu bilgisayar)."""
import http.server
import json
import threading

from capture import SENT_HEADERS, classify
from downloader import known_site

PORT = 47613


def _text(value):
    if not isinstance(value, str) or any(c in value for c in "\r\n\0"):
        raise ValueError("geçersiz metin")  # başlık ve çerez satırlarına ek satır sokulamasın
    return value


def _url(value):
    if not _text(value).startswith(("http://", "https://")):
        raise ValueError("geçersiz adres")
    return value


def parse_page(data):
    """Eklentinin gönderdiğini Browser.current_page() biçimine çevirir."""
    agent, media = _text(data["user_agent"]), []
    for m in data["media"]:
        url = _url(m["url"])
        headers = {"User-Agent": agent} | {k: _text(v) for k, v in m["headers"].items() if k in SENT_HEADERS}
        if m["type"] == "sub_frame":
            if known_site(url):
                media.append({"url": url, "embed": True, "headers": headers})
        elif kind := classify(url, _text(m["mime"])):
            media.append({"url": url, "manifest": kind == "manifest", "headers": headers, "size": int(m["size"])})
    cookies = [{**{k: _text(c[k]) for k in ("name", "value", "domain", "path")},
                "secure": bool(c["secure"]), "expires": float(c["expires"])} for c in data["cookies"]]
    return {"url": _url(data["url"]), "title": _text(data["title"]), "user_agent": agent,
            "media": media, "cookies": cookies}


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        # Özel başlık yüzünden bir web sitesi önce OPTIONS ile izin istemek zorunda; ona izin verilmiyor.
        if self.path != "/indir" or self.headers.get("X-Medya-Atolyesi") != "1" \
                or self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
            return self.reply(403)
        try:
            length = int(self.headers["Content-Length"])
            if not 0 < length < 5_000_000:
                raise ValueError("geçersiz boyut")
            page = parse_page(json.loads(self.rfile.read(length)))
        except (KeyError, TypeError, ValueError, AttributeError):
            return self.reply(400)
        self.reply(200 if self.server.on_page(page) else 409)

    def reply(self, status):
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


class Bridge(http.server.ThreadingHTTPServer):
    allow_reuse_address = False  # Windows'ta True, portu ikinci bir programın da açmasına izin verir
    daemon_threads = True

    def __init__(self, on_page, port=PORT):
        """on_page(sayfa): istek kabul edildiyse True, uygulama meşgulse False döndürür."""
        super().__init__(("127.0.0.1", port), _Handler)
        self.on_page = on_page
        threading.Thread(target=self.serve_forever, daemon=True).start()
