import unittest
from unittest.mock import MagicMock

from account_favorites import AccountFavorites, parse_favorite_state, parse_folder
from jm_source import HttpClient, JmError


class AccountFavoriteTests(unittest.TestCase):
    def test_matching_album_control_only(self):
        html = '<button id="album_favorite_12" class="btn-default"><i class="far fa-star"></i></button><button id="album_favorite_20" class="btn-primary"></button>'
        self.assertFalse(parse_favorite_state(html, "12"))
        self.assertTrue(parse_favorite_state(html, "20"))
        self.assertTrue(parse_favorite_state('<a id="favorite_album_12"><i class="fa fa-bookmark"></i></a>', "12"))
        with self.assertRaises(JmError):
            parse_favorite_state('<a href="#login-modal">收藏</a>', "12")

    def test_confirmed_write_and_repeat(self):
        account = AccountFavorites(HttpClient("reader.test", cookie="fixture=1"), "reader")
        account.status = MagicMock(side_effect=[False, True, True, False])
        account._request = MagicMock()
        account._request.return_value.json.return_value = {"status": 1}
        for wanted in [True, True, False, False]:
            self.assertEqual(account.set("12", wanted), {"favorite": wanted})
        calls = [c.args for c in account._request.call_args_list]
        self.assertEqual(calls, [("/ajax/favorite_album", {"album_id":"12","fid":"0"}),
                                 ("/ajax/delete_favorite_album", {"album_id":"12"})])

    def test_site_rejection_is_not_success(self):
        account = AccountFavorites(HttpClient("reader.test", cookie="fixture=1"), "reader")
        account.status = MagicMock(return_value=False)
        account._request = MagicMock()
        account._request.return_value.json.return_value = {"status": 0}
        with self.assertRaises(JmError):
            account.set("10", True)

    def test_folder_excludes_recommendations_and_supports_paging(self):
        markup = '''<div id="favorites_album_12"><a href="/album/12/"><img data-original="/cover.jpg"></a>
            <div class="video-title title-truncate">作品</div></div>
            <div><a href="/album/30/">推荐</a></div>
            <select name="movefolder-fid"><option value="1">待读</option></select><a href="?page=2">下一页</a>'''
        page = parse_folder(markup, "reader.test", 1)
        self.assertEqual([item["albumId"] for item in page["items"]], ["12"])
        self.assertEqual(page["folders"], [{"id":"1","name":"待读"}])
        self.assertTrue(page["hasNext"])
        self.assertEqual(parse_folder("<p>總數: 0 / 100</p>", "reader.test", 1)["items"], [])

