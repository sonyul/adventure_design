// 뉴스 봐 - 큰 분야·깊은 분야 코드 → 화면 이름 (앱용: 이름만, 검색 키워드는 스크립트 쪽에만 있음)
// 근거: docs/design/06_데이터모델_ERD.md 4-8 (큰 분야 10, 깊은 분야 47) / 02_기획서.md 3-1
// 순서 = 표의 순서 = S01 화면 순서. 코드는 바꾸지 않음(이름만 바뀔 수 있음).

export const BIG = [
  { code: "politics", name: "정치", deep: [
    ["politics_gov", "대통령·정부"], ["politics_assembly", "국회·정당"], ["politics_election", "선거"],
    ["politics_northkorea", "북한"], ["politics_diplomacy", "외교·국방"]] },
  { code: "economy", name: "경제", deep: [
    ["economy_finance", "금융·증권"], ["economy_realestate", "부동산"], ["economy_industry", "산업·기업"],
    ["economy_jobs", "취업·창업"], ["economy_living", "생활경제"]] },
  { code: "society", name: "사회", deep: [
    ["society_incident", "사건·사고"], ["society_education", "교육"], ["society_labor", "노동"],
    ["society_law", "법·재판"], ["society_welfare", "복지·인권"]] },
  { code: "world", name: "세계", deep: [
    ["world_us", "미국"], ["world_chinajapan", "중국·일본"], ["world_europe", "유럽"],
    ["world_conflict", "분쟁·중동"], ["world_intl", "국제기구·외교"]] },
  { code: "it", name: "IT·컴퓨터", deep: [
    ["it_ai", "인공지능"], ["it_security", "보안·해킹"], ["it_mobile", "모바일·기기"],
    ["it_internet", "인터넷·플랫폼"], ["it_chip", "반도체"], ["it_game", "게임"]] },
  { code: "science", name: "과학", deep: [
    ["science_space", "우주"], ["science_bio", "생명과학"], ["science_physchem", "물리·화학"],
    ["science_robot", "로봇·공학"], ["science_energy", "에너지"]] },
  { code: "nature", name: "자연·환경", deep: [
    ["nature_climate", "기후변화"], ["nature_weather", "날씨·재난"], ["nature_ecology", "동물·생태"],
    ["nature_pollution", "환경오염"]] },
  { code: "culture", name: "문화·연예", deep: [
    ["culture_screen", "영화·드라마"], ["culture_music", "음악"], ["culture_books", "책·전시"],
    ["culture_travel", "여행"]] },
  { code: "sports", name: "스포츠", deep: [
    ["sports_soccer", "축구"], ["sports_baseball", "야구"], ["sports_ballgames", "농구·배구"],
    ["sports_intl", "국제대회"]] },
  { code: "life", name: "생활·건강", deep: [
    ["life_health", "건강·의학"], ["life_food", "음식"], ["life_fashion", "패션·뷰티"],
    ["life_family", "육아·반려동물"]] }
];

const BIG_BY = {};
const DEEP_BY = {}; // deepCode → { name, big }
BIG.forEach((b) => {
  BIG_BY[b.code] = b;
  b.deep.forEach(([code, name]) => { DEEP_BY[code] = { name, big: b.code }; });
});

// 큰 분야 이름 (모르는 코드면 "")
export function bigName(code) { return BIG_BY[code] ? BIG_BY[code].name : ""; }
// 깊은 분야 이름 (모르는 코드면 "")
export function deepName(code) { return DEEP_BY[code] ? DEEP_BY[code].name : ""; }
// 큰 분야 안의 깊은 분야 목록 [{ code, name }]
export function deepOf(big) {
  return BIG_BY[big] ? BIG_BY[big].deep.map(([code, name]) => ({ code, name })) : [];
}
// 저장 값 검사 (06 3-1): 있는 코드인지, 깊은 분야가 1순위 소속인지, 1·2순위가 다른지
export function validSettings(s) {
  return !!(s && BIG_BY[s.firstCategory] && BIG_BY[s.secondCategory] &&
    s.firstCategory !== s.secondCategory &&
    DEEP_BY[s.deepCategory] && DEEP_BY[s.deepCategory].big === s.firstCategory);
}
