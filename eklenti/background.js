// Sekmelerin oynattığı akışları izler; istenince sayfayı Medya Atölyesi uygulamasına gönderir.
const api = globalThis.browser ?? chrome;
const APP = "http://127.0.0.1:47613/indir";
const EVERYWHERE = { origins: ["<all_urls>"] };
const WEB = { urls: ["http://*/*", "https://*/*"] };
const MANIFEST = /mpegurl|dash\+xml/i;
const MEDIA_URL = /\.(m3u8|mpd|mp4|webm|mov|m4v)$/i;
const SENT = { referer: "Referer", origin: "Origin", authorization: "Authorization" };

const requests = new Map(); // istek -> gönderilen başlıklar
const tabs = new Map();     // sekme -> yakalanan medya
// Tarayıcı arka planı boştayken kapatır; liste oturum deposundan geri gelir.
const ready = api.storage.session.get().then(saved => {
  for (const [id, media] of Object.entries(saved)) tabs.set(Number(id), media);
});

function setMedia(tabId, media) {
  tabs.set(tabId, media);
  api.storage.session.set({ [tabId]: media });
  const playing = media.some(m => m.type !== "sub_frame");
  api.action.setBadgeText({ tabId, text: playing ? "●" : "" }).catch(() => {}); // sekme kapanmış olabilir
}

api.webRequest.onSendHeaders.addListener(d => {
  const kept = {};
  for (const { name, value } of d.requestHeaders ?? []) {
    if (SENT[name.toLowerCase()]) kept[SENT[name.toLowerCase()]] = value;
  }
  requests.set(d.requestId, kept);
}, WEB, Object.values(api.webRequest.OnSendHeadersOptions)); // Chrome, Referer için "extraHeaders" da ister

api.webRequest.onResponseStarted.addListener(async d => {
  const headers = requests.get(d.requestId) ?? {};
  await ready;
  if (d.tabId < 0) return;
  if (d.type === "main_frame") return setMedia(d.tabId, []);
  const got = Object.fromEntries((d.responseHeaders ?? []).map(h => [h.name.toLowerCase(), h.value ?? ""]));
  const mime = got["content-type"] ?? "";
  const important = d.type === "sub_frame" || MANIFEST.test(mime);
  if (d.statusCode >= 400) return;
  if (!important && !/^video\//i.test(mime) && !MEDIA_URL.test(new URL(d.url).pathname)) return;
  const media = (tabs.get(d.tabId) ?? []).filter(m => m.url !== d.url);
  if (media.length >= 200 && !important) return; // parça parça inen akışlar listeyi şişirmesin
  const size = Number((got["content-range"] ?? "").split("/")[1] ?? got["content-length"]) || 0;
  setMedia(d.tabId, [...media, { url: d.url, type: d.type, mime, size, headers }]);
}, WEB, ["responseHeaders"]);

for (const event of [api.webRequest.onCompleted, api.webRequest.onErrorOccurred]) {
  event.addListener(d => requests.delete(d.requestId), WEB);
}

const pages = new Map(); // sekme -> adres; sayfa yenilenmeden başka videoya geçişi anlamak için
api.tabs.onUpdated.addListener(async (tabId, change) => {
  if (!change.url) return;
  await ready;
  const page = change.url.split("#")[0];
  if (pages.has(tabId) && pages.get(tabId) !== page) setMedia(tabId, []);
  pages.set(tabId, page);
});
api.tabs.onRemoved.addListener(tabId => {
  tabs.delete(tabId);
  pages.delete(tabId);
  api.storage.session.remove(String(tabId));
});

function notify(message) {
  return api.notifications.create({ type: "basic", iconUrl: "icon.png", title: "Medya Atölyesi", message });
}

async function send(tab) {
  await ready;
  if (!/^https?:/.test(tab.url ?? "")) return notify("Bu sayfadan video indirilemez.");
  const media = tabs.get(tab.id) ?? [];
  // Gizli sekmenin ve Firefox kapsayıcılarının çerezleri ayrı depodadır.
  const storeId = tab.cookieStoreId
    ?? (await api.cookies.getAllCookieStores()).find(s => s.tabIds.includes(tab.id))?.id;
  const cookies = new Map();
  for (const url of [tab.url, ...media.map(m => m.url)]) {
    for (const c of await api.cookies.getAll({ url, storeId })) {
      cookies.set([c.domain, c.path, c.name].join("|"), {
        name: c.name, value: c.value, domain: c.domain, path: c.path, secure: c.secure,
        expires: c.expirationDate ?? -1,
      });
    }
  }
  let status;
  try {
    ({ status } = await fetch(APP, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Medya-Atolyesi": "1" },
      body: JSON.stringify({
        url: tab.url, title: tab.title ?? "", user_agent: navigator.userAgent, media, cookies: [...cookies.values()],
      }),
    }));
  } catch {
    return notify("Medya Atölyesi açık değil. Uygulamayı açıp tekrar deneyin.");
  }
  return notify({
    200: "İndirme başladı. İlerlemeyi Medya Atölyesi'nde görebilirsiniz.",
    409: "Medya Atölyesi şu an başka bir video indiriyor.",
  }[status] ?? "Sayfa gönderilemedi.");
}

// Firefox'ta kullanıcı site iznini kapatmış olabilir; izin yalnızca tıklama anında istenebilir.
const onClick = tab => api.permissions.request(EVERYWHERE).then(granted => granted && send(tab));
api.action.onClicked.addListener(onClick);
api.contextMenus.onClicked.addListener((info, tab) => onClick(tab));
api.runtime.onInstalled.addListener(() => {
  api.contextMenus.create({ id: "indir", title: "Videoyu indir (Medya Atölyesi)", contexts: ["page", "frame", "video"] });
});
