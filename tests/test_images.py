import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageChops, ImageDraw

from images import ImagePipeline, decode_image, get_num


class GetNumTest(unittest.TestCase):
    def test_not_scrambled(self):
        self.assertEqual(get_num(220980, 100, "00001.webp"), 0)
        self.assertEqual(get_num(0, 999999, "00001.webp"), 0)

    def test_old_fixed_ten(self):
        self.assertEqual(get_num(220980, 230927, "00001.webp"), 10)

    def test_known_vector_uses_filename_stem(self):
        # Cross-checked against the reference implementation: 1475681/00002 -> 8.
        self.assertEqual(get_num(220980, 1475681, "00002.webp"), 8)
        self.assertEqual(get_num(220980, 1475681, "00002"), 8)

    def test_new_chapter_known_values(self):
        self.assertEqual(get_num(220980, 1114751, "00001.webp"), 8)
        self.assertEqual(get_num(220980, 1114751, "00002.webp"), 10)
        self.assertEqual(get_num(220980, 1114751, "00010.webp"), 8)

    def test_different_aids(self):
        self.assertNotEqual(
            get_num(220980, 1114750, "00002.webp"),
            get_num(220980, 1475681, "00002.webp"),
        )


def reverse_bands(image: Image.Image, num: int) -> Image.Image:
    width, height = image.size
    band = height // num
    out = Image.new("RGB", (width, height))
    for index in range(num):
        out.paste(
            image.crop((0, index * band, width, (index + 1) * band)),
            (0, (num - 1 - index) * band),
        )
    return out


class DecodeTest(unittest.TestCase):
    def test_roundtrip(self):
        width, num, band = 90, 10, 80
        height = num * band
        original = Image.new("RGB", (width, height))
        draw = ImageDraw.Draw(original)
        for index in range(num):
            color = (20 + index * 20, (index * 53) % 256, 255 - index * 18)
            draw.rectangle((0, index * band, width, (index + 1) * band), fill=color)
            draw.line((0, index * band, width - 1, index * band + band - 1), fill=(255, 255, 255), width=2)

        scrambled = reverse_bands(original, num)
        buffer = io.BytesIO()
        scrambled.save(buffer, "PNG")

        decoded = decode_image(buffer.getvalue(), 220980, 1114751, "00002.webp")
        diff = ImageChops.difference(original.convert("RGB"), decoded.convert("RGB"))
        self.assertIsNone(diff.getbbox())

    def test_unscrambled_passthrough(self):
        image = Image.new("RGB", (30, 40), (12, 34, 56))
        buffer = io.BytesIO()
        image.save(buffer, "PNG")
        decoded = decode_image(buffer.getvalue(), 220980, 100, "00001.webp")
        self.assertEqual(decoded.size, (30, 40))

    def test_browsing_writes_no_page_cover_or_tile_until_explicit_cache(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = io.BytesIO()
            Image.new("RGB", (16, 13001)).save(data, "PNG")
            source = Mock(active_domain="reader.test")
            source.photo.return_value = {"total": 1, "photoId": "1", "urls": ["https://reader.test/1.png"]}
            source.fetch_image_bytes.return_value = data.getvalue()
            with patch("images.IMAGES_DIR", root / "images"), patch("images.ASSETS_DIR", root / "covers"):
                pipeline = ImagePipeline(source)
                pipeline.get_image("1", 1)
                pipeline.get_image_tile("1", 1, 4096, 4096)
                pipeline.get_asset("https://reader.test/cover.png")
                self.assertFalse(any(p.is_file() for p in root.rglob("*")))
                pipeline.get_image("1", 1, persist=True)
                self.assertEqual(pipeline.cached_pages("1"), 1)
                self.assertEqual(source.fetch_image_bytes.call_count, 2)

    def test_tall_image_tile_contains_the_requested_vertical_segment(self):
        image = Image.new("RGB", (40, 9000), (32, 128, 224))
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=92)

        pipeline = ImagePipeline(type("Source", (), {"active_domain": "reader.test"})())
        with patch.object(pipeline, "get_image", return_value=buffer.getvalue()):
            tile = Image.open(io.BytesIO(pipeline.get_image_tile("1", 1, 4096, 4096)))
        self.assertEqual(tile.size, (40, 4096))
        self.assertLessEqual(max(abs(actual - expected) for actual, expected in zip(tile.getpixel((0, 0)), (32, 128, 224))), 2)

    def test_export_chapter_creates_ordered_cbz_from_cached_pages(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            cache = root / "cache"
            images = cache / "images" / "v2" / "123"
            images.mkdir(parents=True)
            for index, color in enumerate(((255, 0, 0), (0, 255, 0)), 1):
                image = Image.effect_noise((64, 64), 100).convert("RGB")
                image.paste(color, (0, 0, 8, 8))
                image.save(images / f"{index:05d}.jpg", "JPEG", quality=100)
            with patch("images.CACHE_DIR", cache), patch("images.IMAGES_DIR", cache / "images"):
                archive_path, filename = ImagePipeline(object()).export_chapter("123", 2, "测试章节")
            self.assertEqual(filename, "测试章节.cbz")
            with zipfile.ZipFile(archive_path) as archive:
                self.assertEqual(archive.namelist(), ["00001.jpg", "00002.jpg"])


if __name__ == "__main__":
    unittest.main()
