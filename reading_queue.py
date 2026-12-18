"""At most two scans are read at the same time (v27.1). Each needs about 400 MB of memory for some seconds, so many
uploads at once could stop the whole website. Others wait for their turn; nothing about the checks themselves changes."""
import threading
from contextlib import contextmanager

AT_ONCE, WAIT_SECONDS = 2, 45
_slots = threading.BoundedSemaphore(AT_ONCE)
BUSY = "Many documents are being checked at this moment, so yours was not saved. Please wait a minute and upload it again."


class Busy(Exception):
    pass


@contextmanager
def turn(wait=None):
    if not _slots.acquire(timeout=WAIT_SECONDS if wait is None else wait):
        raise Busy(BUSY)
    try:
        yield
    finally:
        _slots.release()
