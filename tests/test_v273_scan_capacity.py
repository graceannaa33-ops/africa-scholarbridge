"""v27.3: uploads that wait for the reader leave the rest of the website free."""
import os
import runpy
import sys
import threading
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import reading_queue  # noqa: E402


class CapacityTests(unittest.TestCase):
    def test_waiting_uploads_leave_threads_for_other_pages(self):
        conf = runpy.run_path(os.path.join(ROOT, "gunicorn.conf.py"))
        self.assertGreaterEqual(conf["threads"] - reading_queue.IN_LINE, 4)

    def test_a_full_line_answers_at_once_and_recovers(self):
        ready, leave, results = threading.Barrier(reading_queue.AT_ONCE + 1), threading.Event(), []

        def hold():
            with reading_queue.turn(5):
                ready.wait(5)
                leave.wait(10)

        def wait():
            with reading_queue.turn(10):
                results.append("read")
        holders = [threading.Thread(target=hold) for _ in range(reading_queue.AT_ONCE)]
        [t.start() for t in holders]
        ready.wait(5)
        waiters = [threading.Thread(target=wait) for _ in range(reading_queue.IN_LINE - reading_queue.AT_ONCE)]
        [t.start() for t in waiters]
        for _ in range(200):
            if reading_queue._line._value == 0:
                break
            threading.Event().wait(.01)
        with self.assertRaises(reading_queue.Busy):
            with reading_queue.turn(10):
                pass
        leave.set()
        [t.join() for t in holders + waiters]
        self.assertEqual(len(results), len(waiters), "everybody in the line had a turn")
        self.assertEqual((reading_queue._line._value, reading_queue._slots._value), (reading_queue.IN_LINE, reading_queue.AT_ONCE))


if __name__ == "__main__":
    unittest.main()
