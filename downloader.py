"""İndirme motoru: arayüzden bağımsız, yt-dlp + ffmpeg."""
import os
import re
import shutil
import ssl
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from http.cookiejar import Cookie
from urllib.parse import urlsplit

import certifi
import imageio_ffmpeg


def _trust_windows_certs():
    # Kaspersky gibi antivirüsler HTTPS'e kendi sertifikasını koyar; curl_cffi yalnızca certifi'ye bakar.
    path = os.path.join(tempfile.gettempdir(), "medya_atolyesi_ca.pem")
    with open(certifi.where(), encoding="utf-8") as f:
        pem = f.read()
    for der, encoding, trust in ssl.enum_certificates("ROOT"):
        if encoding == "x509_asn" and (trust is True or "1.3.6.1.5.5.7.3.1" in trust):
            pem += "\n" + ssl.DER_cert_to_PEM_cert(der)
    with open(path, "w", encoding="utf-8") as f:
        f.write(pem)
    os.environ.setdefault("CURL_CA_BUNDLE", path)


try:
    _trust_windows_certs()  # curl_cffi yolu import anında okuduğu için yt_dlp'den önce
except OSError:
    pass

import yt_dlp  # noqa: E402
from yt_dlp.cookies import YoutubeDLCookieJar  # noqa: E402
from yt_dlp.utils import DownloadCancelled, sanitize_filename  # noqa: E402

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
VIDEO_FORMATS = ["MP4", "MKV", "WEBM"]
AUDIO_FORMATS = ["MP3", "M4A", "WAV"]
QUALITIES = {"En iyi": None, "4K": 2160, "1440p": 1440, "1080p": 1080, "720p": 720, "480p": 480, "360p": 360}

ERRORS = [
    (r"drm", "Bu video DRM korumalı (Netflix, Disney+ vb.), indirilemez."),
    (r"log.?in|cookies|sign in|private|confirm your age|authenticat|members.only|HTTP Error 40[13]",
     "Site giriş ya da tarayıcı istiyor. 'Tarayıcıda Aç' ile deneyin."),
    (r"unsupported url|no video|unable to extract|no media|no formats",
     "Sayfada doğrudan video bulunamadı. 'Tarayıcıda Aç' ile deneyin."),
    (r"not a valid url", "Bu geçerli bir bağlantı değil."),
    (r"HTTP Error 404|unavailable|removed|does not exist", "Video kaldırılmış ya da erişilemiyor."),
    (r"getaddrinfo|resolve|timed out|connection", "Siteye ulaşılamadı. İnternetinizi ve bağlantıyı kontrol edin."),
    (r"no space left", "Diskte yer kalmadı."),
]


def friendly_error(error):
    text = re.sub(r"\x1b\[[0-9;]*m", "", str(error))
    for pattern, message in ERRORS:
        if re.search(pattern, text, re.I):
            return message
    return "Hata: " + (text.removeprefix("ERROR: ").strip() or type(error).__name__)[:140]


def build_options(fmt, quality):
    if fmt in AUDIO_FORMATS:
        return {
            "format": "ba/b[height<=720]/b",  # ayrı ses akışı yoksa boşuna 4K video indirme
            "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": fmt.lower(), "preferredquality": "320"}],
        }
    height = QUALITIES[quality]
    # "res" kısa kenara bakar, dikey videolarda da doğru çalışır; istenen kalite yoksa en yakını seçilir.
    sort = ["lang", f"res:{height}" if height else "res", "fps"]
    ext = fmt.lower()
    if ext == "mp4":
        sort += ["vcodec:h264", "acodec:aac"]  # aynı çözünürlükte her oynatıcının açtığı kodek
    # Yeniden kodlama yavaş ve kayıplı: yalnızca kapsayıcı değiştirmek yetiyorsa onu yap.
    remux = {"mp4": "mov>mp4/m4v>mp4/flv>mp4", "mkv": "mkv"}
    postprocessors = [{"key": "FFmpegVideoRemuxer", "preferedformat": remux[ext]}] if ext in remux else []
    postprocessors.append({"key": "FFmpegVideoConvertor", "preferedformat": ext})
    return {
        "format": "bv*[ext=webm]+ba[ext=webm]/b[ext=webm]/bv*+ba/b" if ext == "webm" else "bv*+ba/b",
        "format_sort": sort,
        # webm her kodeği taşımaz: önce mkv'de birleştir, gerekirse dönüştür
        "merge_output_format": "webm/mkv" if ext == "webm" else ext,
        "postprocessors": postprocessors,
    }


def move_unique(path, folder, title=None):
    """Dosyayı klasöre taşır; aynı isim varsa üzerine yazmaz, ' (2)' ekler."""
    stem, ext = os.path.splitext(os.path.basename(path))
    if title:
        stem = sanitize_filename(title).encode()[:150].decode(errors="ignore").strip(" .") or stem
    target, n = os.path.join(folder, stem + ext), 2
    while os.path.exists(target):
        target, n = os.path.join(folder, f"{stem} ({n}){ext}"), n + 1
    shutil.move(path, target)
    return target


class _Logger:
    def __init__(self, cancelled):
        self.cancelled = cancelled

    def debug(self, message):
        if self.cancelled():  # henüz ilerleme bilgisi gelmeyen aşamalarda da iptal edilebilsin
            raise DownloadCancelled()

    info = debug

    def warning(self, message):
        pass

    error = warning


def download(url, fmt, quality, folder, on_progress=lambda d: None, cancelled=lambda: False,
             cookies=(), headers=None, title=None, first_only=False):
    """İndirir ve oluşan dosyaların yollarını döndürür."""
    files = []

    def hook(d):
        if cancelled():
            raise DownloadCancelled()
        on_progress(d)

    # Yarım kalan parçalar masaüstüne düşmesin diye geçici klasöre inip bitince taşınır.
    with tempfile.TemporaryDirectory(prefix="medya_", ignore_cleanup_errors=True) as tmp:
        options = {
            "outtmpl": os.path.join(tmp, "%(title).150B.%(ext)s"),
            "windowsfilenames": True,
            "ffmpeg_location": FFMPEG,
            "logger": _Logger(cancelled),
            "noprogress": True,
            "noplaylist": True,
            "concurrent_fragment_downloads": 10,
            "compat_opts": {"no-certifi"},  # Windows sertifika deposu
            "js_runtimes": {"deno": {}, "node": {}},  # YouTube için gerekli
            "progress_hooks": [hook],
            "postprocessor_hooks": [hook],
            "post_hooks": [lambda path: files.append(move_unique(path, folder, title))],
            **build_options(fmt, quality),
        }
        if headers:
            options["http_headers"] = headers
        if first_only:
            options["playlist_items"] = "1"
        with yt_dlp.YoutubeDL(options) as ydl:
            for cookie in cookies:
                ydl.cookiejar.set_cookie(cookie)
            ydl.download([url])
    if not files:
        raise yt_dlp.utils.DownloadError("No video found")
    return files


def cdp_cookie(c):
    domain = c["domain"]
    return Cookie(0, c["name"], c["value"], None, False, domain, domain.startswith("."), domain.startswith("."),
                  c["path"], True, c["secure"], int(c["expires"]) if c["expires"] > 0 else None,
                  c["expires"] <= 0, None, None, {})


def manifest_duration(item, cookies):
    options = {"logger": _Logger(lambda: False), "compat_opts": {"no-certifi"}, "http_headers": item["headers"],
               "socket_timeout": 10}
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            for cookie in cookies:
                ydl.cookiejar.set_cookie(cookie)
            info = ydl.extract_info(item["url"], download=False, process=False)
            return info.get("duration") or float("inf")  # süresi olmayan liste canlı yayındır
    except yt_dlp.utils.YoutubeDLError:
        return 0


def file_duration(item, cookies):
    jar = YoutubeDLCookieJar()
    for cookie in cookies:
        jar.set_cookie(cookie)
    headers = "".join(f"{k}: {v}\r\n" for k, v in item["headers"].items())
    port = urlsplit(item["url"]).port  # ffmpeg adreste port varsa alan adını portuyla karşılaştırıyor
    suffix = f":{port}" if port else ""
    cookies = "".join(f"{c.name}={c.value}; path={c.path}; domain={c.domain}{suffix};\r\n"
                      for c in jar.get_cookies_for_url(item["url"]))
    try:
        out = subprocess.run([FFMPEG, "-headers", headers, "-cookies", cookies, "-i", item["url"]],
                             capture_output=True, timeout=10, stdin=subprocess.DEVNULL,
                             creationflags=subprocess.CREATE_NO_WINDOW).stderr
    except subprocess.TimeoutExpired:
        return 0
    m = re.search(rb"Duration: (\d+):(\d+):([\d.]+)", out)
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else 0


def rank_media(media, cookies):
    """Asıl videoyu öne alır: reklamlar kısadır; aynı videonun akışlarından ilk yüklenen liste ana listedir."""
    manifests = [m for m in media if m["manifest"]][:12]
    files = sorted((m for m in media if not m["manifest"]), key=lambda m: -m["size"])[:6]
    media = manifests + files
    if len(media) < 2:
        return media
    with ThreadPoolExecutor(6) as pool:
        durations = list(pool.map(
            lambda m: (manifest_duration if m["manifest"] else file_duration)(m, cookies), media))
    # Ses ve görüntü listelerinin süresi birkaç yüz ms oynar; en uzuna %5 yakın olanlar aynı videodur.
    longest = max(durations)
    order = sorted(range(len(media)), key=lambda i: -longest if durations[i] >= longest * 0.95 else -durations[i])
    return [media[i] for i in order]


def known_site(url):
    """yt-dlp'nin adıyla tanıdığı bir site ya da gömülü oynatıcı mı?"""
    return any(ie.ie_key() != "Generic" and ie.suitable(url) for ie in yt_dlp.extractor.list_extractor_classes())


def sources(page, cookies):
    """Sayfadaki videoyu indirmenin yolları, denenecek sırayla."""
    whole_page = {"url": page["url"], "headers": {"User-Agent": page["user_agent"]}, "first_only": True}
    known = known_site(page["url"])
    if known:
        yield whole_page
    media = rank_media([m for m in page["media"] if not m.get("embed")], cookies)
    players = {urlsplit(m["headers"].get("Referer", "")).netloc for m in media}
    has_manifest = bool(media) and media[0]["manifest"]
    media = [{"url": m["url"], "headers": m["headers"], "title": page["title"]} for m in media]
    # Eğitim siteleri dersi çoğunlukla gömülü Vimeo/YouTube ile oynatır; son açılan güncel derstir.
    embeds = [{"url": m["url"], "headers": m["headers"], "first_only": True}
              for m in reversed(page["media"]) if m.get("embed")]
    # Yakalanan akışı oynatan gömülü oynatıcı en doğru kaynaktır.
    yield from (e for e in embeds if urlsplit(e["url"]).netloc in players)
    embeds = [e for e in embeds if urlsplit(e["url"]).netloc not in players]
    # Oynatılan akış listesi kesin bilgidir; tek dosyalar ise reklam ya da parça olabilir.
    yield from media + embeds if has_manifest else embeds + media
    if not known:
        yield whole_page  # oynatılanı değil sayfadaki ilk videoyu bulur, o yüzden en son


def download_captured(page, fmt, quality, folder, on_progress=lambda d: None, cancelled=lambda: False):
    """Tarayıcıda açık olan sayfadaki videoyu indirir."""
    cookies = [cdp_cookie(c) for c in page["cookies"]]
    first_error = None
    for source in sources(page, cookies):
        try:
            return download(fmt=fmt, quality=quality, folder=folder, on_progress=on_progress, cancelled=cancelled,
                            cookies=cookies, **source)
        except DownloadCancelled:
            raise
        except Exception as error:
            if re.search(r"\bdrm\b", str(error), re.I):
                raise  # kalan kaynaklar aynı videonun şifreli parçaları
            first_error = first_error or error
    raise first_error
