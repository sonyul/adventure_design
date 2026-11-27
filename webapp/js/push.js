// 뉴스 봐 - 웹 푸시 알림 받기 (S02 위 알림 배너 + 앱을 열 때 구독 확인)
// 근거: docs/design/04_화면설계서.md S02 3번 요소·M8·M11·M12·SYS-1·SYS-5
//       03_기능명세서.md FR-04-1 / 06_데이터모델_ERD.md 3-9 D8 / 09_보안_개인정보.md 3-4 validPushSub
//
// 배너 상태 (한 번에 1개만, 탭 아래):
//   ios         사파리 탭으로 열림(홈 화면 앱 아님)            → M11 + "공유 버튼 → 홈 화면에 추가"
//   unsupported 웹 푸시 미지원(iOS 16.4 미만 등)                → M12
//   ask         아직 묻지 않음(permission default)             → M8 + [알림 받기]
//   denied      거절함                                         → M8 + 아이폰: "설정 앱 › 알림 › 뉴스 봐에서 켜 주세요"
//                                                                    그 밖: M26 "주소창 왼쪽 자물쇠 › 알림 › 허용으로 바꿔 주세요"
//   (없음)      이미 허락함                                     → 배너 숨김
//   (2026-11-27 공개 전환) ask·denied 는 아이폰 홈 화면 앱뿐 아니라 웹 푸시를 지원하는 PC·안드로이드 브라우저 탭에서도 보임
//   (평가자가 PC·안드로이드 크롬 탭으로 열어도 알림을 켤 수 있게). 아이폰 사파리 탭은 그대로 ios(홈 화면 추가 안내)
// 배너는 × 로 닫을 수 있고, 닫은 상태 이름을 localStorage 에 기억(상태가 바뀌면 다시 보임).
// 미리보기용: 주소에 ?banner=ask|ios|denied|unsupported 를 붙이면 그 상태를 강제로 보여줌(실제 허락·저장 없음).
//
// (2026-11-16 사용자 결정) S04 설정 "알림" 켜기/끄기 스위치:
//   끄기 → 지금 구독을 unsubscribe() + localStorage K_OFF="1" ("사용자가 끔"). Firestore 는 쓰지 않음
//          (스크립트가 다음 발송 때 404/410 을 받아 pushSubs 문서를 스스로 지움, 06 3-9)
//   K_OFF 가 있는 동안: S02 배너 안 보임, 앱을 열 때 구독 확인(syncPush)도 다시 구독·저장하지 않음
//   켜기 → K_OFF 지우고 배너 [알림 받기]와 같은 허락·구독·저장 (스위치 누름 = 사용자 동작)

import { mode, savePushSub } from "./data.js";
import { VAPID_PUBLIC_KEY } from "./push-config.js";

const K_SAVED = "newsbwa.push.saved.v1"; // 이 기기에서 pushSubs 에 저장한 적 있는지 { endpoint, at }
const K_CLOSED = "newsbwa.push.bannerClosed.v1"; // × 로 닫은 배너 상태 이름
const K_OFF = "newsbwa.pushOff.v1"; // S04 스위치로 사용자가 알림을 끔 ("1")
const STATES = ["ask", "ios", "denied", "unsupported"];
const SW_WAIT_MS = 10000;

const TEXT = {
  M8: "알림을 켜야 뉴스가 먼저 찾아와요",
  M8_DENIED: "설정 앱 › 알림 › 뉴스 봐에서 켜 주세요", // 아이폰 홈 화면 앱
  M26: "주소창 왼쪽 자물쇠 › 알림 › 허용으로 바꿔 주세요", // PC·안드로이드 브라우저 (2026-11-27)
  M11: "홈 화면에 추가하면 알림을 받을 수 있어요",
  M11_HOW: "사파리 아래 공유 버튼 → ‘홈 화면에 추가’",
  M12: "이 휴대폰에서는 알림을 받을 수 없어요",
  ON: "알림을 켰어요. 7시·12시·19시에 새 뉴스를 알려 드릴게요",
  SAVE_FAIL: "알림 설정을 저장하지 못했어요. 앱을 다시 열면 다시 시도해요",
  DEMO: "시연 모드에서는 알림을 켜지 않아요"
};

// ---------- 작은 도구 ----------
function lsGet(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
function lsSet(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* 개인 정보 보호 모드 등 무시 */ } }
function lsDel(k) { try { localStorage.removeItem(k); } catch (e) { /* 무시 */ } }
export function pushOff() { return lsGet(K_OFF) === "1"; }
function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}
function withTimeout(p, ms) {
  return Promise.race([p, new Promise((_, rej) => setTimeout(() => rej(new Error("timeout")), ms))]);
}
// base64url 글자 → 바이트 (applicationServerKey 용)
function b64urlToBytes(s) {
  const pad = "=".repeat((4 - (s.length % 4)) % 4);
  const bin = atob((s + pad).replace(/-/g, "+").replace(/_/g, "/"));
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}
function sameBytes(a, b) {
  if (!a || !b || a.length !== b.length) return false;
  for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return false;
  return true;
}

// ---------- 환경 판단 ----------
function isIOS() {
  const ua = navigator.userAgent || "";
  // iPadOS 는 "Macintosh" 로 보이므로 터치 지점 수로 구분
  return /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1);
}
function iosVersion() {
  const m = /OS (\d+)_(\d+)/.exec(navigator.userAgent || "");
  return m ? +m[1] + +m[2] / 100 : null; // 16.4 → 16.04
}
// 거절한 뒤 다시 켜는 방법 (아이폰 = 설정 앱, 그 밖 = 브라우저 자물쇠 메뉴, 2026-11-27)
function deniedHow() { return isIOS() ? TEXT.M8_DENIED : TEXT.M26; }
export function isStandalone() {
  return navigator.standalone === true ||
    (typeof matchMedia === "function" && matchMedia("(display-mode: standalone)").matches);
}
export function pushSupported() {
  return typeof window !== "undefined" && window.isSecureContext === true &&
    "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
}
function forcedState() {
  const v = new URLSearchParams(location.search).get("banner");
  return STATES.indexOf(v) >= 0 ? v : null;
}

// 지금 보여줄 배너 상태 (없으면 null)
export function bannerState() {
  const f = forcedState();
  if (f) return f;
  const ios = isIOS(), ver = ios ? iosVersion() : null;
  if (ios && ver !== null && ver < 16.04) return "unsupported"; // iOS 16.4 미만은 홈 화면 앱도 웹 푸시 불가
  if (ios && !isStandalone()) return "ios";
  if (!pushSupported()) return "unsupported";
  // (2026-11-27) 아이폰이 아니면 홈 화면 앱이 아니어도(PC·안드로이드 브라우저 탭) 허락을 물을 수 있음
  const p = Notification.permission;
  if (p === "granted") return null;
  if (p === "denied") return "denied";
  return "ask";
}

// ---------- 구독 만들기·저장 ----------
async function swReg() {
  return withTimeout(navigator.serviceWorker.ready, SW_WAIT_MS);
}
// 브라우저의 지금 구독을 쓰고, 없거나 열쇠가 바뀌었으면(또는 forceNew) 새로 만듦
async function getOrCreateSub(reg, forceNew) {
  const key = b64urlToBytes(VAPID_PUBLIC_KEY);
  let sub = await reg.pushManager.getSubscription();
  if (sub) {
    const k = sub.options && sub.options.applicationServerKey;
    const keyChanged = k ? !sameBytes(new Uint8Array(k), key) : false;
    if (forceNew || keyChanged) {
      try { await sub.unsubscribe(); } catch (e) { /* 이미 끊겼으면 무시 */ }
      sub = null;
    }
  }
  if (!sub) sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
  return sub;
}
function subJson(sub) {
  const j = sub.toJSON();
  if (!j || !j.endpoint || !j.keys || !j.keys.p256dh || !j.keys.auth) throw new Error("구독 정보가 비어 있음");
  return j;
}
function markSaved(endpoint) {
  lsSet(K_SAVED, JSON.stringify({ endpoint, at: Date.now() }));
}

// 구독을 pushSubs/{uid} 에 저장 (merge). 앱은 문서를 읽을 수 없으므로:
//  ① 이 기기에서 처음이면 createdAt 포함해서 저장(create)
//  ② 저장한 적 있으면 createdAt 없이 저장(update → createdAt 유지)
//  ③ ② 가 권한 오류 = 문서가 없음(스크립트가 끊긴 구독을 지움) → createdAt 포함해 다시 저장하고,
//     그 구독 주소는 끊긴 것이므로 새로 구독해 한 번 더 저장(endpoint 갱신)
async function storeSub(reg, sub) {
  let j = subJson(sub);
  const first = !lsGet(K_SAVED);
  try {
    await savePushSub(j, first);
    markSaved(j.endpoint);
    return;
  } catch (e) {
    if (first || !e || e.code !== "permission-denied") throw e;
  }
  await savePushSub(j, true); // 여기서도 거부면 규칙·UID 문제 → 그대로 던짐(구독은 건드리지 않음)
  markSaved(j.endpoint);
  try {
    j = subJson(await getOrCreateSub(reg, true));
    await savePushSub(j, false);
    markSaved(j.endpoint);
  } catch (e) {
    console.warn("[뉴스 봐] 끊긴 구독 새로 만들기 실패:", e && e.message);
  }
}

// 앱을 열 때마다: 허락돼 있으면 구독 확인 → 없거나 바뀌었으면 다시 구독 → 저장(updatedAt 갱신).
// 실패해도 화면에는 영향 없음 (콘솔 경고만).
export async function syncPush() {
  try {
    if (mode !== "firebase" || forcedState() || !pushSupported()) return;
    if (pushOff()) return; // 사용자가 S04 에서 끔 → 다시 구독·저장하지 않음
    if (Notification.permission !== "granted") return;
    const reg = await swReg();
    const sub = await getOrCreateSub(reg, false);
    await storeSub(reg, sub);
  } catch (e) {
    console.warn("[뉴스 봐] 알림 구독 확인 실패:", e && (e.code || e.message));
  }
}

// [알림 받기] 누름. iOS 는 사용자 동작 안에서만 허락 창이 뜨므로 첫 줄에서 바로 requestPermission.
// 돌려주는 값: { perm, saved, error }
async function askAndSubscribe() {
  let perm;
  try {
    perm = await Notification.requestPermission();
  } catch (e) {
    perm = Notification.permission;
  }
  if (perm !== "granted") return { perm, saved: false };
  try {
    const reg = await swReg();
    const sub = await getOrCreateSub(reg, false);
    await storeSub(reg, sub);
    return { perm, saved: true };
  } catch (e) {
    console.warn("[뉴스 봐] 알림 구독 저장 실패:", e && (e.code || e.message));
    return { perm, saved: false, error: e };
  }
}

// ---------- 배너 ----------
let ui = null; // { el, snack }
let lastPerm = ""; // 앱으로 돌아올 때 권한이 바뀌었는지 보려고

function bannerHtml(s) {
  const close = '<button type="button" class="band-x" data-act="close" aria-label="알림 안내 닫기">×</button>';
  if (s === "ask") {
    return '<div class="band warn" role="region" aria-label="알림 안내">' +
      `<span class="msg">${esc(TEXT.M8)}</span>` +
      '<button type="button" class="btn" data-act="ask">알림 받기</button>' + close + "</div>";
  }
  if (s === "denied") {
    return '<div class="band warn" role="region" aria-label="알림 안내">' +
      `<span class="msg">${esc(TEXT.M8)}<span class="sub">${esc(deniedHow())}</span></span>` + close + "</div>";
  }
  if (s === "ios") {
    return '<div class="band info" role="region" aria-label="홈 화면 추가 안내">' +
      '<span aria-hidden="true">ⓘ</span>' +
      `<span class="msg">${esc(TEXT.M11)}<span class="sub">${esc(TEXT.M11_HOW)}</span></span>` + close + "</div>";
  }
  if (s === "unsupported") {
    return '<div class="band info" role="region" aria-label="알림 안내">' +
      '<span aria-hidden="true">ⓘ</span>' +
      `<span class="msg">${esc(TEXT.M12)}</span>` + close + "</div>";
  }
  return "";
}

export function renderPushBanner() {
  if (!ui) return;
  let s = null;
  try { s = bannerState(); } catch (e) { s = null; }
  if (s && !forcedState() && lsGet(K_CLOSED) === s) s = null; // 이 상태는 사용자가 닫음
  if (s && !forcedState() && pushOff()) s = null; // S04 에서 알림을 끔 → 배너 안 보임
  ui.el.innerHTML = bannerHtml(s);
  ui.el.hidden = !s;
}

async function onClick(e) {
  const b = e.target.closest("button[data-act]");
  if (!b) return;
  const act = b.getAttribute("data-act");
  if (act === "close") {
    const s = bannerState();
    if (s && !forcedState()) lsSet(K_CLOSED, s);
    ui.el.innerHTML = "";
    ui.el.hidden = true;
    return;
  }
  if (act !== "ask") return;
  if (mode !== "firebase" || forcedState()) { ui.snack(TEXT.DEMO); return; } // 시연·미리보기: 허락·저장 없음
  if (b.disabled) return;
  b.disabled = true;
  b.textContent = "켜는 중…";
  const r = await askAndSubscribe();
  lastPerm = r.perm;
  if (r.perm === "granted") ui.snack(r.saved ? TEXT.ON : TEXT.SAVE_FAIL);
  renderPushBanner(); // granted → 숨김, denied → 거절 안내, default(창 닫음) → 버튼 그대로
}

// ---------- S04 설정 "알림" 스위치 (2026-11-16) ----------
// 돌려주는 값: { on, disabled, guide: { msg, sub } | null }
//   on = 허락(granted) + 지금 구독이 있음 + 사용자가 끄지 않음. 시연·미리보기 모드는 끔 표시만(K_OFF) 따름.
export async function pushSwitchState() {
  const f = forcedState();
  if (mode !== "firebase" && !f) return { on: !pushOff(), disabled: false, guide: null };
  let s = null;
  try { s = f || bannerState(); } catch (e) { s = null; }
  if (s === "ios") return { on: false, disabled: true, guide: { msg: TEXT.M11, sub: TEXT.M11_HOW } };
  if (s === "unsupported") return { on: false, disabled: true, guide: { msg: TEXT.M12 } };
  if (s === "denied") return { on: false, disabled: true, guide: { msg: TEXT.M8, sub: deniedHow() } };
  if (f) return { on: false, disabled: false, guide: null }; // ?banner=ask 미리보기
  // (2026-11-27) PC·안드로이드 브라우저 탭도 스위치로 켜고 끌 수 있음 (옛: 꺼짐·누를 수 없음 + M11)
  if (Notification.permission !== "granted" || pushOff()) return { on: false, disabled: false, guide: null };
  let sub = null;
  try { sub = await (await swReg()).pushManager.getSubscription(); } catch (e) { sub = null; }
  return { on: !!sub, disabled: false, guide: null };
}

// 스위치 켜기/끄기. 돌려주는 값: 바뀐 뒤 pushSwitchState()
export async function setPushOn(on) {
  if (!on) {
    lsSet(K_OFF, "1");
    lsDel(K_SAVED); // 다시 켤 때 "처음 저장"으로(createdAt 포함) - 그사이 스크립트가 문서를 지웠을 수 있음
    if (mode === "firebase" && !forcedState() && pushSupported()) {
      try {
        const sub = await (await swReg()).pushManager.getSubscription();
        if (sub) await sub.unsubscribe();
      } catch (e) {
        console.warn("[뉴스 봐] 알림 구독 끊기 실패:", e && e.message);
      }
    }
    renderPushBanner();
    return pushSwitchState();
  }
  lsDel(K_OFF);
  if (mode !== "firebase" || forcedState()) { // 시연·미리보기: 끔 표시만 지움
    renderPushBanner();
    return pushSwitchState();
  }
  const r = await askAndSubscribe(); // iOS: 스위치 누름 안에서 바로 requestPermission
  lastPerm = r.perm;
  if (r.perm === "granted" && ui) ui.snack(r.saved ? TEXT.ON : TEXT.SAVE_FAIL);
  renderPushBanner();
  return pushSwitchState();
}

// 앱 시작 때 1번: 배너 그리기 + 구독 확인
export function initPush(el, snack) {
  ui = { el, snack };
  el.addEventListener("click", (e) => { onClick(e).catch((x) => console.warn("[뉴스 봐] 알림 버튼 처리 실패:", x && x.message)); });
  renderPushBanner();
  syncPush();
  // 설정 앱에서 알림을 켜고 돌아왔을 때 등: 앱으로 돌아오면 배너 상태 다시 보기
  const perm = () => (pushSupported() ? Notification.permission : "");
  lastPerm = perm();
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) return;
    renderPushBanner();
    const p = perm();
    if (p === "granted" && lastPerm !== "granted") syncPush(); // 설정 앱에서 방금 허락함 → 구독 저장
    lastPerm = p;
  });
}
