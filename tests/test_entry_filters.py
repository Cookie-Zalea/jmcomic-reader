import unittest
from unittest.mock import patch

from entry_probe import _switch
from jm_source import JmSource, is_image_header, parse_album, parse_cards, parse_shunts


class EntryAndFilterTests(unittest.TestCase):
    def test_site_shunt_menu_and_retry(self):
        def menu(active):
            return '<div id="shunt-modal">' + ''.join(
                f'<a href="?shunt={i}" class="change-shunt {"language-active" if active == i else ""}">分流{i}</a>'
                for i in [1, 2]
            ) + '<a href="https://other.test/?shunt=3">无关链接</a></div>'
        self.assertEqual([s["value"] for s in parse_shunts(menu(1))], ["1", "2"])
        with patch("entry_probe._page", side_effect=[menu(1), menu(2)]) as get:
            self.assertEqual(_switch(None, "/albums?o=mr", "2"), menu(2))
            self.assertEqual(get.call_args.args[1], "/albums?o=mr&shunt=2")
        self.assertTrue(is_image_header(b"RIFF1234WEBP"))
        self.assertFalse(is_image_header(b"<html>login</html>"))

    def test_intersection_of_tags_and_union_of_categories(self):
        source = JmSource("reader.test")
        batch = {"items": [{"albumId":"3","category":"短篇"}, {"albumId":"4","category":"同人"},
                           {"albumId":"5","category":"韓漫"}], "page":2, "hasNext":True}
        with patch.object(source, "search", return_value=batch) as search:
            result = source.filter_books(["short", "doujin"], ["日常", "中文"], 2)
        search.assert_called_once_with("+日常 +中文", 2, tag_only=True)
        self.assertEqual([i["albumId"] for i in result["items"]], ["3", "4"])
        self.assertTrue(result["hasNext"])

    def test_scoped_counts_and_missing_views(self):
        markup = '''<div class="list-col"><a href="/album/2"><img src="/2.jpg" alt="书"></a>
                    <span id="albim_likes_2">0</span><span><span><i class="far fa-eye"></i></span><span>12K</span></span></div>'''
        book = parse_cards(markup, "reader.test")[0]
        self.assertEqual((book["likes"],book["views"]), ("0","12K"))
        related = parse_album(markup, "1", "reader.test")
        self.assertEqual((related["likes"],related["views"]), ("",""))
        detail = parse_album('<ul><li><span id="albim_likes_1">3</span></li><li><i class="fa-eye"></i><span>18</span></li></ul>', "1", "reader.test")
        self.assertEqual((detail["likes"],detail["views"]), ("3","18"))

