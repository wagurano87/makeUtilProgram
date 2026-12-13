"""Save every post in a Naver Cafe board (menu) to its own PDF under the Google Drive WEBSCRAP folder.

같은 폴더의 webscrap.py 와 **같은 output_folder()** 로 상세 저장 위치를 정합니다.
- 두 도구 모두 구글 드라이브의 '내 드라이브\\WEBSCRAP' 에 저장합니다.
  (구글 드라이브를 찾지 못할 때만 다운로드 폴더\\WEBSCRAP 으로 떨어집니다.)
- 이미 실행 중인, 원격 디버깅이 켜진 Chrome(open-chrome.ps1)의 로그인 상태를 사용합니다.
- 카페·프리미엄콘텐츠 채널별로 하위 폴더를 만듭니다.
- headed Chrome 에서도 PDF 가 만들어지도록 CDP Page.printToPDF 를 사용합니다.
"""

import argparse
import base64
import os
from pathlib import Path
import re
import sys
import time
from datetime import datetime
from urllib.parse import parse_qs, urlsplit

from webscrap import AccessRequired, notify, output_folder
from naver_premium import (
    PREMIUM_CONTENT_SELECTOR,
    PremiumError,
    collect_premium_articles,
    is_paywall_blocked,
    is_premium_url,
    parse_premium_target,
    premium_folder_name,
    premium_print_css,
)

API_ROOT = "https://apis.naver.com/cafe-web"
BOARD_API = API_ROOT + "/cafe-boardlist-api/v1/cafes/{cafe_id}/menus/{menu_id}/articles"
NOTICE_API = API_ROOT + "/cafe-boardlist-api/v1/cafes/{cafe_id}/notices/menus/{menu_id}"
CAFE_API = API_ROOT + "/cafe-cafeinfo-api/v1.0/cafes/{cafe_id}"

# 글 한 편을 여는 주소. 구버전 카페는 이 주소가 iframe(cafe_main)으로 넘겨 주므로
# 실제 본문 주소를 한 번 더 확인한 뒤 PDF 를 만든다.
ARTICLE_URL = "https://cafe.naver.com/f-e/cafes/{cafe_id}/articles/{article_id}"
LOGIN_URL = "https://nid.naver.com/nidlogin.login"

# 목록은 게시판 API 를 먼저 쓰고, 막히면 로그인된 화면에서 직접 긁는다.
PAGE_SIZE = 50
API_HEADERS = {
    "Referer": "https://cafe.naver.com/",
    "Accept": "application/json, text/plain, */*",
}

# 본문이 그려졌는지 확인할 때 쓰는 선택자 (신버전/구버전/에디터별)
CONTENT_SELECTOR = ", ".join([
    ".ArticleContentBox .article_container",
    ".article_container",
    "#user_content",
    ".se-main-container",
    ".ContentRenderer",
    ".article_view",
    "#content",
])

# PDF 에서 메뉴, 광고, 관련 글 같은 껍데기를 걷어내고 본문만 남긴다.
PRINT_CSS_BASE = """
.AdvertArea, [class*="AdvertArea"], [id^="cafe_sdk"], .RelatedArticles,
.article_wrap > *:not(.ArticleContentBox),
.ArticleContentBox > *:not(.article_header):not(.article_container),
.ArticleContentBox > *:not(.article_header):not(.article_container) * { display: none !important; }
.article_footer, .cafe_info, .cafe_head, .gnb, .lnb, #cafe_navi, .cafe_navi {
    display: none !important;
}
html, body { background: #fff !important; }
.article_container img, #user_content img, .se-main-container img {
    max-width: 100% !important; height: auto !important;
}
img, table, tr, .se-module { break-inside: avoid; page-break-inside: avoid; }
"""

# 댓글 영역은 기본으로 빼 둔다 (--with-comments 로 남길 수 있다).
PRINT_CSS_COMMENTS_HIDDEN = """
table.reply, .reply_area, .comment_area, .CommentBox, #comment, .comment_list {
    display: none !important;
}
"""


def print_css(with_comments=False):
    return PRINT_CSS_BASE if with_comments else PRINT_CSS_BASE + PRINT_CSS_COMMENTS_HIDDEN


class CafeError(RuntimeError):
    pass


def target_root(args):
    """저장 루트와 그 근거. --output-dir 이 있으면 그것을 먼저 쓴다."""
    if getattr(args, "output_dir", None):
        return Path(args.output_dir), "--output-dir 옵션"
    return output_folder()


# ---------------------------------------------------------------- 파일 이름/경로

def sanitize_filename(text, limit=80):
    """윈도우에서 쓸 수 없는 문자를 지우고 파일명 길이를 줄인다."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", text or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    return cleaned[:limit].strip(" .") or "post"


def article_filename(article_id, title, written_at=None, limit=80):
    """글번호·날짜·제목으로 파일명을 만든다. 예: 20261208_1132917814_제목.pdf"""
    parts = []
    if written_at is not None:
        parts.append(written_at.strftime("%Y%m%d"))
    parts.append(str(article_id))
    parts.append(sanitize_filename(title, limit))
    return "_".join(parts) + ".pdf"


def find_existing_pdf(folder, article_id):
    """같은 글번호로 이미 만든 PDF 가 있으면 그 경로를 돌려준다."""
    if not folder.is_dir():
        return None
    for pattern in (f"*_{article_id}_*.pdf", f"*_{article_id}.pdf", f"{article_id}_*.pdf"):
        for path in folder.glob(pattern):
            if path.is_file():
                return path
    return None


def menu_folder_name(cafe_name, menu_name, menu_id):
    """게시판별 하위 폴더 이름. 카페명·게시판명이 없으면 번호로 대신한다."""
    cafe = sanitize_filename(cafe_name, 40) if cafe_name else "cafe"
    menu = sanitize_filename(menu_name, 40) if menu_name else f"menu_{menu_id}"
    return sanitize_filename(f"{cafe}_{menu}", 90)


# ---------------------------------------------------------------- URL 해석

def _int_of(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def parse_menu_target(url):
    """URL 에서 카페 번호와 게시판(메뉴) 번호를 뽑는다.

    찾은 값만 담은 dict 를 돌려준다. 카페 주소만 준 경우(cafe_url)에는
    브라우저로 한 번 열어 실제 번호를 확인해야 한다.
    """
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host != "cafe.naver.com" and not host.endswith(".cafe.naver.com"):
        return {}
    target = {}

    match = re.search(r"/f-e/cafes/(\d+)(?:/menus/(\d+))?", parts.path)
    if match:
        target["cafe_id"] = int(match.group(1))
        if match.group(2):
            target["menu_id"] = int(match.group(2))

    match = re.search(r"/ca-fe/cafes/(\d+)", parts.path)
    if match and "cafe_id" not in target:
        target["cafe_id"] = int(match.group(1))

    query = parse_qs(parts.query)
    for key in ("search.clubid", "clubid"):
        if key in query and "cafe_id" not in target:
            target["cafe_id"] = _int_of(query[key][0])
    for key in ("search.menuid", "menuid"):
        if key in query and "menu_id" not in target:
            target["menu_id"] = _int_of(query[key][0])

    match = re.search(r"[?&]clubid=(\d+)", url)
    if match and "cafe_id" not in target:
        target["cafe_id"] = int(match.group(1))
    match = re.search(r"[?&]menuid=(\d+)", url)
    if match and "menu_id" not in target:
        target["menu_id"] = int(match.group(1))

    if "cafe_id" not in target:
        match = re.match(r"^/([A-Za-z0-9_-]+)/?$", parts.path)
        if match:
            target["cafe_url"] = match.group(1)

    return {key: value for key, value in target.items() if value is not None}


def _frame_src(page, name="cafe_main"):
    """페이지 안의 iframe#cafe_main 주소 (구버전 카페의 본문 창)."""
    try:
        return page.evaluate(
            """(name) => {
                const frame = document.querySelector('iframe#' + name)
                    || document.querySelector('iframe[name="' + name + '"]');
                return frame && frame.src ? frame.src : '';
            }""",
            name,
        ) or ""
    except Exception:
        return ""


# ---------------------------------------------------------------- 목록 API

def parse_board_payload(payload):
    """게시판 API 응답에서 (글 목록, 페이지 정보) 를 꺼낸다."""
    if not isinstance(payload, dict):
        raise CafeError("게시판 응답 형식을 알아보지 못했습니다.")
    if "result" not in payload:
        code = payload.get("errorCode") or (payload.get("error") or {}).get("errorCode")
        message = payload.get("message") or (payload.get("error") or {}).get("message")
        raise CafeError(f"게시판 목록을 받지 못했습니다. (code={code} {message or ''})".strip())
    result = payload.get("result") or {}
    entries = result.get("articleList") or []
    articles = []
    for entry in entries:
        info = entry.get("item") or {}
        article_id = _int_of(info.get("articleId"))
        if article_id is None:
            continue
        stamp = _int_of(info.get("writeDateTimestamp")) or _int_of(info.get("writeDate"))
        written_at = datetime.fromtimestamp(stamp / 1000) if stamp else None
        articles.append({
            "id": article_id,
            "title": (info.get("subject") or "").strip(),
            "menu_id": _int_of(info.get("menuId")),
            "menu_name": (info.get("menuName") or "").strip(),
            "type": entry.get("type") or "",
            "written_at": written_at,
            "blind": bool(info.get("blindArticle")),
            "reply": bool(info.get("refArticle")),
        })
    return articles, (result.get("pageInfo") or {})


def notice_ids(payload):
    """공지 글 번호 집합. 응답이 없거나 비어 있으면 빈 집합."""
    result = (payload or {}).get("result") or {}
    ids = set()
    for entry in result.get("articleList") or []:
        article_id = _int_of((entry.get("item") or {}).get("articleId"))
        if article_id is not None:
            ids.add(article_id)
    return ids


def is_normal_article(article, notices):
    """일반 게시글만 남긴다 (공지·블라인드·댓글형 글 제외)."""
    if article["id"] in notices:
        return False
    if article["type"] and article["type"] != "ARTICLE":
        return False
    if article["blind"] or article["reply"]:
        return False
    return True


def collect_articles(fetch_json, cafe_id, menu_id, start_page=1, end_page=None,
                     limit=0, sort_by="TIME", log=None):
    """게시판 1페이지부터 끝 페이지까지 일반 게시글을 모아 돌려준다.

    fetch_json(url, params) -> dict 형태의 호출기를 주입받아 테스트할 수 있다.
    """
    notices = set()
    try:
        notices = notice_ids(fetch_json(
            NOTICE_API.format(cafe_id=cafe_id, menu_id=menu_id), {"t": time.time()}))
    except Exception as error:  # 공지 목록은 없어도 진행한다.
        if log:
            log(f"공지 목록을 건너뜁니다: {error}")

    collected = []
    seen_ids = set()
    page_number = start_page
    while True:
        if end_page and page_number > end_page:
            break
        payload = fetch_json(
            BOARD_API.format(cafe_id=cafe_id, menu_id=menu_id),
            {"page": page_number, "pageSize": PAGE_SIZE, "sortBy": sort_by, "t": time.time()},
        )
        batch, page_info = parse_board_payload(payload)
        if not batch:
            break
        new_ids = 0
        for article in batch:
            if article["id"] in seen_ids:
                continue
            seen_ids.add(article["id"])
            new_ids += 1
            if is_normal_article(article, notices):
                collected.append(article)
                if limit and len(collected) >= limit:
                    return collected
        if new_ids == 0:  # 페이지가 넘어가지 않는 경우 (무한 반복 방지)
            break
        total = _int_of(page_info.get("totalArticleCount"))
        if total and len(seen_ids) >= total:
            break
        if len(batch) < PAGE_SIZE and not page_info.get("visibleNextButton"):
            break
        page_number += 1
    return collected


# ---------------------------------------------------------------- 화면에서 긁기 (대체 경로)

COLLECT_JS = """() => {
    const out = [];
    const anchors = document.querySelectorAll('a[href]');
    for (const anchor of anchors) {
        const href = anchor.href || '';
        let id = null;
        const modern = href.match(/\\/articles\\/(\\d+)/);
        if (modern) { id = modern[1]; }
        else {
            const legacy = href.match(/articleid=(\\d+)/i);
            if (legacy) { id = legacy[1]; }
        }
        if (!id) continue;
        let notice = false;
        let node = anchor;
        for (let depth = 0; node && depth < 8; depth += 1) {
            const cls = String(node.className || '');
            if (/notice/i.test(cls)) { notice = true; break; }
            node = node.parentElement;
        }
        const text = (anchor.innerText || '').replace(/\\s+/g, ' ').trim();
        out.push({id: id, notice: notice, title: text.slice(0, 120), href: href});
    }
    return out;
}"""


def articles_from_dom(page):
    """로그인된 화면의 글 목록에서 글번호를 모은다 (API 가 막혔을 때)."""
    rows = []
    targets = [page] + [frame for frame in page.frames if frame != page.main_frame]
    for target in targets:
        try:
            rows.extend(target.evaluate(COLLECT_JS) or [])
        except Exception:
            continue
    articles = []
    seen = set()
    for row in rows:
        article_id = _int_of(row.get("id"))
        if article_id is None or article_id in seen or row.get("notice"):
            continue
        seen.add(article_id)
        articles.append({
            "id": article_id,
            "title": (row.get("title") or "").strip(),
            "menu_id": None,
            "menu_name": "",
            "type": "ARTICLE",
            "written_at": None,
            "blind": False,
            "reply": False,
        })
    return articles


def collect_articles_from_dom(page, menu_url, start_page=1, end_page=None, limit=0, log=None):
    """게시판 화면을 페이지별로 열어 글번호를 모은다."""
    collected = []
    seen = set()
    page_number = start_page
    while True:
        if end_page and page_number > end_page:
            break
        url = menu_url
        separator = "&" if "?" in url else "?"
        url = f"{url}{separator}page={page_number}"
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        page.wait_for_timeout(1200)
        batch = articles_from_dom(page)
        if not batch:
            break
        new_ids = 0
        for article in batch:
            if article["id"] in seen:
                continue
            seen.add(article["id"])
            new_ids += 1
            collected.append(article)
            if limit and len(collected) >= limit:
                return collected
        if new_ids == 0:
            break
        if log:
            log(f"  {page_number}페이지: 새 글 {new_ids}개 (누적 {len(collected)}개)")
        page_number += 1
    return collected


# ---------------------------------------------------------------- 브라우저/PDF

def connect_chrome(browser_api, cdp_port=9222):
    """이미 실행 중인, 원격 디버깅이 켜진 Chrome 에 붙는다."""
    try:
        browser = browser_api.chromium.connect_over_cdp(
            f"http://127.0.0.1:{cdp_port}", timeout=5000)
    except Exception as error:
        raise AccessRequired(
            "연결 가능한 Chrome이 없습니다. 파일 폴더에서 .\\open-chrome.ps1 을 실행한 뒤, "
            "열린 Chrome 에서 네이버에 로그인하고 다시 실행하세요.") from error
    if not browser.contexts:
        raise AccessRequired("Chrome에 사용 가능한 프로필이 없습니다.")
    return browser, browser.contexts[0]


def context_fetcher(context):
    """Chrome 의 쿠키를 그대로 쓰는 JSON 호출기를 만든다."""
    def fetch_json(url, params=None):
        response = context.request.get(
            url, params=params or {}, headers=API_HEADERS, timeout=30000)
        if not response.ok:
            raise CafeError(f"HTTP {response.status}: {url}")
        return response.json()
    return fetch_json


def wait_for_content(page, timeout=30):
    """본문이 실제로 그려질 때까지 기다린다."""
    deadline = time.monotonic() + timeout
    page.wait_for_selector(CONTENT_SELECTOR, state="attached", timeout=timeout * 1000)
    page.wait_for_timeout(600)
    while time.monotonic() < deadline:
        length = page.evaluate(
            """(selector) => {
                const element = document.querySelector(selector);
                if (!element) return 0;
                return (element.innerText || '').length
                    + element.querySelectorAll('img').length * 50;
            }""",
            CONTENT_SELECTOR,
        )
        if length and length > 40:
            return
        page.wait_for_timeout(500)
    raise CafeError("본문이 나타나지 않았습니다 (로그인 필요 또는 삭제된 글일 수 있습니다).")


def resolve_frame_or_content(page, timeout=20):
    """본문이 있는 화면을 찾는다.

    본문이 페이지 안에 이미 그려졌으면 빈 문자열을, 구버전 카페처럼 본문이
    iframe(cafe_main) 안에 있으면 그 주소를 돌려준다.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if page.evaluate("(selector) => !!document.querySelector(selector)",
                             CONTENT_SELECTOR):
                return ""
        except Exception:
            pass
        frame_url = _frame_src(page)
        if frame_url.startswith("http"):
            return frame_url
        page.wait_for_timeout(300)
    raise CafeError("글 화면을 열지 못했습니다 (본문과 iframe 을 모두 찾지 못함).")


def scroll_through(page, seconds=25):
    """지연 로딩된 이미지를 불러오기 위해 끝까지 스크롤한다. 실패해도 계속한다."""
    deadline = time.monotonic() + seconds
    last_height = None
    stable = 0
    while time.monotonic() < deadline:
        state = page.evaluate("""() => {
            const root = document.scrollingElement || document.documentElement;
            window.scrollBy(0, Math.max(400, window.innerHeight * 0.9));
            return {height: root.scrollHeight,
                    bottom: root.scrollTop + window.innerHeight >= root.scrollHeight - 2};
        }""")
        if state["bottom"] and state["height"] == last_height:
            stable += 1
            if stable >= 3:
                break
        else:
            stable = 0
        last_height = state["height"]
        page.wait_for_timeout(300)
    try:
        page.evaluate("""() => Promise.race([
            Promise.all([document.fonts.ready, ...Array.from(document.images).map(img =>
                img.complete ? Promise.resolve() : new Promise(resolve => {
                    img.addEventListener('load', resolve, {once: true});
                    img.addEventListener('error', resolve, {once: true});
                }))]),
            new Promise(resolve => setTimeout(resolve, 5000))
        ])""")
    except Exception:
        pass


def apply_print_css(page, with_comments=False, css_text=None):
    try:
        page.evaluate("""(css) => {
            let style = document.getElementById('webscrapall-print');
            if (!style) {
                style = document.createElement('style');
                style.id = 'webscrapall-print';
                document.head.appendChild(style);
            }
            style.textContent = css;
        }""", css_text if css_text is not None else print_css(with_comments))
    except Exception:
        pass


def print_to_pdf(page, path):
    """headed Chrome 에서도 동작하는 CDP 인쇄. Playwright 의 page.pdf() 는
    headless 전용이라 원격 디버깅으로 붙은 Chrome 에서는 쓰지 않는다."""
    session = page.context.new_cdp_session(page)
    try:
        result = session.send("Page.printToPDF", {
            "printBackground": True,
            "paperWidth": 8.27,   # A4 (inch)
            "paperHeight": 11.69,
            "marginTop": 0.4,     # 약 10mm (webscrap 과 동일)
            "marginBottom": 0.4,
            "marginLeft": 0.4,
            "marginRight": 0.4,
            "preferCSSPageSize": False,
            "displayHeaderFooter": False,
            "scale": 1,
        })
    finally:
        try:
            session.detach()
        except Exception:
            pass
    data = result.get("data") if isinstance(result, dict) else None
    if not data:
        raise CafeError("PDF 데이터를 받지 못했습니다.")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(base64.b64decode(data))
    return path


def open_article_page(page, article, cafe_id, direct_url=None):
    """글 한 편을 열고, 실제 본문이 있는 화면까지 이동한다.

    돌려주는 값은 본문이 그려진 화면의 주소다. 이 주소를 다음 글에 재사용하면
    글마다 두 번씩 열지 않아도 된다.
    """
    url = direct_url or ARTICLE_URL.format(cafe_id=cafe_id, article_id=article["id"])
    response = page.goto(url, wait_until="domcontentloaded", timeout=60000)
    if response is not None and response.status >= 400 and response.status != 404:
        raise CafeError(f"HTTP {response.status}: {url}")
    host = (urlsplit(page.url).hostname or "").lower()
    if host in {"nid.naver.com", "login.naver.com"}:
        raise AccessRequired("네이버 로그인이 필요합니다. open-chrome.ps1 로 연 Chrome 에서 로그인하세요.")
    page.wait_for_timeout(600)
    frame_url = resolve_frame_or_content(page)
    if frame_url:
        page.goto(frame_url, wait_until="domcontentloaded", timeout=60000)
    try:
        wait_for_content(page)
    except Exception as error:
        raise CafeError(str(error)) from error
    return page.url


def learn_direct_url(resolved_url, article_id, cafe_id):
    """글 한 편을 연 주소에서 다음 글에도 쓸 수 있는 주소 틀을 만든다."""
    if not resolved_url or "cafe.naver.com" not in resolved_url:
        return None
    marker = f"/cafes/{cafe_id}/articles/{article_id}"
    if marker not in resolved_url:
        return None
    return resolved_url.replace(marker, f"/cafes/{cafe_id}/articles/{{article_id}}")


def preset_direct_url(url, cafe_id):
    """입력이 신버전 카페 주소면 본문 전용 주소를 먼저 시도한다."""
    if "/f-e/cafes/" not in (url or ""):
        return None
    return (f"https://cafe.naver.com/ca-fe/cafes/{cafe_id}"
            "/articles/{article_id}?fromNext=true")


def save_articles(page, articles, cafe_id, destination, args, template=None):
    """글마다 PDF 를 만들어 저장하고 결과를 요약해 돌려준다."""
    saved, skipped, failed = [], [], []
    total = len(articles)
    for index, article in enumerate(articles, start=1):
        existing = None if args.force else find_existing_pdf(destination, article["id"])
        name = article_filename(article["id"], article["title"], article["written_at"])
        if existing is not None:
            skipped.append((article["id"], existing))
            print(f"[{index}/{total}] {article['id']} 건너뜀 (이미 있음) {existing.name}", flush=True)
            continue
        print(f"[{index}/{total}] {article['id']} {sanitize_filename(article['title'], 40)}", flush=True)
        attempt = 0
        while True:
            attempt += 1
            direct = template.format(article_id=article["id"]) if template else None
            try:
                resolved = open_article_page(page, article, cafe_id, direct)
                learned = learn_direct_url(resolved, article["id"], cafe_id)
                if learned:
                    template = learned
                if args.clean:
                    apply_print_css(page, args.with_comments)
                try:
                    page.emulate_media(media="screen")  # webscrap 과 동일하게 화면 모양으로 인쇄
                except Exception:
                    pass
                scroll_through(page, seconds=args.scroll_seconds)
                page.evaluate("window.scrollTo(0, 0)")
                path = destination / name
                print_to_pdf(page, path)
                size = path.stat().st_size
                if size < 1024:
                    raise CafeError(f"PDF 가 비었습니다 ({size} bytes)")
                saved.append((article["id"], path))
                print(f"    저장: {path}", flush=True)
                break
            except AccessRequired:
                raise
            except Exception as error:
                if direct:
                    # 미리 잡은 본문 주소가 이 카페에서 통하지 않았을 수 있으니 한 번만 되돌린다.
                    template = None
                    print(f"    본문 주소를 다시 찾습니다: {error}", file=sys.stderr, flush=True)
                    continue
                if attempt >= 2:
                    failed.append((article["id"], str(error)))
                    print(f"    실패: {error}", file=sys.stderr, flush=True)
                    break
                print(f"    다시 시도합니다: {error}", file=sys.stderr, flush=True)
                time.sleep(2)
        if args.delay:
            time.sleep(args.delay)
    return saved, skipped, failed


def save_premium_articles(page, articles, destination, args):
    """네이버 프리미엄콘텐츠 글마다 PDF 를 만들어 저장하고 결과를 요약해 돌려준다."""
    saved, skipped, failed = [], [], []
    total = len(articles)
    for index, article in enumerate(articles, start=1):
        existing = None if args.force else find_existing_pdf(destination, article["id"])
        name = article_filename(article["id"], article["title"], article["written_at"])
        if existing is not None:
            skipped.append((article["id"], existing))
            print(f"[{index}/{total}] {article['id']} 건너뜀 (이미 있음) {existing.name}", flush=True)
            continue
        print(f"[{index}/{total}] {article['id']} {sanitize_filename(article['title'], 40)}", flush=True)
        attempt = 0
        while True:
            attempt += 1
            try:
                response = page.goto(article["url"], wait_until="domcontentloaded", timeout=60000)
                if response is not None and response.status >= 400 and response.status != 404:
                    raise PremiumError(f"HTTP {response.status}: {article['url']}")
                host = (urlsplit(page.url).hostname or "").lower()
                if host in {"nid.naver.com", "login.naver.com"}:
                    raise AccessRequired("네이버 로그인이 필요합니다. open-chrome.ps1 로 연 Chrome 에서 로그인하세요.")
                page.wait_for_selector(PREMIUM_CONTENT_SELECTOR, timeout=15000)
                page.wait_for_timeout(500)
                if is_paywall_blocked(page):
                    skipped.append((article["id"], "paywall"))
                    print("    건너뜀 (미구독 유료 잠금)", flush=True)
                    break
                if args.clean:
                    apply_print_css(page, args.with_comments, css_text=premium_print_css(args.with_comments))
                try:
                    page.emulate_media(media="screen")
                except Exception:
                    pass
                scroll_through(page, seconds=args.scroll_seconds)
                page.evaluate("window.scrollTo(0, 0)")
                path = destination / name
                print_to_pdf(page, path)
                size = path.stat().st_size
                if size < 1024:
                    raise PremiumError(f"PDF 가 비었습니다 ({size} bytes)")
                saved.append((article["id"], path))
                print(f"    저장: {path}", flush=True)
                break
            except AccessRequired:
                raise
            except Exception as error:
                if attempt >= 2:
                    failed.append((article["id"], str(error)))
                    print(f"    실패: {error}", file=sys.stderr, flush=True)
                    break
                print(f"    다시 시도합니다: {error}", file=sys.stderr, flush=True)
                time.sleep(2)
        if args.delay:
            time.sleep(args.delay)
    return saved, skipped, failed


# ---------------------------------------------------------------- 실행

def build_parser():
    parser = argparse.ArgumentParser(
        description="네이버 카페 게시판(메뉴) 또는 네이버 프리미엄콘텐츠 채널의 글을 모두 각각의 PDF 로 저장합니다.")
    parser.add_argument("url", nargs="?", help="네이버 카페 게시판(메뉴) 또는 프리미엄콘텐츠 채널 주소")
    parser.add_argument("--output-dir", type=Path, help="저장 폴더 (기본: 구글 드라이브 내 드라이브\\WEBSCRAP)")
    parser.add_argument("--cdp-port", type=int, default=9222, help="Chrome 원격 디버깅 포트 (기본: 9222)")
    parser.add_argument("--login", action="store_true", help="연결된 Chrome 에 네이버 로그인 탭을 연다")
    parser.add_argument("--limit", type=int, default=0, help="최대 글 수 (기본: 제한 없음)")
    parser.add_argument("--start-page", type=int, default=1, help="목록 시작 페이지 (기본: 1)")
    parser.add_argument("--end-page", type=int, help="마지막 페이지 (기본: 끝까지)")
    parser.add_argument("--sort", default="TIME", help="목록 정렬 (기본: TIME, 최신순)")
    parser.add_argument("--no-subfolder", action="store_true", help="게시판 하위 폴더를 만들지 않는다")
    parser.add_argument("--force", action="store_true", help="이미 만든 PDF 도 다시 만든다")
    parser.add_argument("--dry-run", action="store_true", help="PDF 없이 글 목록만 확인한다")
    parser.add_argument("--no-clean", dest="clean", action="store_false", help="광고/관련글 숨김을 끈다")
    parser.add_argument("--with-comments", action="store_true", help="댓글 영역도 PDF 에 포함한다")
    parser.add_argument("--delay", type=float, default=1.0, help="글 사이 대기 초 (기본: 1)")
    parser.add_argument("--scroll-seconds", type=float, default=25, help="글마다 스크롤 최대 시간 (기본: 25)")
    parser.add_argument("--yes", action="store_true", help="글 수가 많아도 묻지 않고 진행한다")
    parser.add_argument("--where", action="store_true", help="저장 폴더만 확인하고 끝낸다")
    parser.set_defaults(clean=True)
    return parser


def resolve_target(page, url, log):
    """URL 또는 열린 화면에서 카페 번호·게시판 번호를 확인한다."""
    target = parse_menu_target(url)
    if target.get("cafe_id") and target.get("menu_id") is not None:
        return target
    log("카페/게시판 번호를 화면에서 확인합니다...")
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass
    page.wait_for_timeout(1000)
    candidates = [page.url, _frame_src(page)]
    try:
        candidates.extend(frame.url for frame in page.frames)
    except Exception:
        pass
    for candidate in candidates:
        if not candidate:
            continue
        found = parse_menu_target(candidate)
        if found.get("cafe_id"):
            target = {**target, **{k: v for k, v in found.items() if v is not None}}
            if target.get("menu_id") is not None:
                return target
    html = page.content()
    match = re.search(r"g_sClubId\s*=\s*['\"](\d+)['\"]", html)
    if match and not target.get("cafe_id"):
        target["cafe_id"] = int(match.group(1))
    if target.get("cafe_id"):
        target.setdefault("menu_id", 0)
        return target
    raise CafeError("게시판 주소에서 카페·게시판 번호를 찾지 못했습니다. 게시판(메뉴) 주소를 그대로 넣어 주세요.")


def cafe_info(fetch_json, cafe_id):
    try:
        payload = fetch_json(CAFE_API.format(cafe_id=cafe_id), {"t": time.time()})
        return payload.get("result") or {}
    except Exception:
        return {}


def ask(message, default=""):
    """터미널 입력을 받는다. 입력할 수 없는 환경이면 CafeError."""
    try:
        return input(message)
    except EOFError as error:
        raise CafeError("이 창에서 입력을 받을 수 없습니다. 옵션(--yes, --limit 등)으로 지정해 실행하세요.") from error


def run_premium(page, args, log):
    target = parse_premium_target(args.url)
    if not target.get("cp_id") or not target.get("channel_id"):
        raise PremiumError(
            "네이버 프리미엄콘텐츠 채널 주소를 확인해 주세요. "
            "예: https://contents.premium.naver.com/채널/서브채널/contents"
        )
    if target.get("content_id"):
        log("개별 글 주소가 입력되어 채널 전체 목록에서 글을 모읍니다...")
    log("프리미엄콘텐츠 글 목록을 모으는 중입니다 (무한 스크롤)...")
    articles, channel_name, category_name = collect_premium_articles(
        page, target, limit=args.limit, sort_by=args.sort, log=log
    )
    if not articles:
        log("수집된 콘텐츠가 없습니다.")
        return [], [], []

    root, source = target_root(args)
    folder = premium_folder_name(channel_name, category_name, target, sanitize_filename)
    destination = root if args.no_subfolder else root / folder
    log(f"채널: {channel_name or target['channel_id']} / 콘텐츠 {len(articles)}개")
    log(f"저장 위치: {destination} [{source}]")

    if args.dry_run:
        for index, article in enumerate(articles, start=1):
            when = article["written_at"].strftime("%Y-%m-%d") if article["written_at"] else "-"
            lock = " [잠금]" if article.get("locked") else ""
            print(f"{index:4d}. {article['id']} {when}{lock} {article['title'][:60]}", flush=True)
        return [], [], []

    if len(articles) > 500 and not args.yes:
        if not sys.stdin.isatty():
            raise PremiumError(
                f"글이 {len(articles)}개입니다. 계속하려면 --yes 를 붙이거나 --limit 으로 수를 줄이세요.")
        answer = ask(f"글이 {len(articles)}개입니다. 모두 PDF 로 만들까요? [y/N] ").strip().lower()
        if answer not in {"y", "yes"}:
            print("취소했습니다.")
            return [], [], []

    destination.mkdir(parents=True, exist_ok=True)
    return save_premium_articles(page, articles, destination, args)


def run(args):
    if not args.url and not args.login:
        raise SystemExit("URL 이 필요합니다. 예: WEBSCRAPALL \"https://cafe.naver.com/f-e/cafes/12345678/menus/123\"")
    if not 1 <= args.cdp_port <= 65535:
        raise SystemExit("--cdp-port 는 1~65535 사이여야 합니다.")

    def log(message):
        print(message, flush=True)

    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", "0")
    from playwright.sync_api import sync_playwright

    with sync_playwright() as browser_api:
        browser, context = connect_chrome(browser_api, args.cdp_port)
        page = context.new_page()
        page.bring_to_front()
        if args.login:
            page.goto(LOGIN_URL, wait_until="load", timeout=60000)
            ask("Chrome 에서 네이버 로그인 후 이 창에서 Enter 를 누르세요: ")
            if not args.url:
                print("Chrome 은 열린 채로 둡니다. 게시판 주소로 다시 실행하세요.")
                return 0
        try:
            if is_premium_url(args.url):
                saved, skipped, failed = run_premium(page, args, log)
                if args.dry_run or (not saved and not skipped and not failed):
                    return 0
            else:
                target = resolve_target(page, args.url, log)
                cafe_id = target["cafe_id"]
                menu_id = target.get("menu_id") or 0
                info = cafe_info(context_fetcher(context), cafe_id)
                cafe_name = info.get("cafeName") or ""

                log(f"카페: {cafe_name or cafe_id} / 게시판: menu {menu_id}")
                log("글 목록을 모으는 중입니다...")
                fetch_json = context_fetcher(context)
                try:
                    articles = collect_articles(
                        fetch_json, cafe_id, menu_id,
                        start_page=args.start_page, end_page=args.end_page,
                        limit=args.limit, sort_by=args.sort, log=log)
                except CafeError as error:
                    log(f"게시판 API 를 쓰지 못했습니다({error}). 화면에서 직접 모읍니다...")
                    articles = collect_articles_from_dom(
                        page, args.url, start_page=args.start_page,
                        end_page=args.end_page, limit=args.limit, log=log)

                if not articles:
                    log("일반 게시글이 없습니다. (공지는 제외합니다)")
                    return 0

                menu_name = ""
                for article in articles:
                    if article.get("menu_name"):
                        menu_name = article["menu_name"]
                        break

                root, source = target_root(args)
                destination = root if args.no_subfolder else root / menu_folder_name(cafe_name, menu_name, menu_id)
                log(f"게시글 {len(articles)}개 (공지 제외)")
                log(f"저장 위치: {destination} [{source}]")

                if args.dry_run:
                    for index, article in enumerate(articles, start=1):
                        when = article["written_at"].strftime("%Y-%m-%d") if article["written_at"] else "-"
                        print(f"{index:4d}. {article['id']} {when} {article['title'][:60]}", flush=True)
                    return 0

                if len(articles) > 500 and not args.yes:
                    if not sys.stdin.isatty():
                        raise CafeError(
                            f"글이 {len(articles)}개입니다. 계속하려면 --yes 를 붙이거나 --limit 으로 수를 줄이세요.")
                    answer = ask(f"글이 {len(articles)}개입니다. 모두 PDF 로 만들까요? [y/N] ").strip().lower()
                    if answer not in {"y", "yes"}:
                        print("취소했습니다.")
                        return 0

                destination.mkdir(parents=True, exist_ok=True)
                saved, skipped, failed = save_articles(
                    page, articles, cafe_id, destination, args,
                    template=preset_direct_url(args.url, cafe_id))
        finally:
            try:
                page.close()
            except Exception:
                pass

    print()
    print(f"완료: 저장 {len(saved)}개, 건너뜀 {len(skipped)}개, 실패 {len(failed)}개")
    if failed:
        for article_id, reason in failed:
            print(f"  실패 {article_id}: {reason}", file=sys.stderr)
        return 1
    return 0


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.limit < 0 or args.start_page < 1 or (args.end_page and args.end_page < args.start_page):
        parser.error("--limit, --start-page, --end-page 값을 확인하세요.")
    if args.where:
        folder, source = output_folder()
        print(f"{folder}  [{source}]")
        return 0
    try:
        return run(args)
    except AccessRequired as error:
        print(f"WEBSCRAPALL: {error}", file=sys.stderr)
        notify(str(error))
        return 1
    except (CafeError, PremiumError, OSError) as error:
        print(f"WEBSCRAPALL failed: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\n중단했습니다. 지금까지 만든 PDF 는 그대로 남아 있습니다.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
