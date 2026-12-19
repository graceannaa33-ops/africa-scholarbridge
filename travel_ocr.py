"""Reads the text in a photo or scan of a passport or visa. Runs as its own short process (see travel_check.py), so
the website's memory is freed straight away. Everything happens on this computer: nothing is sent to another service.

    python travel_ocr.py <file> <ext>      ->  {"turns": [[line, ...], ...], "qr": [text, ...], "blank": false} as JSON
    python travel_ocr.py <file> <ext> qr   ->  {"qr": [text, ...]}: only the QR codes, which is much faster
"""
import json
import sys

MAX_SIDE = 1150
MAX_PAGES = 2
MAX_PIXELS = 60_000_000  # larger pictures are refused before they are opened in memory


def pages(path, ext, size=1):
    from PIL import Image

    import small_memory
    if ext == ".pdf":
        import pypdfium2
        document = pypdfium2.PdfDocument(path)
        for n in range(min(len(document), MAX_PAGES)):
            page = document[n]
            yield page.render(scale=MAX_SIDE * size / max(page.get_size())).to_pil().convert("RGB")
    else:
        image = Image.open(path)
        if image.width * image.height > MAX_PIXELS:
            raise ValueError("picture too large")
        image.draft("RGB", (MAX_SIDE * 2, MAX_SIDE * 2))
        image = small_memory.upright(image)
        if size > 1:
            factor = MAX_SIDE * size / max(image.size)
            image = image.resize((max(1, round(image.width * factor)), max(1, round(image.height * factor))))
        yield image


def qr_codes(path, ext):
    """Text of every QR code. Each page is read at two sizes because small codes are missed at one of them."""
    import cv2
    import numpy
    found = []
    detector = cv2.QRCodeDetector()
    for scale in (1, 2):
        for image in pages(path, ext, scale):
            grey = cv2.cvtColor(numpy.array(image), cv2.COLOR_RGB2GRAY)
            image.close()  # a large photo is not kept in memory three times
            ok, texts, _points, _codes = detector.detectAndDecodeMulti(grey)
            del grey
            found += [t for t in (texts if ok else []) if t and t not in found]
        if found:
            break
    return found


def blank(path, ext):
    """True when nothing at all is drawn on the pages."""
    import small_memory
    return all(small_memory.spread(image.convert("L")) < 1.5 for image in pages(path, ext))


def main(path, ext):
    import numpy
    import small_memory
    import travel_check
    engine = small_memory.engine()
    turns = []
    for image in pages(path, ext):
        image.thumbnail((MAX_SIDE, MAX_SIDE))
        for angle in (0, 90, 270, 180):
            result, _times = engine(numpy.array(image.rotate(angle, expand=True) if angle else image))
            lines = [r[1] for r in result or []]
            turns.append(lines)
            if travel_check.looks_like_travel_document(lines) or "ASSISTANCERECORD" in "".join(lines).upper().replace(" ", ""):
                return turns
    return turns


if __name__ == "__main__":
    import small_memory
    small_memory.reader_process()
    file, kind = sys.argv[1], sys.argv[2]
    if sys.argv[3:] == ["qr"]:
        result = {"qr": qr_codes(file, kind)}
    elif blank(file, kind):
        result = {"turns": [], "qr": [], "blank": True}
    else:
        result = {"turns": main(file, kind), "qr": qr_codes(file, kind), "blank": False}
    sys.stdout.write(json.dumps(result))
