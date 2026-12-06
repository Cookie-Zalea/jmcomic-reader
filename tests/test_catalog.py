import unittest
from unittest.mock import Mock, patch

import requests

from jm_source import JmError, JmSource, parse_tag_groups


class CatalogTests(unittest.TestCase):
    def test_weekly_links_follow_the_displayed_number_and_keep_the_archive(self):
        source = JmSource("reader.test")
        directory = '<a href="/week/269/">2026第268 期</a><a href="/week/3">第2期</a><a href="/week/0?type=manga">日漫</a>'
        with patch.object(source, "_get_text", side_effect=lambda url: directory if url == "/week" else "<html></html>") as fetch:
            older = source.weekly("3")
            self.assertEqual([(e["number"], e["id"]) for e in older["issues"]], [("268", "269"), ("2", "3")])
            self.assertEqual(fetch.call_args_list[0].args, ("/week/3",))

    def test_tag_directory_reads_queries_and_skips_album_navigation(self):
        markup = '''<h4>主题</h4><ul class="btn-toolbar btnmg">
          <li><a href="/search/photos?search_query=%E6%97%A5%E5%B8%B8">日常</a></li>
          <li><a href="/search/photos?search_query=日常">重复项</a></li>
          <li><a href="/albums/short">短篇</a></li></ul>'''
        self.assertEqual(parse_tag_groups(markup), [{"name": "主题", "tags": ["日常"]}])

    def test_tag_search_does_not_reuse_keyword_cache(self):
        source = JmSource("reader.test")
        with patch.object(source, "_get_text", return_value="<html></html>") as get:
            source.search("日常")
            source.search("日常", tag_only=True)
        self.assertEqual(get.call_count, 2)
        self.assertIn("&main_tag=3", get.call_args.args[0])

    def test_manual_line_never_uses_a_mirror(self):
        source = JmSource("reader.test")
        source.configure(auto_route=False)
        with patch.object(source.http, "get_text", side_effect=JmError("timeout", "network")), patch("jm_source.HttpClient") as client:
            with self.assertRaises(JmError):
                source.weekly()
            client.assert_not_called()


class LoginTests(unittest.TestCase):
    def test_session_is_accepted_only_after_authenticated_navigation(self):
        source = JmSource("reader.test")
        login_form = b'<form action="/login"><input name="password"><input type="hidden" name="csrf" value="example"></form>'
        for signed_in in (False, True):
            with self.subTest(signed_in=signed_in), requests.Session() as session:
                session.cookies.set("session", "fixture", domain="reader.test", path="/")
                session.cookies.set("unrelated", "fixture", domain="example.com", path="/")
                verification = b'<a href="/logout">Logout</a>' if signed_in else login_form
                with patch("jm_source.requests.Session", return_value=session), patch.object(
                    session, "get", side_effect=[Mock(content=login_form), Mock(content=verification)]
                ), patch.object(session, "post", return_value=Mock()) as post:
                    if signed_in:
                        self.assertEqual(source.login("reader", "fixture", "reader.test"), "session=fixture")
                    else:
                        with self.assertRaises(JmError) as error:
                            source.login("reader", "fixture", "reader.test")
                        self.assertEqual(error.exception.kind, "auth")
                    self.assertEqual(post.call_args.kwargs["data"]["csrf"], "example")
                    self.assertFalse(post.call_args.kwargs["allow_redirects"])

    def test_reject_changed_line_before_sending_password(self):
        with patch("jm_source.requests.Session") as session, self.assertRaises(JmError):
            JmSource("reader.test").login("reader", "fixture", "mirror.test")
        session.assert_not_called()
