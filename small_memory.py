"""Keeps the website and its document reader small enough for a low-cost server. What is read and decided stays the same.

The reader (travel_ocr.py, letter_reader.py) used to hold three recognition models at once and to keep memory that it no
longer needed. Here each model is loaded for its own step and released afterwards; the models, the picture size and the
calculation are the same, so the text is the same.
"""
import ctypes
import gc
import sys

READER_LIMIT_MB = 400  # a file that needs more ends only its own reader; staff then check the document


def _libc():
    if not sys.platform.startswith("linux"):
        return None
    try:
        libc = ctypes.CDLL(None)
        return libc if hasattr(libc, "mallopt") and hasattr(libc, "malloc_trim") else None
    except OSError:
        return None


def return_unused(block_kb=1024):
    """Give freed memory back to the system instead of keeping it: one shared pool, large blocks returned at once."""
    libc = _libc()
    if libc:
        for option, value in ((-8, 1), (-1, 128 * 1024), (-3, block_kb * 1024)):  # arenas, trim and large-block threshold
            libc.mallopt(option, value)


def upright(image):
    """The picture turned the way the phone held it, in RGB: the same pixels without extra copies of a large photo."""
    from PIL import ImageOps
    ImageOps.exif_transpose(image, in_place=True)
    return image if image.mode == "RGB" else image.convert("RGB")


def spread(grey):
    """Standard deviation of a grey picture, from its 256 counts instead of a table eight times its size."""
    counts = grey.histogram()
    total = sum(counts)
    mean = sum(value * count for value, count in enumerate(counts)) / total
    return (sum(count * (value - mean) ** 2 for value, count in enumerate(counts)) / total) ** .5


def release():
    gc.collect()
    libc = _libc()
    if libc:
        libc.malloc_trim(0)


def reader_process():
    """Called first by the two reader programs. The limit protects the website: if memory ever runs short, the reader is
    the one that stops, not the site."""
    return_unused(8192)  # larger blocks: noticeably faster, about the same peak
    if sys.platform.startswith("linux"):
        import resource
        hard = resource.getrlimit(resource.RLIMIT_DATA)[1]
        limit = READER_LIMIT_MB * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_DATA, (limit if hard == resource.RLIM_INFINITY else min(limit, hard), hard))
        try:
            with open("/proc/self/oom_score_adj", "w") as fh:
                fh.write("900")
        except OSError:
            pass


class _Step:
    """One step of RapidOCR. Its model is loaded when the step runs and released when it ends."""

    def __init__(self, kind, config):
        self.kind, self.config = kind, config

    def __call__(self, *args, **kwargs):
        step = self.kind(self.config)
        try:
            return step(*args, **kwargs)
        finally:
            del step
            release()


def engine():
    """The same RapidOCR engine with the same settings as before."""
    import rapidocr_onnxruntime.main as rapid
    kinds = rapid.TextDetector, rapid.TextClassifier, rapid.TextRecognizer
    try:
        rapid.TextDetector, rapid.TextClassifier, rapid.TextRecognizer = [lambda config, kind=kind: _Step(kind, config) for kind in kinds]
        return rapid.RapidOCR(use_cls=False, rec_batch_num=1, intra_op_num_threads=1, inter_op_num_threads=1)
    finally:
        rapid.TextDetector, rapid.TextClassifier, rapid.TextRecognizer = kinds
