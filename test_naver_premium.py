import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import naver_premium
import webscrapall
from naver_premium import (
    build_premium_list_url,
    extract_premium_items_from_dom,
    is_premium_url,
    parse_premium_date,
    parse_premium_target,
    premium_folder_name,
    premium_print_css,
)


class PremiumUrlTests(unittest.TestCase):
    def test_detects_premium_host(self):
        self.assertTrue(is_premium_url("https://contents.premium.naver.com/ystreet/ystreet2/contents"))
        self.assertFalse(is_premium_url("https://cafe.naver.com/f-e/cafes/1/menus/2"))

    def test_parse_channel_home(self):
        self.assertEqual(
            parse_premium_target("https://contents.premium.naver.com/ystreet/ystreet2"),
            {
                "cp_id": "ystreet",
                "channel_id": "ystreet2",
                "category_id": None,
                "stype": None,
                "content_id": None,
            },
        )

    def test_parse_category_and_sort(self):
        target = parse_premium_target(
            "https://contents.premium.naver.com/ystreet/ystreet2/contents?categoryId=19a4dd2337200070m&stype=oldest"
        )
        self.assertEqual(target["category_id"], "19a4dd2337200070m")
        self.assertEqual(target["stype"], "oldest")
        self.assertEqual(
            build_premium_list_url(target),
            "https://contents.premium.naver.com/ystreet/ystreet2/contents?categoryId=19a4dd2337200070m&stype=oldest",
        )

    def test_parse_single_article_url(self):
        target = parse_premium_target(
            "https://contents.premium.naver.com/byline/commercebn/contents/261210204425515pe"
        )
        self.assertEqual(target["cp_id"], "byline")
        self.assertEqual(target["channel_id"], "commercebn")
        self.assertEqual(target["content_id"], "261210204425515pe")

    def test_ignores_portal_ch_list(self):
        self.assertEqual(parse_premium_target("https://contents.premium.naver.com/ch/list"), {})


class PremiumParsingTests(unittest.TestCase):
    def test_parse_date(self):
        self.assertEqual(parse_premium_date("2026.12.10."), datetime(2026, 12, 10))
        self.assertEqual(parse_premium_date("2026.12.10. 오후 8:44"), datetime(2026, 12, 10))
        self.assertIsNone(parse_premium_date("오늘"))

    def test_folder_name(self):
        target = {"cp_id": "a", "channel_id": "ch1"}
        self.assertEqual(
            premium_folder_name("와이스트릿 2호점", "전체 콘텐츠", target, webscrapall.sanitize_filename),
            "와이스트릿 2호점",
        )
        self.assertEqual(
            premium_folder_name("와이스트릿 2호점", "요약", target, webscrapall.sanitize_filename),
            "와이스트릿 2호점_요약",
        )

    def test_extract_items_deduplicates(self):
        items = extract_premium_items_from_dom([
            {"href": "/ystreet/ystreet2/contents/261210abc", "title": "  첫 글\n제목  ", "date": "2026.12.10.", "locked": False},
            {"href": "/ystreet/ystreet2/contents/261210abc", "title": "중복", "date": "2026.12.10.", "locked": False},
            {"href": "/ystreet/ystreet2/contents/261209def", "title": "둘째 글", "date": "2026.12.09.", "locked": True},
        ])
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["id"], "261210abc")
        self.assertEqual(items[0]["title"], "첫 글 제목")
        self.assertEqual(items[0]["url"], "https://contents.premium.naver.com/ystreet/ystreet2/contents/261210abc")
        self.assertTrue(items[1]["locked"])

    def test_print_css_hides_comments_unless_requested(self):
        self.assertIn("comment_u_cbox_wrap", premium_print_css(with_comments=False))
        self.assertNotIn("comment_u_cbox_wrap", premium_print_css(with_comments=True))


class PremiumSaveTests(unittest.TestCase):
    def args(self, **overrides):
        base = dict(force=False, clean=True, with_comments=False, delay=0, scroll_seconds=1)
        base.update(overrides)
        return SimpleNamespace(**base)

    def test_skips_paywall_and_saves_unlocked(self):
        with tempfile.TemporaryDirectory() as folder:
            dest = Path(folder)
            articles = [
                {"id": "261210a", "title": "무료 글", "written_at": datetime(2026, 12, 10), "url": "https://contents.premium.naver.com/a/b/contents/261210a"},
                {"id": "261209b", "title": "유료 잠금 글", "written_at": datetime(2026, 12, 9), "url": "https://contents.premium.naver.com/a/b/contents/261209b"},
            ]
            page = Mock()
            page.url = "https://contents.premium.naver.com/a/b/contents/261210a"
            page.goto.return_value = SimpleNamespace(status=200)

            def fake_print(p, path):
                path.write_bytes(b"%PDF-1.4 " + b"x" * 2048)
                return path

            with unittest.mock.patch.object(webscrapall, "is_paywall_blocked", side_effect=[False, True]), \
                    unittest.mock.patch.object(webscrapall, "print_to_pdf", side_effect=fake_print), \
                    unittest.mock.patch.object(webscrapall, "scroll_through"), \
                    unittest.mock.patch.object(webscrapall, "apply_print_css"):
                saved, skipped, failed = webscrapall.save_premium_articles(page, articles, dest, self.args())

            self.assertEqual(len(saved), 1)
            self.assertEqual(saved[0][0], "261210a")
            self.assertEqual(skipped, [("261209b", "paywall")])
            self.assertEqual(failed, [])


if __name__ == "__main__":
    unittest.main()
