"""Reads the text of an admission letter. Runs as its own short process when the letter is a scan or a photograph, so the
website's memory is freed straight away. Everything happens on this computer; the letter itself is only read.

    python letter_reader.py <file> <ext>   ->  {"lines": [line, ...]} as JSON
"""
import io
import json
import logging
import os
import re
import subprocess
import sys
import tempfile

MAX_PAGES, MAX_SIDE = 3, 1500
_TIMEOUT = 80
_HERE = os.path.dirname(os.path.abspath(__file__))
_log = logging.getLogger(__name__)


def read(raw, ext):
    """(text, how): how is "text" (exact, from the PDF), "scan" (recognised, can contain mistakes) or None (not readable)."""
    if ext == ".pdf":
        try:
            import pypdf
            text = "\n".join((p.extract_text() or "") for p in pypdf.PdfReader(io.BytesIO(raw)).pages[:8])
        except Exception:
            text = ""
        if len("".join(text.split())) >= 60:
            return text, "text"
    handle, path = tempfile.mkstemp(suffix=ext)
    try:
        with os.fdopen(handle, "wb") as fh:
            fh.write(raw)
        done = subprocess.run([sys.executable, os.path.join(_HERE, "letter_reader.py"), path, ext], capture_output=True, timeout=_TIMEOUT, cwd=_HERE)
        lines = json.loads(done.stdout.decode("utf-8"))["lines"] if done.returncode == 0 else []
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        _log.error("The letter reader failed: %s", type(exc).__name__)
        lines = []
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    text = "\n".join(_spaced(line) for line in lines)
    return (text, "scan") if len("".join(text.split())) >= 20 else ("", None)


def _spaced(line):
    """The recogniser often drops spaces: 'DearAminaWanjiru' and '12November2026'."""
    line = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", line)
    line = re.sub(r"(?<=\d)(?=[A-Z][a-z]{2})", " ", line)
    return re.sub(r"(?<=[a-z]{3})(?=\d)", " ", line)


def _pages(path, ext):
    from PIL import Image, ImageOps
    if ext == ".pdf":
        import pypdfium2
        document = pypdfium2.PdfDocument(path)
        for n in range(min(len(document), MAX_PAGES)):
            page = document[n]
            yield page.render(scale=MAX_SIDE / max(page.get_size())).to_pil().convert("RGB")
    else:
        image = Image.open(path)
        image.draft("RGB", (MAX_SIDE * 2, MAX_SIDE * 2))
        image = ImageOps.exif_transpose(image).convert("RGB")
        image.thumbnail((MAX_SIDE, MAX_SIDE))
        yield image


def main(path, ext):
    import numpy
    from rapidocr_onnxruntime import RapidOCR
    engine = RapidOCR(use_cls=False, rec_batch_num=1, intra_op_num_threads=1, inter_op_num_threads=1)
    lines = []
    for image in _pages(path, ext):
        best = []
        for angle in (0, 90, 270, 180):
            result, _times = engine(numpy.array(image.rotate(angle, expand=True) if angle else image))
            found = [r[1] for r in result or [] if float(r[2]) > 0.6]
            best = max(best, found, key=lambda f: sum(map(len, f)))
            if sum(map(len, found)) > 150:
                break
        lines += best
    return lines


if __name__ == "__main__":
    sys.stdout.write(json.dumps({"lines": main(sys.argv[1], sys.argv[2])}))
