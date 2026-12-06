// 뉴스 봐 - S01 분야 선택 + S04 설정 화면
// 근거: docs/design/04_화면설계서.md S01·S04·3장(화면 흐름)·5-1(M2·M9·M10) / 06_데이터모델_ERD.md 3-1·4-8 / 09 보안 규칙(validSettings)
// 화면 주소: #/pick (첫 실행 모드) , #/pick/redo (다시 고르기 모드, S04에서) , #/settings (S04)
// 2026-11-16 사용자 결정: S02 상단 오른쪽 기록 버튼 자리를 ⚙ 로 바꾸고, S04 = 기록 · 분야 선택 · 알림(켜기/끄기) · 앱 버전 4줄
//
// 첫 실행 판단(FR-01-1, 2026-11-27 다중 사용자로 바꿈 - 분야는 settings/{내 익명 UID}):
//   이 기기 보관본 K_MINE = { uid, value } (마지막으로 읽거나 저장한 내 분야). S02 관심·추천 탭을 이 분야로 거름.
//   - 보관본 있음 → 바로 그 분야로 S02.
//       Firebase 모드: 지금 로그인한 UID 와 같으면 더 읽지 않음(읽기 횟수 절약). 다르면 보관본을 버리고 1번 읽음
//       시연 모드: 이 브라우저 저장값을 다시 읽음
//   - 보관본 없음(처음 들어온 사람) → S02 를 거치지 않고 바로 S01 을 띄우고, 뒤에서 settings/{uid} 를 1번 읽어
//       문서 없음(또는 규칙에 안 맞는 값) → S01 그대로
//       있음 / 읽기 실패(인터넷 없음·권한 거부·시간 초과) → 아직 아무것도 안 눌렀으면 S02 로 (S01에 가두지 않음)

import { mode, loadSettings, saveSettings, getUid } from "./data.js";
import { BIG, bigName, deepName, deepOf, validSettings } from "./categories.js";
import { pushSwitchState, setPushOn } from "./push.js";
import { clearHistory } from "./history.js";

const K_MINE = `newsbwa.settings.mine.v2.${mode}`; // 이 기기 보관본 { uid, value } (옛 chosen.v1 표시는 쓰지 않음)
const APP_VERSION = "1.4.0 (웹앱 시험판)";
const MSG = {
  M2: "저장하지 못했어요. 인터넷 연결 후 다시 시도해 주세요",
  M9: "다음 뉴스부터 바뀐 분야로 모아 올게요",
  M10: "분야 정보를 불러오지 못했어요",
  NONE: "아직 고르지 않았어요"
};

const $ = (id) => document.getElementById(id);
function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}
function lsGet(k) { try { return localStorage.getItem(k); } catch (e) { return null; } }
function lsSet(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* 개인 정보 보호 모드 등 무시 */ } }
function lsDel(k) { try { localStorage.removeItem(k); } catch (e) { /* 무시 */ } }

let app = null; // { snack, route, goList, afterSaved, changed }
// 마지막으로 알게 된 설정: null(모름) | { status: "ok", value, uid } | { status: "none" } | { status: "error" }
let known = null;

function pickV(v) { return { firstCategory: v.firstCategory, deepCategory: v.deepCategory, secondCategory: v.secondCategory }; }
// 이 기기 보관본 (없거나 모양이 이상하면 null)
function loadMine() {
  try {
    const o = JSON.parse(lsGet(K_MINE) || "null");
    return o && o.uid && validSettings(o.value) ? o : null;
  } catch (e) { return null; }
}
function saveMine(uid, v) { if (uid) lsSet(K_MINE, JSON.stringify({ uid, value: pickV(v) })); }

function normalize(r) {
  if (r && r.status === "ok" && !validSettings(r.value)) return { status: "none", uid: r.uid }; // 규칙이 깨진 값 = 분야 없음 (06 3-1)
  return r;
}
async function readSettings() {
  try {
    known = normalize(await loadSettings());
    if (known.status === "ok") saveMine(known.uid, known.value);
    else lsDel(K_MINE);
  } catch (e) {
    console.warn("[뉴스 봐] 분야 설정 읽기 실패:", e && (e.code || e.message));
    if (!(known && known.status === "ok")) known = { status: "error" }; // 보관본으로 이미 알면 그대로 씀
  }
  return known;
}

// S02 관심·추천 탭 안내에 "분야 고르기" 버튼을 띄울지 (분야가 없다고 확실히 알 때만)
export function settingsMissing() {
  return !!(known && known.status === "none");
}
// S02 탭 거르기용 내 분야 { firstCategory, deepCategory, secondCategory } | null(모름·없음)
export function mySettings() {
  return known && known.status === "ok" ? known.value : null;
}
// 내 분야를 아직 확인하는 중인지 (S02 관심·추천 탭에 "불러오는 중")
export function settingsPending() {
  return known === null;
}

// 앱을 열 때 1번 (첫 화면을 그리기 전에 부름). isListView(): 지금 주소가 S02 인지
// (알림으로 기사에 바로 들어온 경우 등은 화면을 바꾸지 않음)
export async function checkFirstRun(isListView) {
  const mine = loadMine();
  if (mine && mode === "firebase") {
    let uid = null;
    try { uid = await getUid(); } catch (e) { return; } // 로그인 확인 실패(인터넷 없음 등) → 보관본으로 계속
    if (uid === mine.uid) return; // 같은 사람 → 더 읽지 않음
    lsDel(K_MINE); // 다른 사람(UID 가 바뀜) → 보관본 버리고 새로 읽음
    known = null;
    app.changed();
  }
  // 보관본 없음 = 처음 들어온 사람: 읽는 동안 S02 를 거치지 않고 바로 S01 (FR-01-1)
  const early = !mine && isListView();
  if (early) location.replace("#/pick");
  const r = await readSettings();
  if (r.status === "none") {
    if (isListView()) location.replace("#/pick");
  } else if (early && location.hash === "#/pick" && !pk.touched) {
    location.replace("#/list/today"); // 분야 있음 / 읽기 실패 → S01 에 가두지 않음
  }
  app.changed(); // S02 탭 거르기·안내 버튼 다시 그림
}

// ================= S01 분야 선택 =================
const pk = { redo: false, step: 1, first: null, deep: null, second: null, saving: false, fail: false, touched: false };

function cur() { return pk.step === 1 ? pk.first : pk.step === 2 ? pk.deep : pk.second; }

function renderPick() {
  // 상단 바: 2·3단계 "이전", 다시 고르기 1단계 "취소(✕)"
  const left = $("pickLeft");
  if (pk.step > 1) left.innerHTML = '<button type="button" class="iconbtn txtbtn" data-act="prev" aria-label="이전 단계">‹ 이전</button>';
  else if (pk.redo) left.innerHTML = '<button type="button" class="iconbtn txtbtn" data-act="cancel" aria-label="취소하고 설정으로 돌아가기">✕ 취소</button>';
  else left.innerHTML = "";
  $("pickTitle").textContent = pk.redo ? "관심 분야 다시 고르기" : "";

  $("stepNum").textContent = `${pk.step} / 3`;
  document.querySelectorAll("#s01 .bars i").forEach((b, i) => { b.className = i < pk.step ? "on" : ""; });

  let q, h;
  if (pk.step === 1) { q = "가장 좋아하는 분야를 하나 골라 주세요"; h = "고른 분야의 뉴스를 ‘나의 관심 분야’에 모아 드려요."; }
  else if (pk.step === 2) { q = `${bigName(pk.first)} 안에서 더 궁금한 주제는요?`; h = `1순위 분야: ${bigName(pk.first)} · 하나만 고를 수 있어요.`; }
  else { q = "두 번째로 관심 있는 분야도 골라 주세요"; h = "고른 분야의 뉴스를 ‘추천 뉴스’에 모아 드려요."; }
  $("pickQ").textContent = q;
  $("pickHelp").textContent = h;

  const list = pk.step === 2 ? deepOf(pk.first) : BIG.map((b) => ({ code: b.code, name: b.name }));
  const c = cur();
  $("pickGrid").innerHTML = list.map((o) => {
    const dis = pk.step === 3 && o.code === pk.first; // ③에서 ①은 흐리게, 누를 수 없음
    return `<button type="button" class="choice" data-code="${esc(o.code)}" aria-pressed="${!dis && o.code === c}"${dis || pk.saving ? " disabled" : ""}>` +
      `${esc(o.name)}${dis ? "<small>1순위로 골랐어요</small>" : ""}</button>`;
  }).join("");

  $("pickAlert").hidden = !pk.fail;

  const nb = $("pickNext");
  if (pk.saving) {
    nb.innerHTML = '<span class="spinner sm" aria-hidden="true"></span>저장 중…';
    nb.disabled = true;
  } else {
    nb.textContent = pk.step === 3 ? "완료" : "다음";
    nb.disabled = !c || (pk.step === 3 && c === pk.first);
  }
}

function prefill(v) {
  pk.first = v.firstCategory; pk.deep = v.deepCategory; pk.second = v.secondCategory;
}

// route() 가 S01 을 보여 줄 때 (주소가 #/pick… 로 바뀔 때마다 처음부터)
// 소개 화면 (2026-12-07): 처음 고르는 사람(첫 실행 모드)에게만, 이 기기에서 한 번. 주소에 ?intro=1 이면 다시 보기
const K_INTRO = "newsbwa.introSeen.v1";
function maybeIntro(redo) {
  const force = new URLSearchParams(location.search).get("intro") === "1";
  const el = $("intro");
  if (!el || redo || (!force && lsGet(K_INTRO))) return false; // 옛 화면 파일이 남아 있으면(소개 칸 없음) 건너뜀
  el.hidden = false;
  el.classList.remove("leave", "play");
  void el.offsetWidth; // 움직임을 처음부터 다시 (다시 시작으로 또 볼 때)
  el.classList.add("play");
  $("introStart").focus({ preventScroll: true });
  return true;
}
function closeIntro() {
  lsSet(K_INTRO, "1");
  const el = $("intro");
  const done = () => { el.hidden = true; el.classList.remove("leave"); ($("pickQ")).focus({ preventScroll: true }); };
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) { done(); return; }
  el.classList.add("leave");
  setTimeout(done, 280);
}

export function showPick(redo) {
  Object.assign(pk, { redo: !!redo, step: 1, first: null, deep: null, second: null, saving: false, fail: false, touched: false });
  if (redo && known && known.status === "ok") prefill(known.value);
  renderPick();
  $("pickMain").scrollTop = 0;
  if (redo && !(known && known.status === "ok")) {
    // 설정을 아직 모르면 읽어 와서, 그동안 아무것도 안 눌렀을 때만 미리 선택
    readSettings().then((r) => {
      if (r.status === "ok" && !pk.touched && pk.redo && !$("s01").hidden) { prefill(r.value); renderPick(); }
    });
  }
  if (maybeIntro(redo)) return;
  const f = $("pickLeft").querySelector("button") || $("pickQ");
  f.focus({ preventScroll: true });
}

function choose(code) {
  if (pk.saving) return;
  pk.touched = true;
  if (pk.step === 1) {
    if (pk.first !== code) { pk.first = code; pk.deep = null; } // ①을 바꾸면 ②는 비움
    if (pk.second === code) pk.second = null; // ③에서 흐려질 분야는 미리 비움
  } else if (pk.step === 2) pk.deep = code;
  else if (code !== pk.first) pk.second = code;
  renderPick();
  const b = $("pickGrid").querySelector(`[data-code="${CSS.escape(code)}"]`);
  if (b) b.focus({ preventScroll: true });
}

function go(step) {
  pk.step = step;
  pk.fail = false;
  renderPick();
  $("pickMain").scrollTop = 0;
  $("pickQ").focus({ preventScroll: true });
}

async function save() {
  if (pk.saving) return;
  const v = { firstCategory: pk.first, deepCategory: pk.deep, secondCategory: pk.second };
  if (!validSettings(v)) { go(!pk.deep ? 2 : 3); return; } // 화면 규칙상 오지 않지만 혹시 몰라
  pk.saving = true;
  pk.fail = false;
  renderPick();
  try {
    const uid = await saveSettings(v);
    known = { status: "ok", value: v, uid };
    saveMine(uid, v);
    pk.saving = false;
    app.afterSaved(pk.redo);
  } catch (e) {
    console.warn("[뉴스 봐] 분야 저장 실패:", e && (e.code || e.message));
    pk.saving = false;
    pk.fail = true; // 고른 값은 그대로 유지
    const ec = $("pickErr"); if (ec) ec.textContent = "(원인: " + String((e && (e.code || e.message)) || "알 수 없음").slice(0, 60) + ")";
    renderPick();
    $("pickRetry").focus({ preventScroll: true });
  }
}

function cancelRedo() {
  // 저장하지 않고 S04 로 (04 Q6)
  if (history.state && history.state.fromSettings) history.back();
  else location.replace("#/settings");
}

// ================= S04 설정 =================
// (2026-11-16 사용자 결정) 항목 4개, 이 순서: 기록 → 분야 선택 → 알림(켜기/끄기 스위치) → 앱 버전.
// UID 는 ?uid=1 / 앱 이름 5번 누르기로만 (설정 화면에 표시하지 않음).
function renderFields() {
  let sub;
  if (!known) sub = "불러오는 중…";
  else if (known.status === "error") sub = MSG.M10;
  else if (known.status === "none") sub = MSG.NONE;
  else {
    const v = known.value;
    sub = `${bigName(v.firstCategory)} › ${deepName(v.deepCategory)} · 추천: ${bigName(v.secondCategory)}`;
  }
  const el = $("pickSub");
  el.textContent = sub;
  el.classList.toggle("err", !!(known && known.status === "error"));
}

// 알림 스위치: 켜짐 = 허락 + 구독 있음 + 사용자가 끄지 않음 (push.js pushSwitchState)
let notiBusy = false;
function paintSwitch(ns) {
  const sw = $("notiSwitch"), g = $("notiGuide");
  sw.setAttribute("aria-checked", String(!!ns.on));
  sw.disabled = !!ns.disabled || notiBusy;
  sw.classList.toggle("busy", notiBusy);
  if (ns.guide) {
    g.innerHTML = esc(ns.guide.msg) + (ns.guide.sub ? `<span class="sub">${esc(ns.guide.sub)}</span>` : "");
    g.hidden = false;
  } else { g.innerHTML = ""; g.hidden = true; }
}
async function renderNoti() {
  try { paintSwitch(await pushSwitchState()); } catch (e) { paintSwitch({ on: false, disabled: true, guide: null }); }
}
async function toggleNoti() {
  if (notiBusy) return;
  const want = $("notiSwitch").getAttribute("aria-checked") !== "true";
  notiBusy = true;
  paintSwitch({ on: want, disabled: false, guide: null }); // 누른 쪽으로 먼저 움직여 보여 줌
  let ns;
  try { ns = await setPushOn(want); } catch (e) {
    console.warn("[뉴스 봐] 알림 스위치 처리 실패:", e && e.message);
    ns = null;
  }
  notiBusy = false;
  if (ns) paintSwitch(ns); else await renderNoti();
}

// route() 가 S04 를 보여 줄 때
// 처음부터 다시 시작 (2026-12-07): 이 기기에 남은 분야 보관본·읽은 기록·소개 본 표시·알림 안내 닫음 표시를 지우고
// 첫 실행 모드 S01(소개 화면부터)로. 서버의 settings/{uid} 는 규칙상 지울 수 없어 그대로 두고, 다시 고르면 덮어씀.
// 알림 구독(켜기/끄기)은 휴대폰 권한과 묶여 있어 건드리지 않음.
function resetAll() {
  [K_MINE, K_INTRO, "newsbwa.push.bannerClosed.v1", "newsbwa.settings.v1.sample"].forEach(lsDel);
  clearHistory();
  known = null;
  app.changed();
  showResetConfirm(false);
  location.replace("#/pick");
}
function showResetConfirm(on) {
  if (!$("resetConfirm")) return; // 옛 화면 파일이 남아 있는 경우
  $("resetConfirm").hidden = !on;
  $("resetAsk").hidden = on;
  if (on) $("resetNo").focus({ preventScroll: true });
}

export function showSettings() {
  showResetConfirm(false);
  renderFields(); // 보관본으로 아는 분야가 있으면 먼저 보여 주고, 아래에서 다시 읽어 바꿈
  $("appVer").textContent = APP_VERSION;
  renderNoti();
  $("setMain").scrollTop = 0;
  $("setBack").focus({ preventScroll: true });
  readSettings().then(() => { if (!$("s04").hidden) renderFields(); });
}

// ================= 이벤트 연결 =================
// opts: { snack, route, goList, afterSaved(redo), changed() }
export function initSettingsUI(opts) {
  app = opts;
  // 2026-12-07: 새로 넣은 칸은 없을 수도 있게 연결 (휴대폰에 옛 index.html 이 남아 새 코드와 섞여도 앱이 멈추지 않게)
  const on = (id, fn) => { const el = $(id); if (el) el.addEventListener("click", fn); };
  on("introStart", closeIntro);
  on("resetAsk", () => showResetConfirm(true));
  on("resetNo", () => { showResetConfirm(false); $("resetAsk").focus({ preventScroll: true }); });
  on("resetYes", resetAll);
  // 이 기기 보관본이 있으면 첫 화면부터 그 분야로 거름 (checkFirstRun 이 같은 사람인지 확인)
  const mine = loadMine();
  if (mine) known = { status: "ok", value: mine.value, uid: mine.uid };
  $("pickLeft").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-act]");
    if (!b || pk.saving) return;
    if (b.getAttribute("data-act") === "prev") go(pk.step - 1);
    else cancelRedo();
  });
  $("pickGrid").addEventListener("click", (e) => {
    const b = e.target.closest("button.choice");
    if (b && !b.disabled) choose(b.getAttribute("data-code"));
  });
  $("pickNext").addEventListener("click", () => {
    if (!cur()) return;
    if (pk.step < 3) go(pk.step + 1);
    else save();
  });
  $("pickRetry").addEventListener("click", save);

  // S02 상단 바 ⚙ → S04 (뒤로 가기가 목록으로 돌아오도록 기록에 표시)
  $("setBtn").addEventListener("click", (e) => {
    e.preventDefault();
    history.pushState({ fromList: true }, "", "#/settings");
    app.route();
  });
  $("setBack").addEventListener("click", () => {
    if (history.state && history.state.fromList) history.back();
    else app.goList();
  });
  // 기록 → S05 (S05 뒤로 가기가 설정으로 돌아오도록 기록에 표시)
  $("setHist").addEventListener("click", (e) => {
    e.preventDefault();
    history.pushState({ fromSettings: true }, "", "#/history");
    app.route();
  });
  $("notiSwitch").addEventListener("click", toggleNoti);
  // 설정 앱에서 알림을 켜고 돌아왔을 때 등
  document.addEventListener("visibilitychange", () => { if (!document.hidden && !$("s04").hidden && !notiBusy) renderNoti(); });
  // 분야 선택 → S01 다시 고르기 모드
  $("setPick").addEventListener("click", (e) => {
    e.preventDefault();
    history.pushState({ fromSettings: true, listBehind: !!(history.state && history.state.fromList) }, "", "#/pick/redo");
    app.route();
  });
}

export const M9 = MSG.M9;
