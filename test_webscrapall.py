import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock

import webscrapall
from webscrapall import (
    article_filename,
    collect_articles,
    find_existing_pdf,
    learn_direct_url,
    menu_folder_name,
    parse_board_payload,
    parse_menu_target,
    sanitize_filename,
)


def entry(article_id, subject="제목", stamp=1796734545767, kind="ARTICLE",
          blind=False, reply=False):
    return {
        "type": kind,
        "item": {
            "articleId": article_id,
            "subject": subject,
            "writeDateTimestamp": stamp,
            "menuId": 2679,
            "blindArticle": blind,
            "refArticle": reply,
        },
    }


def board(page_items, total=None, next_button=True):
    info = {"lastNavigationPageNumber": 1, "visibleNextButton": next_button}
    if total is not None:
        info["totalArticleCount"] = total
    return {"result": {"articleList": page_items, "pageInfo": info}}


class UrlTests(unittest.TestCase):
    def test_new_cafe_menu_url(self):
        target = parse_menu_target("https://cafe.naver.com/f-e/cafes/12345678/menus/99?page=2")
        self.assertEqual(target, {"cafe_id": 12345678, "menu_id": 99})

    def test_new_cafe_without_menu_defaults_to_all(self):
        target = parse_menu_target("https://cafe.naver.com/f-e/cafes/12345678")
        self.assertEqual(target, {"cafe_id": 12345678})

    def test_old_article_list_url(self):
        target = parse_menu_target(
            "https://cafe.naver.com/ArticleList.nhn?search.clubid=10050146&search.menuid=1257&search.page=1")
        self.assertEqual(target, {"cafe_id": 10050146, "menu_id": 1257})

    def test_cafe_home_needs_discovery(self):
        target = parse_menu_target("https://cafe.naver.com/joonggonara")
        self.assertEqual(target, {"cafe_url": "joonggonara"})

    def test_article_url_is_not_a_menu(self):
        target = parse_menu_target("https://cafe.naver.com/f-e/cafes/10050146/articles/1139339755")
        self.assertEqual(target, {"cafe_id": 10050146})

    def test_other_site_is_ignored(self):
        self.assertEqual(parse_menu_target("https://example.com/f-e/cafes/1/menus/2"), {})


class NameTests(unittest.TestCase):
    def test_sanitize_windows_characters(self):
        self.assertEqual(sanitize_filename('a<b>c:d"e/f\\g|h?i*j'), "a_b_c_d_e_f_g_h_i_j")

    def test_sanitize_collapses_space_and_trims_dots(self):
        self.assertEqual(sanitize_filename("  제목   입니다... "), "제목 입니다")

    def test_sanitize_empty_falls_back(self):
        self.assertEqual(sanitize_filename("", 10), "post")

    def test_sanitize_limit(self):
        self.assertEqual(len(sanitize_filename("가" * 200, 80)), 80)

    def test_filename_has_date_id_title(self):
        name = article_filename(1139339755, "니케 카드", datetime(2026, 12, 8))
        self.assertEqual(name, "20261208_1139339755_니케 카드.pdf")

    def test_filename_without_date(self):
        self.assertEqual(article_filename(7, ""), "7_post.pdf")

    def test_menu_folder_name(self):
        self.assertEqual(menu_folder_name("중고나라", "예술작품/골동품/수집", 2679),
                         "중고나라_예술작품_골동품_수집")

    def test_menu_folder_name_fallback(self):
        self.assertEqual(menu_folder_name("", "", 42), "cafe_menu_42")


class ExistingPdfTests(unittest.TestCase):
    def test_find_existing(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            (path / "20261208_123_제목.pdf").write_bytes(b"x")
            self.assertEqual(find_existing_pdf(path, 123).name, "20261208_123_제목.pdf")
            self.assertIsNone(find_existing_pdf(path, 124))
            self.assertIsNone(find_existing_pdf(Path(folder) / "missing", 123))

    def test_find_existing_does_not_match_partial_id(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            (path / "20261208_1234_제목.pdf").write_bytes(b"x")
            self.assertIsNone(find_existing_pdf(path, 123))


class PayloadTests(unittest.TestCase):
    def test_parse_items(self):
        articles, info = parse_board_payload(board([entry(1, "첫 글")], total=10))
        self.assertEqual(len(articles), 1)
        self.assertEqual(articles[0]["id"], 1)
        self.assertEqual(articles[0]["title"], "첫 글")
        self.assertIsInstance(articles[0]["written_at"], datetime)
        self.assertEqual(info["totalArticleCount"], 10)

    def test_error_payload_is_reported(self):
        with self.assertRaises(webscrapall.CafeError):
            parse_board_payload({"errorCode": "45005", "message": "로그인이 필요합니다."})


class CollectTests(unittest.TestCase):
    def fetch(self, pages, notices=None):
        def fetch_json(url, params=None):
            if "notices" in url:
                return {"result": {"articleList": notices or []}}
            page = (params or {}).get("page", 1)
            return pages.get(page, board([]))
        return fetch_json

    def test_collects_all_pages(self):
        pages = {1: board([entry(1), entry(2)] * 25, total=60),
                 2: board([entry(3)])}
        articles = collect_articles(self.fetch(pages), 1, 2)
        self.assertEqual(len(articles), 3)

    def test_notices_are_excluded(self):
        notice = entry(9, "공지", kind="CAFE_MAIN_NOTICE")
        pages = {1: board([entry(1), notice])}
        articles = collect_articles(self.fetch(pages, notices=[notice]), 1, 2)
        self.assertEqual([a["id"] for a in articles], [1])

    def test_notice_type_and_blind_and_reply_are_excluded(self):
        pages = {1: board([entry(1), entry(2, kind="NOTICE"), entry(3, blind=True),
                           entry(4, reply=True)])}
        articles = collect_articles(self.fetch(pages), 1, 2)
        self.assertEqual([a["id"] for a in articles], [1])

    def test_duplicates_across_pages_are_dropped(self):
        pages = {1: board([entry(1), entry(2)]), 2: board([entry(2), entry(3)])}
        articles = collect_articles(self.fetch(pages), 1, 2)
        self.assertEqual([a["id"] for a in articles], [1, 2, 3])

    def test_limit_stops_early(self):
        pages = {1: board([entry(i) for i in range(1, 6)], total=100)}
        articles = collect_articles(self.fetch(pages), 1, 2, limit=2)
        self.assertEqual([a["id"] for a in articles], [1, 2])

    def test_end_page_is_respected(self):
        pages = {1: board([entry(1)]), 2: board([entry(2)])}
        articles = collect_articles(self.fetch(pages), 1, 2, end_page=1)
        self.assertEqual([a["id"] for a in articles], [1])

    def test_empty_page_stops(self):
        calls = []

        def fetch_json(url, params=None):
            calls.append((params or {}).get("page"))
            if "notices" in url:
                return {"result": {"articleList": []}}
            return board([entry(1)]) if len(calls) < 3 else board([])

        collect_articles(fetch_json, 1, 2)
        self.assertEqual(len(calls), 3)  # notices + 1페이지 + 빈 2페이지


class DirectUrlTests(unittest.TestCase):
    def test_learn_from_resolved_page(self):
        template = learn_direct_url(
            "https://cafe.naver.com/ca-fe/cafes/10050146/articles/1139339755?fromNext=true",
            1139339755, 10050146)
        self.assertEqual(
            template,
            "https://cafe.naver.com/ca-fe/cafes/10050146/articles/{article_id}?fromNext=true")
        self.assertEqual(template.format(article_id=5),
                         "https://cafe.naver.com/ca-fe/cafes/10050146/articles/5?fromNext=true")

    def test_learning_only_for_the_same_article(self):
        self.assertIsNone(learn_direct_url(
            "https://cafe.naver.com/ca-fe/cafes/1/articles/2", 3, 1))
        self.assertIsNone(learn_direct_url("https://example.com/", 1, 1))

    def test_preset_only_for_new_cafe_urls(self):
        self.assertIsNone(webscrapall.preset_direct_url("https://cafe.naver.com/joonggonara", 1))
        self.assertIn("ca-fe/cafes/1",
                      webscrapall.preset_direct_url("https://cafe.naver.com/f-e/cafes/1/menus/2", 1))


class FrameTests(unittest.TestCase):
    def test_frame_src_reads_iframe(self):
        page = Mock()
        page.evaluate.return_value = "https://cafe.naver.com/ca-fe/cafes/1/articles/2"
        self.assertTrue(webscrapall._frame_src(page).startswith("https://"))

    def test_frame_src_tolerates_error(self):
        page = Mock()
        page.evaluate.side_effect = RuntimeError("boom")
        self.assertEqual(webscrapall._frame_src(page), "")


class SaveTests(unittest.TestCase):
    def args(self, **kwargs):
        defaults = dict(force=False, clean=True, with_comments=False, delay=0, scroll_seconds=1)
        defaults.update(kwargs)
        return type("Args", (), defaults)()

    def test_saves_pdf_and_skips_existing(self):
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder)
            (destination / "20261208_2_이미 있음.pdf").write_bytes(b"x")
            articles = [
                {"id": 1, "title": "첫 글", "written_at": datetime(2026, 12, 8)},
                {"id": 2, "title": "이미 있음", "written_at": datetime(2026, 12, 8)},
            ]
            page = Mock()

            def fake_print(page, path):
                path.write_bytes(b"%PDF-1.4" + b"x" * 2048)
                return path

            with unittest.mock.patch.object(webscrapall, "open_article_page",
                                            return_value="https://cafe.naver.com/ca-fe/cafes/9/articles/1"), \
                    unittest.mock.patch.object(webscrapall, "print_to_pdf", side_effect=fake_print), \
                    unittest.mock.patch.object(webscrapall, "scroll_through"), \
                    unittest.mock.patch.object(webscrapall, "apply_print_css"):
                saved, skipped, failed = webscrapall.save_articles(
                    page, articles, 9, destination, self.args())

            self.assertEqual([article_id for article_id, _ in saved], [1])
            self.assertEqual([article_id for article_id, _ in skipped], [2])
            self.assertEqual(failed, [])
            self.assertTrue((destination / "20261208_1_첫 글.pdf").exists())

    def test_failure_is_counted_and_run_continues(self):
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder)
            articles = [{"id": 5, "title": "깨진 글", "written_at": None}]

            def broken_print(page, path):
                path.write_bytes(b"tiny")
                return path

            with unittest.mock.patch.object(webscrapall, "open_article_page",
                                            return_value="https://cafe.naver.com/ca-fe/cafes/9/articles/5"), \
                    unittest.mock.patch.object(webscrapall, "print_to_pdf", side_effect=broken_print), \
                    unittest.mock.patch.object(webscrapall, "scroll_through"), \
                    unittest.mock.patch.object(webscrapall, "apply_print_css"), \
                    unittest.mock.patch.object(webscrapall.time, "sleep"):
                saved, skipped, failed = webscrapall.save_articles(
                    Mock(), articles, 9, destination, self.args())

            self.assertEqual(saved, [])
            self.assertEqual(len(failed), 1)
            self.assertIn("비었습니다", failed[0][1])

    def test_login_required_stops_the_run(self):
        with tempfile.TemporaryDirectory() as folder:
            articles = [{"id": 7, "title": "글", "written_at": None}]
            with unittest.mock.patch.object(webscrapall, "open_article_page",
                                            side_effect=webscrapall.AccessRequired("로그인 필요")):
                with self.assertRaises(webscrapall.AccessRequired):
                    webscrapall.save_articles(Mock(), articles, 9, Path(folder), self.args())


if __name__ == "__main__":
    unittest.main()
