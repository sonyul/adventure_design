// 뉴스 봐 - 서비스 워커 (간단 버전)
// - 앱 껍데기(HTML·CSS·JS·아이콘)는 설치할 때 미리 보관 → 인터넷이 없어도 앱이 열림
// - 우리 사이트 파일(데이터 sample/edition.json 포함)은 "네트워크 먼저, 실패하면 보관본"
// - Firebase SDK(gstatic, 버전 고정 주소라 내용이 안 바뀜)는 "보관본 먼저"
// - Firestore 요청(firestore.googleapis.com 등)은 건드리지 않음 → 항상 네트워크
// - 웹 푸시: push 이벤트 → 알림 띄우기, 알림 누름 → 그 기사 화면(#/article/…) 열기 (FR-04-2·04-3)
// 파일을 고치고 배포할 때는 아래 VERSION 숫자를 올려 주세요(옛 보관본 정리).

const VERSION = "newsbwa-v21"; // v21 (2026-12-07): 소개 화면을 하루 시간 흐름 시안으로 / v20 (2026-12-07): 페이지 이동은 늘 새로 확인, 새 칸 없어도 안 멈춤 / v19 (2026-12-07): 소개 화면(알림 말풍선) + 설정 "처음부터 다시 시작" / v17 (2026-12-07): 설정 앱 버전 1.2.0 / v16 (2026-12-07): 가벼운 움직임(화면 넘김·카드 떠오름·불러오는 중 반짝임) / v15 (2026-12-07): M25 문구 "새로 고른 분야의 뉴스는" / v14 (2026-12-07): 목록 카드 되돌림(꽉 찬 목록) / v13 (2026-12-07): 디자인 다듬기(목록 카드·작은 안내 띠·빈 화면 그림) / v12 (2026-11-27): 날씨 띠 키우기(이름표·두 줄·기사 제목 줄) / v11 (2026-11-27): PC·안드로이드 브라우저 탭에서도 알림 배너·스위치(M26) / v10 (2026-11-27): 다중 사용자(settings/{uid}, 내 분야로 탭 거르기, 빈 탭 안내 M25) / v9 (2026-11-19): S02 날씨 띠·S06 오늘의 날씨, 주의 뱃지 / v8 (2026-11-16): 분야 저장 실패 원인 표시 / v7 (2026-11-16): S01 분야 선택·S04 설정(알림 켜기/끄기) 추가 / v6 (2026-11-16): 알림 제목 = 한 줄 기사, 내용 비움 / v3 (2026-11-12): 웹 푸시 알림 받기(push·notificationclick) / v2: 회차 쌓아 보기 + S05
const SHELL = [
  "./",
  "index.html",
  "css/app.css",
  "js/app.js",
  "js/data.js",
  "js/history.js",
  "js/push.js",
  "js/categories.js",
  "js/settings-ui.js",
  "js/push-config.js",
  "js/firebase-config.js",
  "manifest.webmanifest",
  "icons/icon-192.png",
  "icons/icon-512.png",
  "icons/apple-touch-icon.png"
];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(VERSION).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== VERSION).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);

  if (url.origin === self.location.origin) {
    // 네트워크 먼저 → 성공하면 보관본 갱신, 실패하면 보관본 (페이지 이동이면 index.html)
    // 페이지 이동(index.html)은 휴대폰 보관 기간과 상관없이 늘 서버에 새로 확인 (2026-12-07: 옛 화면 + 새 코드가 섞여 멈춘 일)
    const net = req.mode === "navigate" ? fetch(req.url, { cache: "no-cache", credentials: "same-origin" }) : fetch(req);
    e.respondWith(
      net
        .then((res) => {
          if (res.ok) { const copy = res.clone(); caches.open(VERSION).then((c) => c.put(req, copy)); }
          return res;
        })
        .catch(() =>
          caches.match(req, { ignoreSearch: true }).then((hit) =>
            hit || (req.mode === "navigate" ? caches.match("index.html") : Response.error())
          )
        )
    );
    return;
  }

  if (url.hostname === "www.gstatic.com" && url.pathname.startsWith("/firebasejs/")) {
    e.respondWith(
      caches.match(req).then((hit) => hit || fetch(req).then((res) => {
        if (res.ok) { const copy = res.clone(); caches.open(VERSION).then((c) => c.put(req, copy)); }
        return res;
      }))
    );
  }
  // 그 밖(Firestore·로그인 요청 등)은 그대로 통과
});

// ================= 웹 푸시 (FR-04-2·04-3, 2026-11-12) =================
// 보내는 내용(07 API명세서 2-7): {"title":"<한 줄>","body":""(비움),"url":"/#/article/<articleId>"}
// 아이폰은 받은 푸시마다 반드시 알림을 띄워야 하므로(안 띄우면 구독이 끊길 수 있음)
// 내용이 이상해도 기본 문구로 꼭 showNotification 을 부름.
const PUSH_DEFAULT = { title: "뉴스 봐", body: "새 뉴스가 도착했어요", url: "./" };

// 우리 사이트 주소만 허락 (다른 사이트로 보내는 알림 차단). 상대 주소는 앱 주소 기준.
function safeAppUrl(u) {
  try {
    const x = new URL(String(u || "./"), self.registration.scope);
    return x.origin === self.location.origin ? x.href : self.registration.scope;
  } catch (e) {
    return self.registration.scope;
  }
}

// JSON 이 아니면 받은 글자를 그대로 body 로. 필드가 빠지면 기본값.
function readPush(data) {
  const p = Object.assign({}, PUSH_DEFAULT);
  if (!data) return p;
  let text = "";
  try { text = data.text(); } catch (e) { return p; }
  let j = null;
  try { j = JSON.parse(text); } catch (e) { j = null; }
  if (j && typeof j === "object") {
    if (typeof j.title === "string" && j.title.trim()) p.title = j.title.trim();
    if (typeof j.body === "string") p.body = j.body.trim(); // 빈 내용 허용 (제목에 한 줄이 있음)
    if (typeof j.url === "string" && j.url.trim()) p.url = j.url.trim();
    else if (typeof j.articleId === "string" && j.articleId) p.url = "./#/article/" + encodeURIComponent(j.articleId);
  } else if (typeof j === "string" && j.trim()) {
    p.body = j.trim();
  } else if (text && text.trim()) {
    p.body = text.trim();
  }
  return p;
}

self.addEventListener("push", (e) => {
  let p = PUSH_DEFAULT;
  try { p = readPush(e.data); } catch (err) { p = PUSH_DEFAULT; }
  const url = safeAppUrl(p.url);
  e.waitUntil(
    self.registration.showNotification(p.title, {
      body: p.body,
      icon: "icons/icon-192.png",
      badge: "icons/icon-192.png",
      tag: "newsbwa", // 한 번에 알림 1개 (FR-04-2) - 새 알림이 옛 알림을 바꿔 씀
      renotify: true,
      data: { url }
    }).catch(() => self.registration.showNotification(PUSH_DEFAULT.title, { body: p.body || PUSH_DEFAULT.body, data: { url } }))
  );
});

// 알림 누름 → 이미 열린 앱 창이 있으면 그 창을 그 기사 주소로 옮기고 앞으로, 없으면 새로 열기
self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const url = safeAppUrl(e.notification.data && e.notification.data.url);
  e.waitUntil((async () => {
    const wins = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    const mine = wins.filter((c) => { try { return new URL(c.url).origin === self.location.origin; } catch (x) { return false; } });
    for (const c of mine) {
      let w = c;
      try { w = (await c.focus()) || c; } catch (x) { continue; } // 앞으로 못 가져오면 다음 창
      if (w.url === url) return;
      // 1순위: 창 주소 옮기기(navigate). 안 되면(서비스 워커가 조종하지 않는 창 등) 2순위: 앱에 주소를 전달(app.js 가 받아 이동)
      try {
        if (typeof w.navigate === "function" && (await w.navigate(url))) return;
      } catch (x) { /* 아래로 */ }
      try { w.postMessage({ type: "newsbwa:open", url }); return; } catch (x) { /* 다음 창 */ }
    }
    if (self.clients.openWindow) await self.clients.openWindow(url);
  })());
});
