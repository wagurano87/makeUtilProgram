import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from unittest.mock import Mock

import webscrap
import webscrapall
from webscrap import AccessRequired, check_access, is_naver_premium


class AccessChecks(unittest.TestCase):
    def page(self, text="Full article", url="https://example.com/article", password=False):
        page = Mock(url=url)
        page.locator.return_value.count.return_value = int(password)
        page.locator.return_value.inner_text.return_value = text
        return page

    def test_article_is_not_rejected_for_missing_cookie_names(self):
        context = Mock()
        context.cookies.return_value = []
        check_access(self.page(), context, "https://contents.premium.naver.com/article")
        context.cookies.assert_not_called()

    def test_logged_in_but_paywalled_is_blocked(self):
        context = Mock()
        context.cookies.return_value = [{"name": "NID_AUT"}, {"name": "NID_SES"}]
        with self.assertRaises(AccessRequired):
            check_access(self.page("구독하고 전체 콘텐츠 보기"), context,
                         "https://contents.premium.naver.com/article")

    def test_login_redirect_is_blocked(self):
        with self.assertRaises(AccessRequired):
            check_access(self.page(url="https://nid.naver.com/nidlogin.login"), Mock(),
                         "https://example.com/article")

    def test_password_form_is_blocked(self):
        with self.assertRaises(AccessRequired):
            check_access(self.page(password=True), Mock(), "https://example.com/article")

    def test_ordinary_login_link_does_not_block_article(self):
        check_access(self.page("로그인 | Full article"), Mock(), "https://example.com/article")

    def test_naver_host_match_is_exact(self):
        self.assertFalse(is_naver_premium("https://contents.premium.naver.com.example.org"))


class OutputFolderTests(unittest.TestCase):
    """webscrap 과 webscrapall 이 늘 같은 저장 위치를 고르는지 확인한다."""

    def env(self, **values):
        clean = {"WEBSCRAP_OUTPUT_DIR": "", "WEBSCRAP_DRIVE_DIR": ""}
        clean.update(values)
        return mock.patch.dict(os.environ, clean)

    def test_google_drive_is_the_default(self):
        with tempfile.TemporaryDirectory() as drive, self.env(), \
                mock.patch.object(webscrap, "google_drive_root", return_value=Path(drive)):
            folder, source = webscrap.output_folder()
            self.assertEqual(folder, Path(drive) / "WEBSCRAP")
            self.assertIn("구글 드라이브", source)

    def test_downloads_folder_is_only_the_fallback(self):
        with tempfile.TemporaryDirectory() as downloads, self.env(), \
                mock.patch.object(webscrap, "google_drive_root", return_value=None), \
                mock.patch.object(webscrap, "downloads_folder", return_value=Path(downloads)):
            folder, source = webscrap.output_folder()
            self.assertEqual(folder, Path(downloads) / "WEBSCRAP")
            self.assertIn("다운로드", source)

    def test_output_dir_environment_variable_wins(self):
        with tempfile.TemporaryDirectory() as drive, self.env(WEBSCRAP_OUTPUT_DIR="/tmp/내폴더"), \
                mock.patch.object(webscrap, "google_drive_root", return_value=Path(drive)):
            folder, _ = webscrap.output_folder()
            self.assertEqual(folder, Path("/tmp/내폴더"))

    def test_drive_dir_environment_variable(self):
        with tempfile.TemporaryDirectory() as drive, self.env(WEBSCRAP_DRIVE_DIR=drive), \
                mock.patch.object(webscrap, "google_drive_root", side_effect=AssertionError("미사용")):
            folder, source = webscrap.output_folder()
            self.assertEqual(folder, Path(drive) / "WEBSCRAP")
            self.assertIn("WEBSCRAP_DRIVE_DIR", source)

    def test_google_drive_root_prefers_folder_that_already_has_results(self):
        with tempfile.TemporaryDirectory() as empty, tempfile.TemporaryDirectory() as used:
            (Path(used) / "WEBSCRAP").mkdir()
            home = Path(empty)
            with mock.patch.object(webscrap.Path, "home", return_value=home), \
                    mock.patch.object(webscrap, "_google_drive_volume_roots", return_value=[]):
                (home / "My Drive").mkdir()
                (home / "Google Drive" / "내 드라이브").mkdir(parents=True)
                (home / "Google Drive" / "내 드라이브" / "WEBSCRAP").mkdir()
                self.assertEqual(webscrap.google_drive_root(),
                                 home / "Google Drive" / "내 드라이브")

    def test_google_drive_root_is_none_when_nothing_matches(self):
        with tempfile.TemporaryDirectory() as empty:
            with mock.patch.object(webscrap.Path, "home", return_value=Path(empty)), \
                    mock.patch.object(webscrap, "_google_drive_volume_roots", return_value=[]):
                self.assertIsNone(webscrap.google_drive_root())

    def test_webscrapall_shares_the_same_folder(self):
        args = type("Args", (), {"output_dir": None})()
        with tempfile.TemporaryDirectory() as drive, self.env(), \
                mock.patch.object(webscrap, "google_drive_root", return_value=Path(drive)):
            self.assertEqual(webscrapall.target_root(args)[0],
                             webscrap.output_folder()[0])

    def test_webscrapall_output_dir_option_still_wins(self):
        args = type("Args", (), {"output_dir": Path("/tmp/직접지정")})()
        self.assertEqual(webscrapall.target_root(args)[0], Path("/tmp/직접지정"))


if __name__ == "__main__":
    unittest.main()
