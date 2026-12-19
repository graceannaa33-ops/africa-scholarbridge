"""Documents are opened and read in turn, so many uploads at once cannot use up the server's memory. The checks stay the same.

- One scan is read at a time (about 250 to 350 MB for some seconds). SCANS_AT_ONCE=2 suits a server with 2 GB of memory.
- At most five uploads are read or waiting. Each keeps one of the website's twelve request threads busy, and the other
  pages and the hosting platform's health check need the rest. Later uploads are asked to try again in a minute.
- Uploaded pictures are opened one by one to see whether they are damaged. A very large one takes the place of a scan.
"""
import os
import threading
from contextlib import contextmanager
from functools import wraps
from io import BytesIO

AT_ONCE = 2 if os.environ.get("SCANS_AT_ONCE", "").strip() == "2" else 1
WAIT_SECONDS, IN_LINE, LARGE_PICTURE = 75, 5, 16_000_000
_slots = threading.BoundedSemaphore(AT_ONCE)
_line = threading.BoundedSemaphore(IN_LINE)
_opening = threading.Lock()
BUSY = "Many documents are being checked at this moment, so yours was not saved. Please wait a minute and upload it again."


class Busy(Exception):
    pass


@contextmanager
def turn(wait=None):
    if not _line.acquire(blocking=False):
        raise Busy(BUSY)
    try:
        if not _slots.acquire(timeout=WAIT_SECONDS if wait is None else wait):
            raise Busy(BUSY)
        try:
            yield
        finally:
            _slots.release()
    finally:
        _line.release()


def _large(raw):
    """Looks only at the size written at the start of the file."""
    if raw[:5] == b"%PDF-":
        return False
    try:
        from PIL import Image
        with Image.open(BytesIO(raw)) as image:
            return image.width * image.height > LARGE_PICTURE
    except Exception:
        return False  # the check itself refuses it


def one_by_one(check):
    """The same file check (name, bytes) -> error or None, never two at once."""
    @wraps(check)
    def checked(filename, raw):
        if _large(raw):
            try:
                with turn():
                    return check(filename, raw)
            except Busy as busy:
                return str(busy)
        with _opening:
            return check(filename, raw)
    return checked
