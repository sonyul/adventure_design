// 뉴스 봐 - 최근 7일 읽은 기사 기록 (S05, 2026-11-11 사용자 결정)
// 근거: docs/design/04_화면설계서.md S05 / 06_데이터모델_ERD.md 6장 ③
//
// - 저장 위치: 이 브라우저의 localStorage 만 (Firestore 에 쓰지 않음, 기기마다 따로)
// - 기록 시점: S03 종합 기사를 연 순간. 같은 기사를 다시 열면 맨 위로(본 시각 갱신), 중복 저장 안 함
// - 기사 전체 스냅샷을 저장 → 오늘 목록에서 사라진 기사도 인터넷 없이 다시 열 수 있음
// - 7일 지난 기록은 앱을 열 때 자동 삭제, 최대 100개 (용량 보호)
// - 보관이 막힌 브라우저(사파리 개인 정보 보호 모드 등)에서는 조용히 아무것도 안 함

const KEY = "newsbwa.readHistory.v1";
const KEEP_MS = 7 * 24 * 3600 * 1000;
const MAX_ITEMS = 100;

function readAll() {
  try {
    const raw = localStorage.getItem(KEY);
    const o = raw ? JSON.parse(raw) : null;
    return o && Array.isArray(o.items) ? o.items.filter((x) => x && x.article && x.article.articleId) : [];
  } catch (e) {
    return [];
  }
}

function writeAll(items) {
  try {
    localStorage.setItem(KEY, JSON.stringify({ items }));
    return true;
  } catch (e) {
    // 용량이 모자라면 오래된 절반을 버리고 한 번만 다시 시도
    try {
      localStorage.setItem(KEY, JSON.stringify({ items: items.slice(0, Math.ceil(items.length / 2)) }));
      return true;
    } catch (e2) { return false; }
  }
}

// 7일 지난 기록·상한 넘는 기록 정리 (앱을 열 때 1번)
export function pruneHistory(now) {
  const t = now || Date.now();
  const all = readAll();
  const kept = all.filter((x) => t - (x.viewedAt || 0) < KEEP_MS).slice(0, MAX_ITEMS);
  if (kept.length !== all.length) writeAll(kept);
}

// 기사 1개 기록 (같은 articleId 는 맨 위로 올리고 본 시각 갱신)
export function recordView(article, edition) {
  if (!article || !article.articleId) return;
  const snap = {
    articleId: article.articleId,
    page: article.page,
    hookLine: article.hookLine,
    title: article.title,
    body: article.body,
    conclusion: article.conclusion,
    words: article.words || [],
    sources: article.sources || [],
    sensitive: !!article.sensitive
  };
  // 주의 뱃지 (FR-02-9, 2026-11-19) - 기사에 있을 때만 저장. 옛 기록에는 없음 → 화면에서 생략
  if (Array.isArray(article.badges)) snap.badges = article.badges.slice(0, 4);
  const ed = { slot: (edition && edition.slot) || "", createdAt: (edition && edition.createdAt) || "" };
  const old = readAll().filter((x) => x.article.articleId !== article.articleId);
  const prev = readAll().find((x) => x.article.articleId === article.articleId);
  // 기록에서 다시 연 경우(edition 정보 없음)에는 처음 저장한 회차 정보를 유지
  const keepEd = edition ? ed : (prev ? prev.edition : ed);
  writeAll([{ viewedAt: Date.now(), edition: keepEd, article: snap }].concat(old).slice(0, MAX_ITEMS));
}

// 최근 본 순서 (맨 앞이 가장 최근)
export function listHistory() {
  const t = Date.now();
  return readAll().filter((x) => t - (x.viewedAt || 0) < KEEP_MS);
}

export function findInHistory(id) {
  const hit = listHistory().find((x) => x.article.articleId === id);
  return hit ? hit.article : null;
}

export function clearHistory() {
  try { localStorage.removeItem(KEY); } catch (e) { /* 무시 */ }
}
