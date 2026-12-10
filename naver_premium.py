"""Naver Premium Contents scraper helpers for webscrapall.

contents.premium.naver.com 채널의 전체(또는 카테고리별) 콘텐츠 목록을
무한 스크롤로 수집하고, 각 글을 A4 PDF 로 저장하기 위한 모듈입니다.
"""

from datetime import datetime
import re
from urllib.parse import parse_qs, urlencode, urlsplit

from webscrap import AccessRequired

PREMIUM_HOST = "contents.premium.naver.com"
PREMIUM_BASE = "https://contents.premium.naver.com"

PREMIUM_CONTENT_SELECTOR = ", ".join([
    "#_SE_VIEWER_CONTENT",
    ".se-main-container",
    ".viewer_paywall",
])

PREMIUM_PRINT_CSS_BASE = """
header, .header, [role="banner"], [role="progressbar"],
.scroll_progress, .viewer_util, .viewer_btn_area, .viewer_floating_bar,
#_SUBSCRIPTION_PROMOTION_LAYER, #_PROMOTION_CONTENT_LAYER,
._GRID_TEMPLATE_COLUMN_OUTSIDE,
.viewer_tag_wrap, .viewer_author_wrap, .viewer_related_wrap,
.viewer_bottom_wrap, .seller_info, footer, [role="contentinfo"],
.u_likeit_module, .viewer_reaction_wrap {
    display: none !important;
}
html, body { background: #fff !important; }
.container_content, #_SE_VIEWER_CONTENT, .se-viewer, .se-main-container {
    width: 100% !important;
    max-width: 100% !important;
    margin: 0 auto !important;
}
#_SE_VIEWER_CONTENT img, .se-main-container img {
    max-width: 100% !important;
    height: auto !important;
}
img, table, tr, .se-module {
    break-inside: avoid;
    page-break-inside: avoid;
}
"""

PREMIUM_PRINT_CSS_COMMENTS_HIDDEN = """
.comment_u_cbox_wrap, #_COMMENT_POLICY_HOLDER, .u_cbox {
    display: none !important;
}
"""


class PremiumError(RuntimeError):
    pass


def is_premium_url(url):
    host = (urlsplit(url or "").hostname or "").lower()
    return host == PREMIUM_HOST


def premium_print_css(with_comments=False):
    if with_comments:
        return PREMIUM_PRINT_CSS_BASE
    return PREMIUM_PRINT_CSS_BASE + PREMIUM_PRINT_CSS_COMMENTS_HIDDEN


def parse_premium_target(url):
    """네이버 프리미엄콘텐츠 주소를 해석한다.

    지원 주소:
      - https://contents.premium.naver.com/{cp}/{channel}
      - https://contents.premium.naver.com/{cp}/{channel}/contents
      - https://contents.premium.naver.com/{cp}/{channel}/contents?categoryId=...
      - https://contents.premium.naver.com/{cp}/{channel}/contents/{content_id}
    """
    parts = urlsplit((url or "").strip())
    if (parts.hostname or "").lower() != PREMIUM_HOST:
        return {}
    segments = [seg for seg in parts.path.split("/") if seg]
    if len(segments) < 2:
        return {}
    cp_id, channel_id = segments[0], segments[1]
    if cp_id in {"ch", "my", "search", "notice"}:
        return {}
    query = parse_qs(parts.query)
    category_id = (query.get("categoryId") or [None])[0]
    stype = (query.get("stype") or [None])[0]
    content_id = None
    if len(segments) >= 4 and segments[2] == "contents":
        content_id = segments[3]
    return {
        "cp_id": cp_id,
        "channel_id": channel_id,
        "category_id": category_id,
        "stype": stype,
        "content_id": content_id,
    }


def build_premium_list_url(target, sort_by="TIME"):
    base = f"{PREMIUM_BASE}/{target['cp_id']}/{target['channel_id']}/contents"
    params = {}
    if target.get("category_id"):
        params["categoryId"] = target["category_id"]
    if target.get("stype") == "oldest" or str(sort_by).upper() == "OLDEST":
        params["stype"] = "oldest"
    if not params:
        return base
    return f"{base}?{urlencode(params)}"


def parse_premium_date(text):
    """'2026.12.10.' 또는 '2026.12.10. 오후 8:44' 에서 날짜를 파싱한다."""
    match = re.search(r"(\d{4})\.(\d{1,2})\.(\d{1,2})", text or "")
    if not match:
        return None
    try:
        return datetime(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def premium_folder_name(channel_name, category_name, target, sanitize_fn):
    left = sanitize_fn(channel_name or target["channel_id"], 40)
    if category_name and category_name not in {"전체 콘텐츠", "전체"}:
        right = sanitize_fn(category_name, 40)
        return f"{left}_{right}"
    return left


def extract_premium_items_from_dom(raw_items):
    """브라우저 DOM 에서 읽은 딕셔너리 목록을 표준 게시글 목록으로 정규화한다."""
    seen = set()
    articles = []
    for raw in raw_items:
        href = (raw.get("href") or "").strip()
        match = re.search(r"/contents/([A-Za-z0-9_-]+)", href)
        if not match:
            continue
        content_id = match.group(1)
        if content_id in seen:
            continue
        seen.add(content_id)
        title = re.sub(r"\s+", " ", (raw.get("title") or "")).strip() or f"content_{content_id}"
        url = href if href.startswith("http") else f"{PREMIUM_BASE}{href}"
        articles.append({
            "id": content_id,
            "title": title,
            "written_at": parse_premium_date(raw.get("date") or ""),
            "url": url,
            "category": (raw.get("category") or "").strip(),
            "locked": bool(raw.get("locked")),
        })
    return articles


def collect_premium_articles(page, target, limit=0, sort_by="TIME", log=None):
    """무한 스크롤을 내리며 채널(또는 카테고리)의 모든 글 목록을 모은다."""
    list_url = build_premium_list_url(target, sort_by=sort_by)
    response = page.goto(list_url, wait_until="domcontentloaded", timeout=60000)
    if response is not None and response.status >= 400:
        raise PremiumError(f"목록 페이지를 열지 못했습니다 (HTTP {response.status}): {list_url}")
    host = (urlsplit(page.url).hostname or "").lower()
    if host in {"nid.naver.com", "login.naver.com"}:
        raise AccessRequired("네이버 로그인이 필요합니다. open-chrome.ps1 로 연 Chrome 에서 로그인하세요.")
    try:
        page.wait_for_selector("li.content_item, .content_list, h2.header_title", timeout=15000)
    except Exception:
        pass
    page.wait_for_timeout(800)

    meta = page.evaluate("""() => {
        const ch = document.querySelector('h2.header_title, .header_title');
        const heading = document.querySelector('h3');
        const catTitle = heading ? heading.innerText.replace(/[\\d,]+\\s*$/, '').trim() : '';
        return {
            channelName: ch ? ch.innerText.trim() : '',
            categoryName: catTitle,
        };
    }""")

    prev_count = -1
    stable_rounds = 0
    raw_items = []
    while True:
        raw_items = page.evaluate("""() => {
            return Array.from(document.querySelectorAll('li.content_item')).map(li => {
                const a = li.querySelector('a.content_text_link') || li.querySelector('a[href*="/contents/"]');
                const titleEl = li.querySelector('strong.content_title, .content_title');
                const catEl = li.querySelector('a.content_category, .content_category');
                const infoTexts = Array.from(li.querySelectorAll('.content_info_text')).map(el => el.innerText.trim());
                const dateText = infoTexts.find(t => /\\d{4}\\.\\d{1,2}\\.\\d{1,2}/.test(t)) || '';
                const lockEl = li.querySelector('em.content_lock, .content_lock');
                return {
                    href: a ? a.getAttribute('href') : '',
                    title: titleEl ? titleEl.innerText : (a ? a.innerText : ''),
                    category: catEl ? catEl.innerText : '',
                    date: dateText,
                    locked: !!lockEl,
                };
            });
        }""")
        count = len(raw_items)
        if limit and count >= limit:
            break
        if count == prev_count:
            stable_rounds += 1
            if stable_rounds >= 3:
                break
        else:
            stable_rounds = 0
            prev_count = count
            if log and count > 0 and count % 40 == 0:
                log(f"  {count}개 확인...")
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        page.wait_for_timeout(1200)

    articles = extract_premium_items_from_dom(raw_items)
    if limit and len(articles) > limit:
        articles = articles[:limit]
    return articles, meta.get("channelName") or "", meta.get("categoryName") or ""


def is_paywall_blocked(page):
    """미구독 유료 잠금으로 본문이 가려져 있는지 확인한다."""
    return bool(page.evaluate("""() => {
        const paywall = document.querySelector('.viewer_paywall');
        const se = document.querySelector('.se-main-container');
        if (paywall && !se) return true;
        if (paywall && se && se.innerText.trim().length < 80) return true;
        return false;
    }"""))
