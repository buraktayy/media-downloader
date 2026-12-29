"""İnternetsiz testler: python test_downloader.py"""
import functools
import http.server
import os
import re
import subprocess
import tempfile
import threading
import time
import unittest

import downloader as d
from capture import Browser, classify

PAGE = """<title>Gizli: Şarkı / Ağaç?</title><body><script>
document.cookie = 'izin=evet';
const v = src => { const e = document.createElement('video'); e.muted = e.autoplay = true; e.src = src;
                   document.body.append(e) };
v('/reklam' + '.mp4'); setTimeout(() => v('/asil' + '.mp4'), 300);
</script>"""


class Handler(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/sayfa":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(PAGE.encode())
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
