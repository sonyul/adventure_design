// 뉴스 봐 - 데이터 읽기 층
//
// 읽는 순서 (근거: docs/design/06_데이터모델_ERD.md 5장·6장, 09_보안_개인정보.md 3장)
//   1) firebase-config.js 에 apiKey 가 있으면 "Firebase 모드"
//        익명 로그인 → Firestore `editions` 컬렉션에서 createdAt 늦은 순으로 문서 3개
//        (orderBy("createdAt","desc") + limit(3), 읽기 최대 3번)
//        → 가장 최신 회차와 "같은 한국 날짜(KST)"인 회차만 사용 (06 5장, 2026-11-11 같은 날 회차 쌓아 보기)
//   2) apiKey 가 비어 있거나 주소에 ?demo=1 이면 "시연 모드" → sample/list.json 에 적힌 회차 파일들
//   3) 읽기에 실패하면 휴대폰(브라우저) 안에 보관해 둔 마지막 회차들을 돌려줌 (offline=true)
//      보관본도 없으면 오류를 던짐 → 화면은 M4 "뉴스를 불러오지 못했어요"
//   돌려주는 회차 배열은 항상 "최신 회차가 맨 앞"(createdAt 내림차순)

import { firebaseConfig } from "./firebase-config.js";

// Firebase JS SDK 버전 고정 (09 4-8 외부 부품 버전 고정). 공식 gstatic CDN.
const FB_VERSION = "11.10.0";
const FB_BASE = `https://www.gstatic.com/firebasejs/${FB_VERSION}`;
const OLD_CACHE_KEY = "newsbwa.lastEdition.v1"; // 예전 보관 형식(회차 1개) - 읽기만 함
const TIMEOUT_MS = 10000;
const MAX_EDITIONS = 3; // 하루 3회차 (06 4-2 slot: morning/noon/evening)

const demoParam = typeof location !== "undefined" && new URLSearchParams(location.search).get("demo") === "1";
export const mode = firebaseConfig && firebaseConfig.apiKey && !demoParam ? "firebase" : "sample";
// 보관 이름은 모드별로 따로 (시연 데이터가 실제 보관본을 덮지 않게)
const CACHE_KEY = `newsbwa.todayEditions.v2.${mode}`;

let fb = null; // { auth, db, mods }

function withTimeout(p, ms) {
  return Promise.race([
    p,
    new Promise((_, rej) => setTimeout(() => rej(new Error("timeout")), ms))
  ]);
}

// Firestore Timestamp → ISO 글자 (보관·표시를 단순하게)
function plain(v) {
  if (v && typeof v.toDate === "function") return v.toDate().toISOString();
  if (Array.isArray(v)) return v.map(plain);
  if (v && typeof v === "object") {
    const o = {};
    for (const k of Object.keys(v)) o[k] = plain(v[k]);
    return o;
  }
  return v;
}

async function initFirebase() {
  if (fb) return fb;
  const [appM, authM, fsM] = await Promise.all([
    import(`${FB_BASE}/firebase-app.js`),
    import(`${FB_BASE}/firebase-auth.js`),
    import(`${FB_BASE}/firebase-firestore.js`)
  ]);
  const app = appM.initializeApp(firebaseConfig);
  const auth = authM.getAuth(app);
  const db = fsM.getFirestore(app);
  fb = { auth, db, authM, fsM };
  return fb;
}

async function ensureSignedIn() {
  const { auth, authM } = await initFirebase();
  await auth.authStateReady(); // 이전 로그인(브라우저 보관) 복원 기다리기
  if (!auth.currentUser) await authM.signInAnonymously(auth);
  return auth.currentUser;
}

// 익명 UID (09 3-3 주인 UID 확인용). 시연 모드면 null.
export async function getUid() {
  if (mode !== "firebase") return null;
  const u = await withTimeout(ensureSignedIn(), TIMEOUT_MS);
  return u ? u.uid : null;
}

// 한국 날짜 "2026-11-03" (createdAt 글자/시각 → KST 기준 날짜). 모르면 "".
export function kstDay(v) {
  const t = Date.parse(v || "");
  if (isNaN(t)) return "";
  return new Date(t + 9 * 3600 * 1000).toISOString().slice(0, 10);
}

function isEdition(e) {
  return !!(e && typeof e === "object" && Array.isArray(e.articles));
}

// 회차 배열 정리: 올바른 것만 → 최신 순 → 최대 3개 → 최신 회차와 같은 한국 날짜만
export function todayOnly(list) {
  const eds = (list || []).filter(isEdition)
    .sort((a, b) => (Date.parse(b.createdAt || "") || 0) - (Date.parse(a.createdAt || "") || 0))
    .slice(0, MAX_EDITIONS);
  if (!eds.length) return [];
  const day = kstDay(eds[0].createdAt);
  if (!day) return [eds[0]];
  return eds.filter((e) => kstDay(e.createdAt) === day);
}

async function fetchTodayFromFirestore() {
  await ensureSignedIn();
  const { db, fsM } = fb;
  const q = fsM.query(
    fsM.collection(db, "editions"),
    fsM.orderBy("createdAt", "desc"),
    fsM.limit(MAX_EDITIONS)
  );
  const snap = await fsM.getDocs(q);
  if (snap.empty) return []; // 아직 회차가 하나도 없음 → M5
  return snap.docs.map((d) => plain(d.data()));
}

// 시연 데이터: sample/list.json 에 적힌 파일들 (없으면 sample/edition.json 1개)
async function fetchSample() {
  let files = ["edition.json"];
  try {
    const r = await fetch("sample/list.json", { cache: "no-store" });
    if (r.ok) { const j = await r.json(); if (Array.isArray(j) && j.length) files = j; }
  } catch (e) { /* 목록 없으면 기본 1개 */ }
  const all = await Promise.all(files.map(async (f) => {
    const res = await fetch("sample/" + encodeURIComponent(f), { cache: "no-store" });
    if (!res.ok) throw new Error("sample " + res.status);
    return res.json();
  }));
  return all;
}

function saveCache(editions) {
  try {
    localStorage.setItem(CACHE_KEY, JSON.stringify({ savedAt: Date.now(), mode, editions }));
  } catch (e) { /* 보관 실패는 무시 (사파리 개인 정보 보호 모드 등) */ }
}

// 보관본 읽기. 새 형식 { editions:[…] } 이 없으면 예전 형식 { edition:{…} } (회차 1개)도 받아 줌.
function loadCache() {
  try {
    let raw = localStorage.getItem(CACHE_KEY);
    let o = raw ? JSON.parse(raw) : null;
    if (o && Array.isArray(o.editions)) {
      const eds = todayOnly(o.editions);
      if (eds.length) return eds;
    }
    raw = localStorage.getItem(OLD_CACHE_KEY);
    o = raw ? JSON.parse(raw) : null;
    if (o && (!o.mode || o.mode === mode) && isEdition(o.edition)) return [o.edition];
    return null;
  } catch (e) {
    return null;
  }
}

// 오늘 회차들 읽기.
// 돌려주는 값: { editions: 회차 배열(최신이 맨 앞, 0~3개), offline: boolean }
//   editions.length === 0 && !offline → 아직 회차 없음 (M5)
//   offline === true                  → 보관본을 보여주는 중 (M3)
//   throw                             → 보관본도 없음 (M4)
export async function loadTodayEditions() {
  const online = typeof navigator === "undefined" || navigator.onLine !== false;
  try {
    if (!online) throw new Error("offline");
    const list = await withTimeout(
      mode === "firebase" ? fetchTodayFromFirestore() : fetchSample(),
      TIMEOUT_MS
    );
    if (!Array.isArray(list)) throw new Error("bad editions");
    if (!list.length) return { editions: [], offline: false };
    const editions = todayOnly(list);
    if (!editions.length) throw new Error("bad edition");
    saveCache(editions);
    return { editions, offline: false };
  } catch (err) {
    console.warn("[뉴스 봐] 오늘 회차 읽기 실패, 보관본 확인:", err && err.message);
    const cached = loadCache();
    if (cached) return { editions: cached, offline: true };
    throw err;
  }
}

// 마지막으로 보관한 회차들 (앱을 열 때 먼저 보여주기용, 없으면 null)
export function peekCache() {
  return loadCache();
}

// ---------- D8 웹 푸시 구독 저장 (06 3-9, 09 3-4 validPushSub) ----------
// pushSubs/{자기 uid} 에 "합쳐 쓰기(merge)" - 스크립트가 쓰는 lastSentArticleId·lastSentAt 는 건드리지 않음.
// 앱은 이 문서를 읽을 수 없으므로(get 금지) createdAt 은 withCreatedAt 일 때만 넣음:
//   - 처음 저장 / 문서가 지워졌을 때(스크립트가 끊긴 구독 삭제) → withCreatedAt=true (규칙상 create 에 필수)
//   - 그 밖 → endpoint·keys·updatedAt·schemaVersion 만 (createdAt 유지)
// 시연 모드면 아무것도 쓰지 않고 false. 실패하면 Firestore 오류를 그대로 던짐(err.code 확인용).
export async function savePushSub(sub, withCreatedAt) {
  if (mode !== "firebase") return false;
  const user = await withTimeout(ensureSignedIn(), TIMEOUT_MS);
  const { db, fsM } = fb;
  const data = {
    endpoint: String(sub.endpoint),
    keys: { p256dh: String(sub.keys.p256dh), auth: String(sub.keys.auth) },
    updatedAt: fsM.serverTimestamp(),
    schemaVersion: 1
  };
  if (withCreatedAt) data.createdAt = fsM.serverTimestamp();
  await withTimeout(fsM.setDoc(fsM.doc(db, "pushSubs", user.uid), data, { merge: true }), TIMEOUT_MS);
  return true;
}

// ---------- D1 사용자 설정 settings/{uid} (06 3-1, 09 3장) ----------
// (2026-11-27 다중 사용자) 처음 들어온 누구나 쓰도록 익명 로그인 UID 마다 문서 1개. 옛 settings/me 는 더 이상 읽지 않음.
// 시연 모드: Firestore 대신 이 브라우저 localStorage(SAMPLE_SETTINGS_KEY)에 보관해 S01·S04 를 시연할 수 있게 함.
// 돌려주는 값: { status: "ok", value: { firstCategory, deepCategory, secondCategory }, uid } | { status: "none", uid }
//   uid: 읽은 사람 번호 (시연 모드는 "sample") - 이 기기 보관본이 같은 사람 것인지 확인용
//   읽기 자체가 실패하면(인터넷 없음·권한 거부·시간 초과) 오류를 그대로 던짐(err.code 확인용).
const SAMPLE_SETTINGS_KEY = "newsbwa.settings.v1.sample";

function pickFields(o) {
  return { firstCategory: String(o.firstCategory || ""), deepCategory: String(o.deepCategory || ""), secondCategory: String(o.secondCategory || "") };
}

export async function loadSettings() {
  if (mode !== "firebase") {
    let o = null;
    try { const raw = localStorage.getItem(SAMPLE_SETTINGS_KEY); o = raw ? JSON.parse(raw) : null; } catch (e) { o = null; }
    return o && typeof o === "object" && o.firstCategory ? { status: "ok", value: pickFields(o), uid: "sample" } : { status: "none", uid: "sample" };
  }
  if (typeof navigator !== "undefined" && navigator.onLine === false) throw new Error("offline");
  const user = await withTimeout(ensureSignedIn(), TIMEOUT_MS);
  const { db, fsM } = fb;
  const snap = await withTimeout(fsM.getDoc(fsM.doc(db, "settings", user.uid)), TIMEOUT_MS);
  if (!snap.exists()) return { status: "none", uid: user.uid };
  return { status: "ok", value: pickFields(snap.data() || {}), uid: user.uid };
}

// 덮어쓰기(setDoc, merge 아님). 보안 규칙(09 validSettings)에 맞게 정확히 이 5개 필드만 씀.
// 실패하면 오류를 던짐 → S01 이 M2 "저장하지 못했어요…" 표시. 성공하면 저장한 사람 번호(uid, 시연 모드는 "sample")를 돌려줌.
export async function saveSettings(v) {
  const value = pickFields(v);
  if (mode !== "firebase") {
    localStorage.setItem(SAMPLE_SETTINGS_KEY, JSON.stringify(Object.assign({ updatedAt: new Date().toISOString(), schemaVersion: 1 }, value)));
    return "sample";
  }
  if (typeof navigator !== "undefined" && navigator.onLine === false) throw new Error("offline");
  const user = await withTimeout(ensureSignedIn(), TIMEOUT_MS);
  const { db, fsM } = fb;
  const data = {
    firstCategory: value.firstCategory,
    deepCategory: value.deepCategory,
    secondCategory: value.secondCategory,
    updatedAt: fsM.serverTimestamp(),
    schemaVersion: 1
  };
  await withTimeout(fsM.setDoc(fsM.doc(db, "settings", user.uid), data), TIMEOUT_MS);
  return user.uid;
}
