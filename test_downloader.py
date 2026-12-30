"""İnternetsiz testler: python test_downloader.py"""
import functools
import http.client
import http.server
import json
import os
import re
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

import downloader as d
from bridge import Bridge
from capture import Browser, classify

PAGE = """<title>Gizli: Şarkı / Ağaç?</title><body><script>
document.cookie = 'izin=evet';
const v = src => { const e = document.createElement('video'); e.muted = e.autoplay = true; e.src = src;
                   document.body.append(e) };
v('/reklam' + '.mp4'); setTimeout(() => v('/asil' + '.mp4'), 300);
</script>"""


LESSON = """<title>Ders 1</title><body><script>setTimeout(() => {
const f = document.createElement('iframe'); f.src = 'https://player.vimeo.com/video/1'; document.body.append(f) }, 200)
</script>"""


class Handler(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):
        if self.path in ("/sayfa", "/ders"):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write((PAGE if self.path == "/sayfa" else LESSON).encode())
        elif self.path == "/asil.mp4" and not ("/sayfa" in self.headers.get("Referer", "")
                                               and "izin=evet" in self.headers.get("Cookie", "")):
            self.send_error(403)
        else:
            super().do_GET()

    def log_message(self, *args):
        pass


def streams(path):
    err = subprocess.run([d.FFMPEG, "-i", path], capture_output=True).stderr.decode(errors="replace")
    size = re.search(r"Video:.*? (\d{2,})x(\d+)", err)
    return {"codec": re.findall(r"(?:Video|Audio): (\w+)", err), "size": size and (int(size[1]), int(size[2]))}


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.web = os.path.join(cls._tmp.name, "web")
        os.mkdir(cls.web)
        for name, seconds, size in (("reklam", 1, "1280x720"), ("asil", 5, "640x360")):
            subprocess.run([d.FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc=d={seconds}:s={size}:r=10",
                            "-f", "lavfi", "-i", f"sine=d={seconds}", "-pix_fmt", "yuv420p", "-movflags", "faststart",
                            os.path.join(cls.web, name + ".mp4")], check=True)
        handler = functools.partial(Handler, directory=cls.web)
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls._tmp.cleanup()

    def setUp(self):
        self.out = tempfile.mkdtemp(dir=self._tmp.name)

    def test_every_format(self):
        expected = {"MP4": "h264", "MKV": "h264", "WEBM": "vp9", "MP3": "mp3", "M4A": "aac", "WAV": "pcm_s16le"}
        for fmt, codec in expected.items():
            with self.subTest(fmt):
                [path] = d.download(self.base + "/reklam.mp4", fmt, "En iyi", self.out)
                self.assertTrue(path.endswith("." + fmt.lower()))
                self.assertEqual(streams(path)["codec"][0], codec)

    def test_same_name_is_not_overwritten(self):
        paths = [d.download(self.base + "/reklam.mp4", "MP4", "En iyi", self.out)[0] for _ in range(2)]
        self.assertEqual([os.path.basename(p) for p in paths], ["reklam.mp4", "reklam (2).mp4"])

    def test_cancel_leaves_nothing(self):
        with self.assertRaises(d.DownloadCancelled):
            d.download(self.base + "/reklam.mp4", "MP4", "En iyi", self.out, cancelled=lambda: True)
        self.assertEqual(os.listdir(self.out), [])

    def test_errors_are_explained(self):
        with self.assertRaises(Exception) as caught:
            d.download("asdf", "MP4", "En iyi", self.out)
        self.assertIn("geçerli bir bağlantı değil", d.friendly_error(caught.exception))
        self.assertIn("DRM", d.friendly_error("ERROR: This video is DRM protected"))
        self.assertIn("Tarayıcıda Aç", d.friendly_error("ERROR: [vimeo] 1: only works when logged-in. Use --cookies"))

    def test_classify(self):
        self.assertEqual(classify("https://a/x.m3u8?t=1", "text/plain"), "manifest")
        self.assertEqual(classify("https://a/x", "application/vnd.apple.mpegURL"), "manifest")
        self.assertEqual(classify("https://a/x", "video/mp4"), "file")
        self.assertIsNone(classify("https://a/1.ts", "video/mp2t"))
        self.assertIsNone(classify("https://a/1.m4s", "video/mp4"))
        self.assertIsNone(classify("blob:https://a/1", "video/mp4"))

    def test_master_playlist_wins_over_audio_and_ad(self):
        """Ses listesi asıl videoyla aynı uzunlukta: yine de önce ana liste seçilmeli."""
        web = lambda *p: os.path.join(self.web, *p)  # noqa: E731
        for name, stream in (("ses", ["-vn"]), ("goruntu", ["-an"])):
            subprocess.run([d.FFMPEG, "-y", "-v", "error", "-i", web("asil.mp4"), *stream, "-hls_playlist_type", "vod",
                            web(name + ".m3u8")], check=True)
        with open(web("ana.m3u8"), "w") as f:
            f.write('#EXTM3U\n#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",NAME="tr",DEFAULT=YES,URI="ses.m3u8"\n'
                    '#EXT-X-STREAM-INF:BANDWIDTH=500000,RESOLUTION=640x360,CODECS="avc1.64001e,mp4a.40.2",AUDIO="a"\ngoruntu.m3u8\n')
        media = [{"url": f"{self.base}/{n}", "manifest": n.endswith("m3u8"), "headers": {}, "size": size}
                 for n, size in (("reklam.mp4", 9999999), ("ana.m3u8", 100), ("ses.m3u8", 900), ("goruntu.m3u8", 800))]
        ranked = d.rank_media(media, [])
        self.assertTrue(ranked[0]["url"].endswith("ana.m3u8"), [m["url"] for m in ranked])
        [path] = d.download(ranked[0]["url"], "MP4", "En iyi", self.out)
        self.assertEqual(sorted(streams(path)["codec"]), ["aac", "h264"])

    def order(self, page_url, *media):
        page = {"url": page_url, "title": "Ders", "user_agent": "UA", "media": list(media)}
        with mock.patch.object(d, "rank_media", lambda media, cookies: media):
            return [s["url"] for s in d.sources(page, [])]

    def test_source_order(self):
        old, new = ({"url": f"https://player.vimeo.com/video/{i}", "embed": True, "headers": {}} for i in (1, 2))
        hls = {"url": "https://c/x.m3u8", "manifest": True, "headers": {}}
        mp4 = {"url": "https://c/x.mp4", "manifest": False, "headers": {}}
        course, udemy = "https://kurs.example/ders", "https://www.udemy.com/course/x/learn/lecture/1"
        self.assertEqual(self.order(course, old, new, mp4), [new["url"], old["url"], mp4["url"], course])
        self.assertEqual(self.order(course, old, hls), [hls["url"], old["url"], course])
        from_player = hls | {"headers": {"Referer": "https://player.vimeo.com/"}}
        promo = {"url": "https://www.youtube.com/embed/jNQXAC9IVRw", "embed": True, "headers": {}}
        self.assertEqual(self.order(course, old, promo, from_player), [old["url"], hls["url"], promo["url"], course])
        self.assertEqual(self.order(udemy, hls), [udemy, hls["url"]])

    def test_drm_stops_instead_of_saving_encrypted_parts(self):
        page = {"url": "https://kurs.example/ders", "title": "Ders", "user_agent": "UA", "cookies": [], "media": [
            {"url": f"https://c/{n}", "manifest": n == "x.mpd", "headers": {}, "size": 1} for n in ("x.mpd", "x.mp4")]}
        with mock.patch.object(d, "rank_media", lambda media, cookies: media), \
                mock.patch.object(d, "download", side_effect=Exception("This video is DRM protected")) as download:
            with self.assertRaisesRegex(Exception, "DRM"):
                d.download_captured(page, "MP4", "En iyi", self.out)
        self.assertEqual(download.call_count, 1)

    def test_embedded_player_is_captured_with_referer(self):
        browser = Browser(self.base + "/ders", os.path.join(self._tmp.name, "profil2"), ["--headless=new"])
        try:
            deadline = time.monotonic() + 15
            while not browser.has_media() and time.monotonic() < deadline:
                time.sleep(0.1)
            [embed] = browser.current_page()["media"]
        finally:
            browser.close()
        self.assertEqual(embed["url"], "https://player.vimeo.com/video/1")
        self.assertEqual(embed["headers"]["Referer"], self.base + "/")

    def test_extension_bridge(self):
        pages, accept = [], [True]
        server = Bridge(lambda page: pages.append(page) or accept[0], port=0)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def post(body, **headers):
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            connection.request("POST", "/indir", json.dumps(body), {"X-Medya-Atolyesi": "1"} | headers)
            status = connection.getresponse().status
            connection.close()
            return status

        item = {"type": "xmlhttprequest", "mime": "", "size": 5, "headers": {"Referer": "https://k/", "Cookie": "x"}}
        body = {"url": "https://k/ders", "title": "Ders", "user_agent": "UA", "cookies": [
            {"name": "a", "value": "b", "domain": ".k", "path": "/", "secure": True, "expires": -1}], "media": [
            item | {"url": "https://k/reklam", "type": "sub_frame"},
            item | {"url": "https://player.vimeo.com/video/1", "type": "sub_frame"},
            item | {"url": "https://c/x.m3u8"}, item | {"url": "https://c/1.ts"}]}
        self.assertEqual(post(body), 200)
        embed, manifest = pages[0]["media"]
        self.assertTrue(embed["embed"] and manifest["manifest"])
        self.assertEqual(manifest["headers"], {"User-Agent": "UA", "Referer": "https://k/"})
        d.cdp_cookie(pages[0]["cookies"][0])
        accept[0] = False
        self.assertEqual(post(body), 409)
        # Web siteleri özel başlığı gönderemez, sahte alan adıyla (DNS rebinding) da ulaşamaz.
        self.assertEqual(post(body, **{"X-Medya-Atolyesi": ""}), 403)
        self.assertEqual(post(body, Host="kotu.example"), 403)
        for bad in ({}, [], body | {"url": "file:///c:/x"}, body | {"title": "a\r\nCookie: x"}, body | {"media": [1]}):
            self.assertEqual(post(bad), 400, bad)
        self.assertEqual(len(pages), 2)

    def test_browser_capture(self):
        """JS ile yüklenen, Referer + çerez isteyen video: reklam değil asıl video inmeli."""
        browser = Browser(self.base + "/sayfa", os.path.join(self._tmp.name, "profil"),
                          ["--headless=new", "--autoplay-policy=no-user-gesture-required"])
        try:
            deadline = time.monotonic() + 15
            while not browser.has_media() and time.monotonic() < deadline:
                time.sleep(0.1)
            while len((page := browser.current_page())["media"]) < 2 and time.monotonic() < deadline:
                time.sleep(0.1)
            [path] = d.download_captured(page, "MP4", "En iyi", self.out)
        finally:
            browser.close()
        self.assertEqual(streams(path)["size"], (640, 360))
        self.assertTrue(os.path.basename(path).startswith("Gizli"), path)
        self.assertIn("Şarkı", path)


if __name__ == "__main__":
    unittest.main()
