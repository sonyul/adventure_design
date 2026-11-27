"""요즘 화제 키워드 모으기 - A7 구글 트렌드 + 사용자가 직접 적는 trends.txt (FR-03-4).

한 줄을 쓸 때 AI가 "요즘 유행"과 기사를 자연스럽게 엮을 수 있게 재료로만 건넨다.
엮을지 말지·사건사고 키워드 거르기는 AI 지시문 규칙이 맡는다 (07 3-3).
"""
from __future__ import annotations

import xml.etree.ElementTree as ET

import requests

import config

HT = "{https://trends.google.com/trending/rss}"


def fetch_google_trends() -> list[dict]:
    """구글 트렌드 한국 급상승 검색어 RSS (키 필요 없음). 키워드마다 관련 뉴스 제목 몇 개를 붙인다."""
    r = requests.get(config.TRENDS_RSS_URL, timeout=config.HTTP_TIMEOUT_SEC,
                     headers={"User-Agent": "Mozilla/5.0"})
    r.raise_for_status()
    root = ET.fromstring(r.content)
    out: list[dict] = []
    for item in root.iter("item"):
        kw = " ".join((item.findtext("title") or "").split())
        if not kw:
            continue
        news = [" ".join((n.findtext(HT + "news_item_title") or "").split())
                for n in item.findall(HT + "news_item")]
        out.append({"keyword": kw, "about": [t for t in news if t][: config.TRENDS_NEWS_PER],
                    "from": "google"})
        if len(out) >= config.TRENDS_MAX:
            break
    return out


def load_user_trends() -> list[dict]:
    """prompts/trends.txt: 한 줄에 '키워드 | 설명'. '#' 줄과 빈 줄은 뺀다. 파일이 없으면 빈 목록."""
    path = config.PROMPTS_DIR / config.TRENDS_FILE
    if not path.exists():
        return []
    out: list[dict] = []
    for ln in path.read_text(encoding="utf-8").splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("#"):
            continue
        kw, _, about = ln.partition("|")
        kw, about = kw.strip(), about.strip()
        if kw:
            out.append({"keyword": kw, "about": [about] if about else [], "from": "user"})
    return out


def merge_trends(user: list[dict], google: list[dict]) -> list[dict]:
    """직접 적은 것 먼저, 같은 키워드는 한 번만."""
    seen: set[str] = set()
    out: list[dict] = []
    for t in user + google:
        if t["keyword"] not in seen:
            seen.add(t["keyword"])
            out.append(t)
    return out
