"""v27.4: the same documents are read with less memory, and large pictures are opened one at a time."""
import io
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_platform_workflows  # noqa: E402,F401  (prepares the test database)
import app as app_module  # noqa: E402
import reading_queue  # noqa: E402
import small_memory  # noqa: E402
import travel_ocr  # noqa: E402
from PIL import Image, ImageDraw, ImageOps  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def picture(size=(1400, 1000), **save):
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    for i, line in enumerate(("REPUBLIC OF TESTLAND", "PASSPORT", "OKELLO COLLINS", "15 MAR 2000")):
        draw.text((60, 60 + i * 140), line, fill="black", font_size=70)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=90, **save)
    return out.getvalue()


class SameResultTests(unittest.TestCase):
    def test_engine_gives_the_same_result_as_the_library_itself(self):
        import numpy
        from rapidocr_onnxruntime import RapidOCR
        array = numpy.array(Image.open(io.BytesIO(picture())))
        plain, _t = RapidOCR(use_cls=False, rec_batch_num=1, intra_op_num_threads=1, inter_op_num_threads=1)(array)
        small, _t = small_memory.engine()(array)
        self.assertGreaterEqual(len(plain), 4)
        self.assertEqual(plain, small)

    def test_the_library_is_left_as_it_was(self):
        import rapidocr_onnxruntime.main as rapid
        before = rapid.TextDetector
        small_memory.engine()
        self.assertIs(rapid.TextDetector, before)

    def test_turned_photo_has_the_same_pixels(self):
        for turn in (None, 3, 6, 8):
            exif = Image.Exif()
            if turn:
                exif[0x112] = turn
            raw = picture(exif=exif)
            self.assertEqual(small_memory.upright(Image.open(io.BytesIO(raw))).tobytes(),
                             ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB").tobytes())

    def test_blank_page_measure_is_the_same(self):
        import numpy
        for image in (Image.open(io.BytesIO(picture())).convert("L"), Image.new("L", (300, 200), 255), Image.linear_gradient("L")):
            self.assertAlmostEqual(small_memory.spread(image), float(numpy.asarray(image).std()), places=9)

    def test_reader_program_still_reads(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "a.jpg")
            with open(path, "wb") as fh:
                fh.write(picture())
            done = subprocess.run([sys.executable, os.path.join(ROOT, "travel_ocr.py"), path, ".jpg"], capture_output=True, cwd=ROOT, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr[-300:])
        self.assertIn(b"PASSPORT", done.stdout)

    def test_limits_apply_to_the_reader_program_only(self):
        if sys.platform.startswith("linux"):
            import resource
            self.assertNotEqual(resource.getrlimit(resource.RLIMIT_DATA)[0], small_memory.READER_LIMIT_MB * 1024 * 1024)
        self.assertTrue(callable(travel_ocr.main))


class OneByOneTests(unittest.TestCase):
    def test_checks_never_overlap(self):
        now, most = [0], [0]

        def check(_name, _raw):
            now[0] += 1
            most[0] = max(most[0], now[0])
            time.sleep(.02)
            now[0] -= 1
        checked = reading_queue.one_by_one(check)
        threads = [threading.Thread(target=checked, args=("a.jpg", b"x")) for _ in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(most[0], 1)

    def test_a_large_picture_waits_for_the_reader(self):
        out = io.BytesIO()
        Image.new("L", (5000, 4000)).save(out, "PNG")
        self.assertTrue(reading_queue._large(out.getvalue()))
        self.assertFalse(reading_queue._large(picture()))
        self.assertFalse(reading_queue._large(b"%PDF-1.4"))
        self.assertFalse(reading_queue._large(b"not a picture"))
        with mock.patch.object(reading_queue, "WAIT_SECONDS", .05), mock.patch.object(reading_queue, "_slots", threading.BoundedSemaphore(1)), reading_queue.turn(1):
            self.assertEqual(app_module._application_upload_validation("a.png", out.getvalue()), reading_queue.BUSY)
        self.assertIsNone(app_module._application_upload_validation("a.png", out.getvalue()))

    def test_the_file_rules_are_the_same(self):
        import application_documents
        for name, raw in (("a.exe", b"x"), ("a.jpg", b""), ("a.png", picture()), ("a.jpg", picture()[:3000]), ("a.jpg", picture()), ("a.pdf", b"%PDF-1.4 nothing")):
            self.assertEqual(app_module._application_upload_validation(name, raw), application_documents.validate_application_upload(name, raw), name)


if __name__ == "__main__":
    unittest.main()
