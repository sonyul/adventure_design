// 뉴스 봐 - 화면 (S02 뉴스 목록 · S03 종합 기사 + 단어 해설 창)
// 근거: docs/design/04_화면설계서.md S02·S03·S05·5장 / 06_데이터모델_ERD.md 3-3~3-7·4-1·4-2·4-8·5·6장
// 화면 이동은 해시 주소: #/list/{today|interest|recommend} , #/article/{articleId} , #/weather , #/history , #/settings , #/pick[/redo]
// 2026-11-19 (사용자 피드백 반영): ① S02 바닥 날씨 띠 → S06 오늘의 날씨(#/weather, S03 틀 재사용, FR-01-10)
//                                          ② 주의 뱃지 4종 - S02 카드·다른 분야 한 줄·S03·S05 (FR-02-9)
// 2026-11-16 (사용자 결정): S01 분야 선택·S04 설정 추가 (settings-ui.js). 상단 바 기록 버튼 자리에 ⚙, 기록은 S04 안으로
// 2026-11-11 (사용자 결정): ① 같은 날 회차 쌓아 보기 - 최신 회차가 맨 위, 같은 날 앞 회차는 아래에 흐리게
//                           ② 최근 7일 읽은 기사 기록 (S05, 이 기기 localStorage)

import { mode, loadTodayEditions, peekCache, getUid, kstDay } from "./data.js";
import { pruneHistory, recordView, listHistory, findInHistory, clearHistory } from "./history.js";
import { initPush } from "./push.js";
import { initSettingsUI, showPick, showSettings, checkFirstRun, settingsMissing, mySettings, settingsPending, M9 } from "./settings-ui.js";
// 2026-11-27 (다중 사용자): 누구나 자기 분야로 쓰도록 회차 문서(schemaVersion 2)는 모든 사람 분야의 기사를 함께 담음.
//   앱이 내 분야로 거름 - 오늘의 화제 = 전부 / 나의 관심 분야 = deepCategory 가 내 깊은 분야 / 추천 뉴스 = category 가 내 2순위
//   옛 회차(schemaVersion 1, 분야 칸 없음)의 관심·추천 기사는 보이지 않음. 다른 분야 한 줄은 내 1·2순위 분야 줄을 숨김

// ---------- 공통 코드 → 화면 이름 (06 4장) ----------
const PAGES = ["today", "interest", "recommend"];
const PAGE_NAME = { today: "오늘의 화제", interest: "나의 관심 분야", recommend: "추천 뉴스" };
const SLOT_NAME = { morning: "아침", noon: "점심", evening: "저녁" };
const CAT_NAME = {
  politics: "정치", economy: "경제", society: "사회", world: "세계", it: "IT·컴퓨터",
  science: "과학", nature: "자연·환경", culture: "문화·연예", sports: "스포츠", life: "생활·건강"
};
const ARRIVE_HOURS = [7, 12, 19]; // M5 "다음 뉴스는 ○시에 도착해요"

// ---------- 안내 문구 (04 5-1, 문장 그대로) ----------
const MSG = {
  M1: "“오늘의 한 문장”은 흥미를 위해 사실을 과장할 수 있어요. 정확한 내용은 꼭 기사 본문에서 확인해 주세요.",
  M3: "인터넷 연결이 없어 이전 뉴스를 보여드려요",
  M4: "뉴스를 불러오지 못했어요",
  M7: "기사를 불러오지 못했어요",
  M10: "분야 정보를 불러오지 못했어요",
  M25: (h) => `새로 고른 분야의 뉴스는 ${h}시 소식부터 도착해요`,
  M13: "최근 7일 동안 읽은 기사가 없어요",
  M14: "읽은 기사는 이 휴대폰에만 7일 동안 보관돼요"
};

// ---------- 주의 뱃지 (FR-02-9) - 이 순서대로만 표시, 모르는 값은 무시 ----------
const BADGES = [
  ["crime", "범죄·사고", "범죄·사고를 다룬 기사예요. 읽다가 마음이 불편할 수 있어요."],
  ["politics", "정치", "정치 기사예요. 언론사마다 보는 시각이 다를 수 있어요."],
  ["sensational", "자극적", "원문 기사들의 제목이나 표현이 자극적이에요. 사실 위주로 읽어 주세요."],
  ["unverified", "확인 안 됨", "의혹이나 주장 단계라 아직 사실로 확인되지 않은 내용이 있어요."]
];
// ---------- 날씨 띠 아이콘 (FR-01-10) - 모르는 값은 cloud ----------
const SKY = { sun: "☀️", cloud: "☁️", rain: "🌧️", snow: "❄️", mix: "⛅" };
const WEATHER_PAGE = "오늘의 날씨";

const $ = (id) => document.getElementById(id);
const st = {
  status: "loading", // loading | ok | empty | error
  editions: [], // 오늘(최신 회차와 같은 한국 날짜) 회차들, 최신이 맨 앞
  offline: false,
  tab: "today",
  refreshing: false,
  listRendered: ""
};

function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}
// 출처 링크는 http/https 만 허락 (javascript: 같은 주소 차단)
function safeUrl(u) {
  try {
    const x = new URL(String(u));
    return x.protocol === "https:" || x.protocol === "http:" ? x.href : null;
  } catch (e) { return null; }
}

// ---------- 회차 표시 "11월 3일 점심" ----------
function roundLabel(ed) {
  if (!ed) return "";
  const m = /^(\d{4})(\d{2})(\d{2})/.exec(ed.editionId || "");
  let mo, d;
  if (m) { mo = +m[2]; d = +m[3]; }
  else if (ed.createdAt) { const t = new Date(ed.createdAt); mo = t.getMonth() + 1; d = t.getDate(); }
  else return "";
  return `${mo}월 ${d}일 ${SLOT_NAME[ed.slot] || ""}`.trim();
}
function nextArrivalHour() {
  const h = new Date().getHours();
  return ARRIVE_HOURS.find((x) => x > h) || ARRIVE_HOURS[0];
}
function latest() { return st.editions[0] || null; }
// 한 탭의 기사를 회차별로: [{ ed, items }] (최신 회차가 맨 앞).
// 같은 articleId(스크립트가 실패한 페이지를 앞 회차에서 복사한 기사, 06 3-3)는 최신 회차 쪽 1번만.
// 같은 사건이 회차마다 따로 정리된 기사는 지우지 않음 (2026-11-11 결정, 중복 정리는 나중 과제)
// 이 기사가 내 탭에 보일지 (2026-11-27 다중 사용자 거르기). 분야를 모르면 관심·추천은 비움
function fitsMe(a, page) {
  if (a.page !== page) return false;
  if (page === "today") return true;
  const me = mySettings();
  if (!me) return false;
  if (page === "interest") return !!a.deepCategory && a.deepCategory === me.deepCategory;
  if (page === "recommend") return !!a.category && a.category === me.secondCategory;
  return false;
}
// 다른 분야 한 줄 (최신 회차 것만): 내 1순위·2순위 분야 줄은 숨김 (그 분야는 관심·추천 탭에서 봄)
function otherLinesOf(ed) {
  const me = mySettings();
  return ((ed && ed.otherLines) || []).filter((o) => !me || (o.category !== me.firstCategory && o.category !== me.secondCategory));
}
function groupsOf(page) {
  const seen = new Set();
  return st.editions.map((ed) => {
    const items = (ed.articles || [])
      .filter((a) => fitsMe(a, page) && !seen.has(a.articleId))
      .sort((a, b) => (a.order || 0) - (b.order || 0));
    items.forEach((a) => seen.add(a.articleId));
    return { ed, items };
  });
}
// 오늘 회차들에서 먼저 찾고, 없으면 읽은 기사 기록(S05)의 보관본에서
function findArticle(id) {
  for (const ed of st.editions) {
    const a = (ed.articles || []).find((x) => x.articleId === id);
    if (a) return { a, ed };
  }
  const h = findInHistory(id);
  return h ? { a: h, ed: null } : null;
}
function slotName(ed) { return SLOT_NAME[ed && ed.slot] || "지난"; }
// "오전 6:21" (한국 시각)
function kstClock(v) {
  const t = Date.parse(v || "");
  if (isNaN(t)) return "";
  const d = new Date(t + 9 * 3600 * 1000), h = d.getUTCHours(), m = d.getUTCMinutes();
  return `${h < 12 ? "오전" : "오후"} ${h % 12 || 12}:${String(m).padStart(2, "0")}`;
}
function pageOfId(id) {
  const m = /_(today|interest|recommend)_\d+$/.exec(id || "");
  return m ? m[1] : "today";
}
// 기사·다른 분야 한 줄의 뱃지 코드 목록 (옛 회차처럼 badges 칸이 없으면 [])
function badgesOf(x) {
  const b = x && Array.isArray(x.badges) ? x.badges : [];
  return BADGES.filter(([k]) => b.indexOf(k) >= 0);
}
// 작은 뱃지 줄 (S02 카드·다른 분야 한 줄·S05). 화면 읽기 프로그램에는 "주의 표시: 범죄·사고" 처럼 읽힘
function badgeRow(x) {
  const list = badgesOf(x);
  if (!list.length) return "";
  return '<span class="badges"><span class="sr-only">주의 표시: </span>' +
    list.map(([k, name]) => `<span class="bdg bdg-${k}">${esc(name)}</span>`).join("") + "</span>";
}
// 최신 회차의 날씨 (없거나 모양이 이상하면 null → 띠 숨김)
function weatherOf(ed) {
  const w = ed && ed.weather;
  if (!w || typeof w !== "object") return null;
  const line = String(w.line || "").trim();
  if (!line || !(w.title || w.body)) return null;
  return { sky: SKY[w.sky] ? w.sky : "cloud", line, title: String(w.title || line), body: w.body || "", sources: Array.isArray(w.sources) ? w.sources : [] };
}

// ================= S02 뉴스 목록 =================
// 불러오는 동안 빈 카드 모양이 반짝이는 자리 표시 (2026-12-07, 빙글이 대신)
const SKELETON = '<div class="skel" role="status" aria-label="불러오는 중">' + '<div class="sk-card"><i class="w90"></i><i class="w70"></i><i class="w50 thin"></i></div>'.repeat(4) + "</div>";
// 빈 화면 그림 (2026-12-07 디자인 다듬기): 기호 대신 동그라미 안의 선 아이콘. ◷ = 시계(기다림), ⚠ = 느낌표(문제)
const SVG_ATTR = 'viewBox="0 0 24 24" width="40" height="40" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" focusable="false"';
const EMPTY_ICO = {
  "◷": { cls: "", svg: `<svg ${SVG_ATTR}><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>` },
  "⚠": { cls: " warn", svg: `<svg ${SVG_ATTR}><path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4M12 17h.01"/></svg>` },
};
function emptyBox(ico, msg, btn, compact) {
  const e = EMPTY_ICO[ico] || { cls: "", svg: ico };
  return `<div class="empty${compact ? " compact" : ""}"><div class="ico${e.cls}" aria-hidden="true">${e.svg}</div><p>${esc(msg)}</p>${btn || ""}</div>`;
}

function renderTabs() {
  PAGES.forEach((t) => {
    const b = $("t-" + t), on = t === st.tab;
    b.setAttribute("aria-selected", String(on));
    b.tabIndex = on ? 0 : -1;
  });
  $("listMain").setAttribute("aria-labelledby", "t-" + st.tab);
}

function renderList() {
  renderTabs();
  $("roundLabel").textContent = roundLabel(latest()); // 상단 바는 최신 회차 기준
  $("bands").innerHTML = st.status === "ok" && st.offline
    ? `<div class="band info" role="status"><span aria-hidden="true">ⓘ</span><span class="msg">${esc(MSG.M3)}</span></div>`
    : "";
  renderWeatherBand();

  let c = "";
  if (st.status === "loading") {
    c = SKELETON;
  } else if (st.status === "error") {
    c = emptyBox("⚠", MSG.M4, '<button type="button" class="btn btn-primary" id="retry">다시 시도</button>');
  } else {
    const groups = st.status === "ok" ? groupsOf(st.tab) : [];
    const total = groups.reduce((n, g) => n + g.items.length, 0);
    const others = otherLinesOf(latest()); // 다른 분야 한 줄은 최신 회차 것만
    const compact = st.tab === "recommend" && others.length > 0;
    if (!total && st.tab !== "today" && settingsPending()) {
      // 내 분야를 확인하는 중 (처음 여는 순간 잠깐)
      c = SKELETON;
    } else if (!total && st.tab !== "today" && settingsMissing()) {
      // 관심·추천 탭인데 분야를 아직 안 골랐으면 M5 + "분야 고르기" → S01 (04 3장 흐름, FR-01-7)
      c = emptyBox("◷", `다음 뉴스는 ${nextArrivalHour()}시에 도착해요`, '<button type="button" class="btn btn-primary" id="pickBtn">분야 고르기</button>', compact);
    } else if (!total && st.tab !== "today" && !mySettings()) {
      // 분야를 읽지 못함 (인터넷 없음·권한 거부) - S01 에 가두지 않고 안내만
      c = emptyBox("⚠", MSG.M10, "", compact);
    } else if (!total && st.tab !== "today") {
      // 같은 날 어느 회차에도 내 분야 기사가 없음 → M25 (2026-11-27, 7·12·19시 중 다음 시각)
      c = emptyBox("◷", MSG.M25(nextArrivalHour()), "", compact);
    } else if (!total) {
      // M5 는 오늘 모든 회차에서 이 탭 기사가 0개일 때만
      c = emptyBox("◷", `다음 뉴스는 ${nextArrivalHour()}시에 도착해요`, "", false);
    } else {
      const card = (a, past) =>
        `<li><a class="card${past ? " past" : ""}" draggable="false" href="#/article/${encodeURIComponent(a.articleId)}" data-id="${esc(a.articleId)}">` +
        badgeRow(a) + `<span class="hook">${esc(a.hookLine || a.title)}</span><span class="ttl">${esc(a.title)}</span></a></li>`;
      groups.forEach((g, i) => {
        if (!g.items.length) return;
        if (i === 0) { c += '<ul class="list">' + g.items.map((a) => card(a, false)).join("") + "</ul>"; return; }
        // 같은 날 앞 회차: 작은 구분선 + 흐린 칸 (04 S02, 2026-11-11)
        const hid = "sep-" + i;
        const when = kstClock(g.ed.createdAt);
        c += `<section class="past-round" aria-labelledby="${hid}"><h2 class="round-sep" id="${hid}">` +
          `<span class="nm">${esc(slotName(g.ed))} 뉴스</span>${when ? `<span class="when">${esc(when)} 도착</span>` : ""}</h2>` +
          '<ul class="list past">' + g.items.map((a) => card(a, true)).join("") + "</ul></section>";
      });
    }
    // 다른 분야 한 줄 - 추천 뉴스 탭 아래에만 (FR-01-9). 비어 있으면 칸 전체 숨김 (06 3-7)
    if (st.tab === "recommend" && others.length) {
      c += '<section class="other" aria-labelledby="otherTitle"><h2 id="otherTitle" class="other-title">다른 분야 한 줄</h2><ul class="other-list">';
      others.slice(0, 8).forEach((o) => {
        const u = safeUrl(o.url);
        if (!u) return;
        const cat = CAT_NAME[o.category] || o.category || "";
        c += `<li><a class="other-item" href="${esc(u)}" target="_blank" rel="noopener noreferrer" draggable="false">` +
          `<span class="cat">${esc(cat)}</span><span class="ohook">${esc(o.hookLine || o.articleTitle)}</span>` + badgeRow(o) +
          `<span class="ext" aria-label="원문 기사 새 탭에서 열기">↗</span></a></li>`;
      });
      c += "</ul></section>";
    }
  }
  const lc = $("listContent");
  lc.innerHTML = c;
  if (animNext && c !== SKELETON) { lc.classList.remove("rise"); void lc.offsetWidth; lc.classList.add("rise"); animNext = false; }
  const r = $("retry");
  if (r) r.addEventListener("click", () => load());
  const pb = $("pickBtn");
  if (pb) pb.addEventListener("click", () => { history.pushState({ fromList: true }, "", "#/pick"); route(); });
}

// S02 바닥 날씨 띠 (FR-01-10): 세 탭 모두, 최신 회차 weather 가 없으면 숨김
function renderWeatherBand() {
  const band = $("wxBand");
  const w = st.status === "ok" ? weatherOf(latest()) : null;
  band.hidden = !w;
  if (!w) return;
  $("wxIco").textContent = SKY[w.sky];
  $("wxLine").textContent = w.line;
  // 2026-11-27: 띠를 키우면서 날씨 기사 제목도 한 줄 더 보여 줌 (한 줄과 같으면 숨김)
  const sub = (w.title || "").replace(/^오늘\s*날씨\s*[:：]\s*/, "");
  $("wxSub").textContent = sub && sub !== w.line ? sub : "";
  $("wxSub").hidden = !$("wxSub").textContent;
  band.setAttribute("aria-label", `${WEATHER_PAGE}: ${w.line}. 눌러서 자세히 보기`);
}

let animNext = true; // 다음 목록 그리기에서 카드가 차례로 떠오르게 (첫 화면·탭 바꿈)
function setTab(t, fromUser) {
  if (PAGES.indexOf(t) < 0) t = "today";
  if (t !== st.tab) animNext = true;
  st.tab = t;
  renderList();
  $("listMain").scrollTop = 0;
  if (fromUser) history.replaceState(history.state, "", "#/list/" + t);
}

// ================= S03 종합 기사 =================
// 본문 속 어려운 단어: 처음 나온 곳에만 밑줄 (06 3-5). 본문에 [[단어]] 표시가 있으면 괄호만 걷어 내고 같은 규칙으로 처리.
function bodyHtml(body, words) {
  const text = String(body || "").replace(/\[\[(.+?)\]\]/g, "$1");
  const paras = text.split(/\n+/).map((s) => s.trim()).filter(Boolean);
  const used = new Set();
  return paras.map((p) => {
    const ranges = [];
    (words || []).forEach((w, i) => {
      if (used.has(i) || !w || !w.word) return;
      let from = 0, idx;
      while ((idx = p.indexOf(w.word, from)) >= 0) {
        const end = idx + w.word.length;
        if (!ranges.some((r) => idx < r.end && end > r.start)) { ranges.push({ start: idx, end, i }); used.add(i); break; }
        from = idx + 1;
      }
    });
    ranges.sort((a, b) => a.start - b.start);
    let html = "", pos = 0;
    ranges.forEach((r) => {
      html += esc(p.slice(pos, r.start));
      html += `<button type="button" class="term" data-i="${r.i}" aria-haspopup="dialog" aria-expanded="false">${esc(p.slice(r.start, r.end))}</button>`;
      pos = r.end;
    });
    html += esc(p.slice(pos));
    return `<p>${html}</p>`;
  }).join("");
}

let current = null; // 지금 보고 있는 기사
let recordedId = null; // 이번에 열었을 때 이미 기록한 기사
function renderArticle(id) {
  const m = $("articleMain");
  if (st.status === "loading") {
    $("pageName").textContent = PAGE_NAME[pageOfId(id)];
    m.innerHTML = '<div class="loading" role="status"><div class="spinner" aria-hidden="true"></div>불러오는 중</div>';
    return;
  }
  const hit = findArticle(id);
  const A = hit && hit.a;
  if (!A) {
    // M7 안내 띠를 띄우고 그 기사가 속한 페이지 목록으로 (04 S03 빈·오류 상태)
    current = null;
    snack(MSG.M7);
    location.replace("#/list/" + pageOfId(id));
    return;
  }
  current = A;
  // 읽은 기사 기록 (S05) - 이 화면을 연 순간 1번
  if (recordedId !== id) { recordedId = id; recordView(A, hit.ed); }
  $("pageName").textContent = PAGE_NAME[A.page] || "";
  let h = "<article>";
  h += `<h1 class="hook-lg">${esc(A.hookLine || A.title)}</h1>`;
  // 주의 뱃지 + 뜻 설명 한 줄 (FR-02-9, 문구는 앱에 고정)
  const bl = badgesOf(A);
  if (bl.length) {
    h += '<ul class="badge-notes" aria-label="주의 표시">' + bl.map(([k, name, desc]) =>
      `<li><span class="bdg bdg-${k}">${esc(name)}</span><span class="desc">${esc(desc)}</span></li>`).join("") + "</ul>";
  }
  if (!A.sensitive) h += `<p class="notice">${esc(MSG.M1)}</p>`; // 조심할 기사면 과장 안내 숨김 (04 v1.5)
  h += `<h2 class="headline">${esc(A.title)}</h2>`;
  h += `<div class="text">${bodyHtml(A.body, A.words)}</div>`;
  if (A.conclusion) h += `<section class="conclusion" aria-label="한 줄 결론"><span class="lbl">결론</span><p>${esc(A.conclusion)}</p></section>`;
  h += sourcesHtml(A.sources);
  h += "</article>";
  m.innerHTML = h;
  m.scrollTop = 0;
}

// ================= S06 오늘의 날씨 (S03 틀 재사용, FR-01-10) =================
// 제목·본문·출처만. 과장 안내·결론·어려운 단어 없음. 읽은 기사 기록(S05)에 넣지 않음
function renderWeather() {
  const m = $("articleMain");
  $("pageName").textContent = WEATHER_PAGE;
  current = null;
  if (st.status === "loading") {
    m.innerHTML = '<div class="loading" role="status"><div class="spinner" aria-hidden="true"></div>불러오는 중</div>';
    return;
  }
  const W = weatherOf(latest());
  if (!W) {
    snack(MSG.M7);
    location.replace("#/list/" + st.tab);
    return;
  }
  let h = '<article class="weather">';
  h += `<h1 class="hook-lg"><span class="wx-ico" aria-hidden="true">${SKY[W.sky]}</span>${esc(W.title)}</h1>`;
  h += `<div class="text">${bodyHtml(W.body, [])}</div>`;
  h += sourcesHtml(W.sources);
  h += "</article>";
  m.innerHTML = h;
  m.scrollTop = 0;
}

// 출처 목록 (최대 5개, http/https 만 링크) - S03·S06 공통
function sourcesHtml(list) {
  let h = "";
  const srcs = (list || []).slice(0, 5);
  if (srcs.length) {
    h += '<section class="sources" aria-labelledby="srcH"><h3 id="srcH">출처</h3><ul>';
    srcs.forEach((s) => {
      const u = safeUrl(s.url);
      const inner = `<span class="press">${esc(s.press)}</span><span aria-hidden="true">·</span><span class="t">${esc(s.title)}</span>`;
      h += u
        ? `<li><a href="${esc(u)}" target="_blank" rel="noopener noreferrer" aria-label="${esc(s.press)} · ${esc(s.title)} (새 탭에서 원문 열기)">${inner}<span class="ext" aria-hidden="true">↗</span></a></li>`
        : `<li><a>${inner}</a></li>`;
    });
    h += "</ul></section>";
  }
  return h;
}

// ================= S05 읽은 기사 (최근 7일) =================
function dayTitle(t) {
  const today = kstDay(new Date().toISOString());
  const yest = kstDay(new Date(Date.now() - 86400000).toISOString());
  const d = kstDay(new Date(t).toISOString());
  if (d === today) return "오늘";
  if (d === yest) return "어제";
  return `${+d.slice(5, 7)}월 ${+d.slice(8, 10)}일`;
}
let confirmClear = false;
function renderHistory() {
  const items = listHistory();
  let h = "";
  if (!items.length) {
    h = emptyBox("◷", MSG.M13, "") + `<p class="hist-note">${esc(MSG.M14)}</p>`;
  } else {
    let day = null, n = 0;
    items.forEach((x) => {
      const dt = dayTitle(x.viewedAt);
      if (dt !== day) {
        if (day !== null) h += "</ul></section>";
        day = dt; n++;
        h += `<section class="hist-day" aria-labelledby="hd-${n}"><h2 class="round-sep" id="hd-${n}"><span class="nm">${esc(dt)}</span></h2><ul class="list">`;
      }
      const a = x.article;
      const meta = [PAGE_NAME[a.page], x.edition && x.edition.slot ? `${slotName(x.edition)} 뉴스` : ""].filter(Boolean).join(" · ");
      h += `<li><a class="card" draggable="false" href="#/article/${encodeURIComponent(a.articleId)}" data-id="${esc(a.articleId)}">` +
        badgeRow(a) + `<span class="hook">${esc(a.hookLine || a.title)}</span><span class="ttl">${esc(a.title)}</span>` +
        (meta ? `<span class="meta">${esc(meta)}</span>` : "") + "</a></li>";
    });
    h += "</ul></section>";
    h += '<div class="hist-foot">' + (confirmClear
      ? '<p class="confirm-q" role="alert">읽은 기사 기록을 모두 지울까요?</p><div class="confirm-row">' +
        '<button type="button" class="btn btn-ghost" id="clearNo">취소</button><button type="button" class="btn btn-danger" id="clearYes">지우기</button></div>'
      : '<button type="button" class="btn btn-ghost" id="clearAsk">기록 전체 지우기</button>') +
      `<p class="hist-note">${esc(MSG.M14)}</p></div>`;
  }
  $("histMain").innerHTML = h;
}

// ================= 화면 이동 (해시 주소) =================
let listScroll = 0;
function parseHash() {
  const h = location.hash.replace(/^#\/?/, "");
  const [kind, ...rest] = h.split("/");
  const arg = decodeURIComponent(rest.join("/"));
  if (kind === "article" && arg) return { view: "article", id: arg };
  if (kind === "weather") return { view: "weather" };
  if (kind === "history") return { view: "history" };
  if (kind === "settings") return { view: "settings" };
  if (kind === "pick") return { view: "pick", redo: arg === "redo" };
  return { view: "list", tab: PAGES.indexOf(arg) >= 0 ? arg : null };
}

// S06 오늘의 날씨는 S03 틀(#s03)을 같이 씀
const SCREEN = { list: "s02", article: "s03", weather: "s03", history: "s05", settings: "s04", pick: "s01" };
let afterPick = null; // S01 저장 직후 S02 로 돌아갈 때 { m9 }
let lastPickKey = "";
// 화면 넘김 움직임 (2026-12-07): 안쪽 화면은 오른쪽에서 살짝 밀려 들어오고, 돌아갈 때는 왼쪽에서 들어옴
const DEPTH = { list: 0, settings: 1, article: 1, weather: 1, history: 2, pick: 2 };
let shownView = null;
function showOnly(view) {
  const on = SCREEN[view];
  ["s01", "s02", "s03", "s04", "s05"].forEach((s) => { $(s).hidden = s !== on; });
  if (shownView && shownView !== view) {
    const el = $(on);
    el.classList.remove("enter-fwd", "enter-back");
    void el.offsetWidth; // 같은 움직임을 다시 시작하려고 한 번 그리게 함
    el.classList.add(DEPTH[view] >= DEPTH[shownView] ? "enter-fwd" : "enter-back");
  }
  shownView = view;
}

function route() {
  closeSheetUI();
  const r = parseHash();
  if (r.view !== "article") recordedId = null;
  if (!$("s02").hidden) listScroll = $("listMain").scrollTop;
  const pickKey = r.view === "pick" ? (r.redo ? "redo" : "first") : "";
  const wasPick = lastPickKey;
  lastPickKey = pickKey;
  if (r.view !== "list") current = r.view === "article" ? current : null;
  if (r.view === "article") {
    showOnly("article");
    renderArticle(r.id);
    $("backBtn").focus({ preventScroll: true });
  } else if (r.view === "weather") {
    showOnly("weather");
    renderWeather();
    $("backBtn").focus({ preventScroll: true });
  } else if (r.view === "history") {
    showOnly("history");
    renderHistory();
    $("histBack").focus({ preventScroll: true });
  } else if (r.view === "settings") {
    confirmClear = false;
    showOnly("settings");
    showSettings();
  } else if (r.view === "pick") {
    showOnly("pick");
    if (wasPick !== pickKey) showPick(r.redo); // 같은 S01 안에서 다시 불린 경우는 진행 상태 유지
  } else {
    current = null;
    confirmClear = false;
    showOnly("list");
    if (afterPick) {
      // 분야 저장 직후: 오늘의 화제 탭 (+ 다시 고르기였으면 M9 안내) (04 S01 동작, Q6)
      const p = afterPick;
      afterPick = null;
      if (r.tab !== "today") history.replaceState(history.state, "", "#/list/today");
      setTab("today");
      if (p.m9) snack(M9);
      return;
    }
    const tab = r.tab || st.tab;
    if (tab !== st.tab || !$("listContent").innerHTML) setTab(tab);
    else { renderList(); $("listMain").scrollTop = listScroll; } // 분야 고르기 버튼 등 다시 그림
  }
}

// S01 저장 성공 → S02 (첫 실행·다시 고르기 모두 오늘의 화제 탭)
function afterPickSaved(redo) {
  afterPick = { m9: !!redo };
  const s = history.state || {};
  if (s.fromSettings && s.listBehind) history.go(-2); // S02 → ⚙ → S04 → S01 로 왔으면 기록을 S02 까지 되돌림
  else if (s.fromList) history.back();
  else location.replace("#/list/today");
}

function goBack() {
  if (history.state && (history.state.fromList || history.state.fromHist)) { history.back(); return; }
  // 날씨 화면에 바로 들어온 경우: 보던 탭 목록으로
  if (parseHash().view === "weather") { location.replace("#/list/" + st.tab); return; }
  // 알림 등으로 바로 들어온 경우: 그 기사가 속한 탭 목록으로 (04 Q7)
  const page = current ? current.page : pageOfId(parseHash().id);
  location.replace("#/list/" + page);
}

// ================= 데이터 읽기 =================
async function load(isRefresh) {
  if (!isRefresh && st.status !== "ok") { st.status = "loading"; refresh(); }
  try {
    const res = await loadTodayEditions();
    st.editions = res.editions;
    st.offline = res.offline;
    st.status = res.editions.length ? "ok" : "empty";
  } catch (e) {
    console.warn("[뉴스 봐] 불러오기 실패:", e && e.message);
    if (!st.editions.length) st.status = "error";
    else { st.offline = true; st.status = "ok"; } // 기사 화면을 "불러오는 중"으로 열었던 경우도 풀어 줌
  }
  refresh();
}
function refresh() {
  renderList();
  const r = parseHash();
  if (r.view === "article") renderArticle(r.id);
  if (r.view === "weather") renderWeather();
}

// ================= 단어 해설 창 =================
let lastTerm = null;
function openSheet(btn) {
  if (!current) return;
  const w = (current.words || [])[+btn.getAttribute("data-i")];
  if (!w) return;
  lastTerm = btn;
  document.querySelectorAll(".term").forEach((x) => x.setAttribute("aria-expanded", String(x === btn)));
  $("sheetWord").textContent = w.word;
  $("sheetDesc").textContent = w.explanation || "";
  const sh = $("sheet");
  sh.style.transform = "";
  sh.classList.add("show");
  $("scrim").classList.add("show");
  sh.setAttribute("aria-hidden", "false");
  // 휴대폰 뒤로 가기로도 닫히게 (04 Q14) - 같은 주소로 기록 1칸 추가
  if (!(history.state && history.state.sheet)) history.pushState({ sheet: true, fromList: !!(history.state && history.state.fromList), fromHist: !!(history.state && history.state.fromHist) }, "", location.href);
  setTimeout(() => $("sheetWord").focus({ preventScroll: true }), 50);
}
function sheetOpen() { return $("sheet").classList.contains("show"); }
function closeSheetUI() {
  if (!sheetOpen()) return false;
  const sh = $("sheet");
  sh.classList.remove("show");
  $("scrim").classList.remove("show");
  sh.style.transform = "";
  sh.setAttribute("aria-hidden", "true");
  document.querySelectorAll(".term").forEach((x) => x.setAttribute("aria-expanded", "false"));
  if (lastTerm && document.body.contains(lastTerm)) lastTerm.focus({ preventScroll: true });
  return true;
}
function closeSheet() {
  if (!sheetOpen()) return;
  if (history.state && history.state.sheet) history.back(); // popstate 에서 닫힘
  else closeSheetUI();
}

// ================= 안내 띠 =================
let snackT = null;
function snack(msg) {
  const s = $("snack");
  s.textContent = msg;
  s.classList.add("show");
  clearTimeout(snackT);
  snackT = setTimeout(() => s.classList.remove("show"), 2800);
}

// ================= 이벤트 연결 =================
function bind() {
  // 탭 누르기 + 키보드 좌우 화살표
  const tabs = document.querySelector(".tabs");
  tabs.addEventListener("click", (e) => { const b = e.target.closest(".tab"); if (b) setTab(b.getAttribute("data-t"), true); });
  tabs.addEventListener("keydown", (e) => {
    const i = PAGES.indexOf(st.tab);
    if (e.key === "ArrowRight") { setTab(PAGES[(i + 1) % 3], true); $("t-" + st.tab).focus(); }
    if (e.key === "ArrowLeft") { setTab(PAGES[(i + 2) % 3], true); $("t-" + st.tab).focus(); }
  });

  // 목록 칸 누르기 → S03 (뒤로 가기가 목록으로 돌아오도록 기록에 표시)
  $("listContent").addEventListener("click", (e) => {
    const a = e.target.closest("a.card");
    if (!a || e.defaultPrevented) return;
    e.preventDefault();
    history.pushState({ fromList: true }, "", "#/article/" + encodeURIComponent(a.getAttribute("data-id")));
    route();
  });

  // 날씨 띠 누르기 → S06 오늘의 날씨 (뒤로 가기가 목록으로 돌아오도록)
  $("wxBand").addEventListener("click", (e) => {
    e.preventDefault();
    history.pushState({ fromList: true }, "", "#/weather");
    route();
  });

  // 좌우 밀기(탭 넘기기, Q11) + 목록 맨 위에서 아래로 당겨 새로고침
  const main = $("listMain"), ptr = $("ptr");
  let drag = null, moved = false;
  const start = (x, y) => { drag = { x, y, top: main.scrollTop <= 0 }; moved = false; };
  const move = (x, y) => {
    if (!drag) return;
    const dx = x - drag.x, dy = y - drag.y;
    if (Math.abs(dx) > 8 || Math.abs(dy) > 8) moved = true;
    if (drag.top && dy > 0 && Math.abs(dy) > Math.abs(dx) && !st.refreshing && main.scrollTop <= 0) {
      ptr.className = "ptr hint";
      ptr.style.height = Math.min(dy * 0.5, 56) + "px";
      ptr.textContent = dy > 110 ? "놓으면 새로고침" : "아래로 당겨 새로고침";
    }
  };
  const end = (x, y) => {
    if (!drag) return;
    const dx = x - drag.x, dy = y - drag.y, wasTop = drag.top;
    drag = null;
    if (Math.abs(dx) > 70 && Math.abs(dx) > Math.abs(dy) * 1.5) {
      const i = PAGES.indexOf(st.tab);
      if (dx < 0 && i < 2) setTab(PAGES[i + 1], true);
      if (dx > 0 && i > 0) setTab(PAGES[i - 1], true);
    }
    if (wasTop && dy > 110 && Math.abs(dy) > Math.abs(dx)) pullRefresh();
    else if (!st.refreshing) ptr.style.height = "0";
  };
  // 휴대폰: touch 이벤트 (스크롤 중에도 계속 들어옴)
  main.addEventListener("touchstart", (e) => { const t = e.touches[0]; start(t.clientX, t.clientY); }, { passive: true });
  main.addEventListener("touchmove", (e) => { const t = e.touches[0]; move(t.clientX, t.clientY); }, { passive: true });
  main.addEventListener("touchend", (e) => { const t = e.changedTouches[0]; end(t.clientX, t.clientY); });
  main.addEventListener("touchcancel", () => { drag = null; if (!st.refreshing) ptr.style.height = "0"; });
  // PC: 마우스 끌기
  main.addEventListener("pointerdown", (e) => { if (e.pointerType === "mouse") start(e.clientX, e.clientY); });
  main.addEventListener("pointermove", (e) => { if (e.pointerType === "mouse") move(e.clientX, e.clientY); });
  main.addEventListener("pointerup", (e) => { if (e.pointerType === "mouse") end(e.clientX, e.clientY); });
  main.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse" && drag) end(e.clientX, e.clientY); });
  // 끌기였으면 칸 누르기로 처리하지 않음
  main.addEventListener("click", (e) => { if (moved) { e.preventDefault(); e.stopPropagation(); moved = false; } }, true);

  async function pullRefresh() {
    if (st.refreshing) return;
    st.refreshing = true;
    ptr.className = "ptr";
    ptr.innerHTML = '<div class="spinner" aria-hidden="true"></div>';
    ptr.style.height = "52px";
    await load(true);
    st.refreshing = false;
    ptr.style.height = "0";
    ptr.innerHTML = "";
  }

  // (2026-11-16) 상단 바 기록 버튼은 없앰 - S05 는 S04 설정 "기록" 줄에서 엶 (settings-ui.js)
  // S05: 칸 누르기 → S03 (뒤로 가기 시 S05로), 뒤로, 전체 지우기(확인 한 번)
  $("histMain").addEventListener("click", (e) => {
    const a = e.target.closest("a.card");
    if (a) {
      e.preventDefault();
      history.pushState({ fromHist: true }, "", "#/article/" + encodeURIComponent(a.getAttribute("data-id")));
      route();
      return;
    }
    const b = e.target.closest("button");
    if (!b) return;
    if (b.id === "clearAsk") { confirmClear = true; renderHistory(); $("clearNo").focus(); }
    if (b.id === "clearNo") { confirmClear = false; renderHistory(); $("clearAsk").focus(); }
    if (b.id === "clearYes") { confirmClear = false; clearHistory(); renderHistory(); snack("읽은 기사 기록을 지웠어요"); $("histBack").focus(); }
  });
  $("histBack").addEventListener("click", () => {
    if (history.state && (history.state.fromList || history.state.fromSettings)) { history.back(); return; }
    location.replace("#/list/" + st.tab);
  });

  // S03
  $("backBtn").addEventListener("click", goBack);
  $("articleMain").addEventListener("click", (e) => { const t = e.target.closest(".term"); if (t) openSheet(t); });
  $("scrim").addEventListener("click", closeSheet);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeSheet(); });

  // 해설 창 아래로 끌어내려 닫기 (Q14)
  const sh = $("sheet");
  let dy0 = null;
  sh.addEventListener("pointerdown", (e) => { dy0 = e.clientY; sh.classList.add("dragging"); try { sh.setPointerCapture(e.pointerId); } catch (_) {} });
  sh.addEventListener("pointermove", (e) => { if (dy0 === null) return; sh.style.transform = "translateY(" + Math.max(0, e.clientY - dy0) + "px)"; });
  const up = (e) => {
    if (dy0 === null) return;
    const d = e.clientY - dy0;
    dy0 = null;
    sh.classList.remove("dragging");
    if (d > 70) closeSheet(); else sh.style.transform = "";
  };
  sh.addEventListener("pointerup", up);
  sh.addEventListener("pointercancel", up);

  // 뒤로 가기: 해설 창이 열려 있으면 닫기만, 주소가 바뀌면 화면 이동
  window.addEventListener("popstate", () => { if (sheetOpen() && parseHash().view === "article") closeSheetUI(); });
  window.addEventListener("hashchange", route);

  // 앱으로 돌아올 때마다 최신 회차 다시 읽기 (FR-01-7 "앱을 열 때마다")
  let hiddenAt = 0;
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) hiddenAt = Date.now();
    else if (hiddenAt && Date.now() - hiddenAt > 60000) load(true);
  });
  window.addEventListener("online", () => { if (st.offline || st.status === "error") load(true); });

  // UID 보기: 주소에 ?uid=1 이거나, 앱 이름 줄을 3초 안에 5번 누르기 (홈 화면 앱은 주소를 바꿀 수 없어서)
  let taps = [];
  $("appTitle").addEventListener("click", () => {
    const now = Date.now();
    taps = taps.filter((t) => now - t < 3000).concat(now);
    if (taps.length >= 5) { taps = []; toggleUid(); }
  });
}

// ================= 시연 모드 표시 · UID =================
async function toggleUid(forceOn) {
  const el = $("uidLine");
  if (!forceOn && !el.hidden) { el.hidden = true; return; }
  el.hidden = false;
  if (mode !== "firebase") { el.textContent = "UID: 시연 모드라 없음"; return; }
  el.textContent = "UID 확인 중…";
  try {
    const uid = await getUid();
    el.textContent = "UID: " + (uid || "없음");
  } catch (e) {
    el.textContent = "UID를 확인하지 못했어요";
  }
}

// ================= 시작 =================
function init() {
  $("modeTag").hidden = mode !== "sample";
  bind();
  initSettingsUI({ snack, route, goList: () => location.replace("#/list/" + st.tab), afterSaved: afterPickSaved, changed: refresh });
  pruneHistory(); // 7일 지난 읽은 기사 기록 자동 삭제 (S05)
  initPush($("pushBand"), snack); // S02 위 알림 배너 + 앱을 열 때 구독 확인 (FR-04-1, 2026-11-12)
  const r = parseHash();
  // 보관본이 있으면 먼저 보여주고(빠른 첫 화면), 뒤에서 오늘 회차들을 읽어 바꿈.
  // 단 알림을 눌러 기사로 바로 들어왔는데 그 기사가 보관본에 없으면, 새로 읽을 때까지 "불러오는 중"
  // (옛 보관본만 보고 M7 "기사를 불러오지 못했어요"를 띄우지 않게 - 새로 읽은 같은 날 회차들에서 다시 찾음, 2026-11-27)
  const cached = peekCache();
  if (cached) {
    st.editions = cached;
    const miss = r.view === "article" && !cached.some((ed) => (ed.articles || []).some((a) => a.articleId === r.id));
    st.status = miss ? "loading" : "ok";
  }
  if (r.view === "list" && r.tab) st.tab = r.tab;
  if (!location.hash) history.replaceState(null, "", "#/list/" + st.tab);
  // 분야를 아직 안 골랐으면 S01 (FR-01-1) - 처음 들어온 사람은 S02 를 거치지 않고 바로 S01.
  // 읽기 실패(권한 거부·인터넷 없음)면 S02 그대로. 첫 화면을 그리기 전에 불러야 S02 가 번쩍 보이지 않음
  checkFirstRun(() => parseHash().view === "list");
  route();
  load(!!cached);
  if (new URLSearchParams(location.search).get("uid") === "1") toggleUid(true);

  if ("serviceWorker" in navigator && location.protocol !== "file:") {
    // 알림을 눌렀는데 이 창을 옮기지 못했을 때 서비스 워커가 보내는 주소 (sw.js notificationclick, FR-04-3)
    navigator.serviceWorker.addEventListener("message", (e) => {
      const d = e.data || {};
      if (d.type !== "newsbwa:open") return;
      try {
        const u = new URL(String(d.url), location.href);
        if (u.origin === location.origin && u.href !== location.href) location.href = u.href;
      } catch (x) { /* 이상한 주소는 무시 */ }
    });
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("sw.js").catch((e) => console.warn("[뉴스 봐] 서비스 워커 등록 실패:", e && e.message));
    });
  }
}
init();
