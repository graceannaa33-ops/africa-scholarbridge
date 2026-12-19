"""Scans are read in turn, so many uploads at once cannot stop the whole website. Nothing about the checks changes.

At most two scans are read at the same time (v27.1); each needs 300 to 470 MB of memory for some seconds. Others wait.
v27.3: at most eight uploads are read or waiting, because each of them keeps one of the website's twelve request threads
busy and the other pages (and the hosting platform's health check) need the rest. Later ones are asked to try again.
"""
import threading
from contextlib import contextmanager

AT_ONCE, WAIT_SECONDS, IN_LINE = 2, 45, 8
_slots = threading.BoundedSemaphore(AT_ONCE)
_line = threading.BoundedSemaphore(IN_LINE)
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
