import unittest

from jm_source import parse_album, parse_cards, parse_photo

HOST = "reader.test"


class CardsTest(unittest.TestCase):
    def test_search_card(self):
        html = """
        <div class="list-col">
          <div class="thumb-overlay">
            <a href="/album/1000101/some-slug">
              <img data-original="https://cdn-msp3.reader.test/media/albums/1000101_3x4.jpg?v=1"
                   title="[示例] 海辺の日記" alt="">
            </a>
          </div>
          <span class="video-title title-truncate">[示例] 海辺の日記</span>
          <div class="title-truncate tags p-b-5">
            <a class="tag" href="/search/photos?search_query=C76">C76</a>
            <a class="tag" href="/search/photos?search_query=日常">日常</a>
          </div>
        </div>
        """
        items = parse_cards(html, HOST)
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["albumId"], "1000101")
        self.assertEqual(item["title"], "[示例] 海辺の日記")
        self.assertIn("1000101_3x4.jpg", item["cover"])
        self.assertEqual(item["tags"], ["C76", "日常"])

    def test_ignores_blank_cover_and_duplicate(self):
        html = """
        <div class="list-col">
          <a href="/album/1/x"><img data-original="https://cdn-msp.reader.test/media/albums/blank.jpg" title="a"></a>
        </div>
        <div class="list-col">
          <a href="/album/2/x"><img data-original="https://cdn-msp.reader.test/media/albums/2_3x4.jpg" title="b"></a>
          <a href="/album/2/x"><img data-original="https://cdn-msp.reader.test/media/albums/2_3x4.jpg" title="b"></a>
        </div>
        """
        items = parse_cards(html, HOST)
        self.assertEqual([item["albumId"] for item in items], ["2"])


class AlbumTest(unittest.TestCase):
    def test_album(self):
        html = """
        <html><body>
          <h1 id="book-name">纸飞机 紙飛機</h1>
          <div id="album_photo_cover">
            <img itemprop="image" src="https://cdn-msp2.reader.test/media/albums/1000201.jpg?u=1">
          </div>
          <span itemprop="author" data-type="author"><a>多作者</a></span>
          <span data-type="tags"><a>PIXIV</a><a>CG</a></span>
          <span class="pagecount">頁數:642</span>
          <span>上架日期 : 2021-01-07</span>
          <span>更新日期 : 2021-01-08</span>
          <div class="episode"><ul>
            <a href="/photo/1000201" data-album="1000201" data-index="0"><li><h3 class="h2_series">第1話</h3></li></a>
            <a href="/photo/1000203" data-album="1000203" data-index="1"><li><h3 class="h2_series">第2話 PART2</h3></li></a>
          </ul></div>
        </body></html>
        """
        album = parse_album(html, "1000201", HOST)
        self.assertEqual(album["title"], "纸飞机 紙飛機")
        self.assertEqual(album["authors"], ["多作者"])
        self.assertEqual(album["tags"], ["PIXIV", "CG"])
        self.assertEqual(album["pageCount"], 642)
        self.assertEqual(album["pubDate"], "2021-01-07")
        self.assertEqual(album["chapterCount"], 2)
        self.assertEqual([c["photoId"] for c in album["chapters"]], ["1000201", "1000203"])
        self.assertEqual(album["chapters"][1]["title"], "第2話 PART2")

    def test_album_without_chapters(self):
        html = "<html><body><h1 id='book-name'>单话</h1></body></html>"
        album = parse_album(html, "123", HOST)
        self.assertEqual(album["chapterCount"], 1)
        self.assertEqual(album["chapters"][0]["photoId"], "123")

    def test_polluted_author_block_is_capped(self):
        links = "".join(f'<a href="/search/photos?search_query=tag{i}">tag{i}</a>' for i in range(40))
        html = f"""
        <html><body>
          <h1 id="book-name">测试</h1>
          <span itemprop="author" data-type="author">{links}</span>
        </body></html>
        """
        album = parse_album(html, "1", HOST)
        self.assertEqual(len(album["authors"]), 3)
        self.assertEqual(album["authors"][0], "tag0")


class PhotoTest(unittest.TestCase):
    def test_photo(self):
        html = """
        <html><head>
          <meta property="og:title" content="第1話 雨后放晴|H漫內頁瀏覽">
        </head><body>
          <script>
            var scramble_id = 220980;
            var series_id = 1000301;
            var aid = 1000301;
            var sort = 1;
            var page_arr = ["00001.webp", "00002.webp"];
          </script>
          <div class="scramble-page" style="width:300px;aspect-ratio: 300 / 420;"></div>
          <div class="scramble-page" style="width:720px;aspect-ratio: 720 / 4200;"></div>
          <div class="scramble-page" style="width:720px;aspect-ratio: 720 / 4200;"></div>
          <div class="scramble-page" style="width:720px;aspect-ratio: 720 / 1600;"></div>
          <img src="https://cdn-msp2.reader.test/media/albums/blank.jpg"
               data-original="https://cdn-msp2.reader.test/media/photos/1000301/00002.webp"
               id="album_photo_00002.webp" data-page="1">
          <img src="https://cdn-msp2.reader.test/media/albums/blank.jpg"
               data-original="https://cdn-msp2.reader.test/media/photos/1000301/00001.webp"
               id="album_photo_00001.webp" data-page="0">
        </body></html>
        """
        photo = parse_photo(html, "1000301", HOST)
        self.assertEqual(photo["photoId"], "1000301")
        self.assertEqual(photo["albumId"], "1000301")
        self.assertEqual(photo["name"], "第1話 雨后放晴")
        self.assertEqual(photo["total"], 2)
        self.assertEqual(photo["scrambleId"], 220980)
        self.assertEqual(photo["aid"], 1000301)
        self.assertTrue(photo["longStrip"])
        self.assertTrue(photo["urls"][0].endswith("00001.webp"))
        self.assertTrue(photo["urls"][1].endswith("00002.webp"))

    def test_manga_is_not_long_strip(self):
        html = """
        <html><body>
          <script>var scramble_id = 220980; var series_id = 1000201; var aid = 1000201;</script>
          <div style="aspect-ratio: 1080 / 1920;"></div>
          <div style="aspect-ratio: 1080 / 1920;"></div>
          <div style="aspect-ratio: 1080 / 1920;"></div>
          <img data-original="https://cdn-msp.reader.test/media/photos/1000201/00001.webp" id="album_photo_00001.webp">
        </body></html>
        """
        photo = parse_photo(html, "1000201", HOST)
        self.assertFalse(photo["longStrip"])


if __name__ == "__main__":
    unittest.main()
