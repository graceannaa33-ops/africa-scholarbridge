"""v27.1: scans are read in turn (v27.4: one at a time, or two with SCANS_AT_ONCE=2)."""
import io
import os
import sys
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_platform_workflows import _one, make_admin  # noqa: E402
from test_v17_student_journey import student  # noqa: E402
from test_v26_production import ready  # noqa: E402
from test_v27_admission_letters import letter  # noqa: E402
from test_v21_global_scholarships import page  # noqa: E402
import reading_queue  # noqa: E402


class QueueTests(unittest.TestCase):
    def test_in_turn_and_everybody_gets_a_turn(self):
        now, most, done, lock = [0], [0], [0], threading.Lock()

        def work():
            with reading_queue.turn(10):
                with lock:
                    now[0] += 1; most[0] = max(most[0], now[0])
                time.sleep(.05)
                with lock:
                    now[0] -= 1; done[0] += 1
        threads = [threading.Thread(target=work) for _ in range(reading_queue.IN_LINE)]
        [t.start() for t in threads]; [t.join() for t in threads]
        self.assertEqual((most[0], done[0]), (reading_queue.AT_ONCE, reading_queue.IN_LINE))

    def test_a_failure_gives_the_place_back(self):
        for _ in range(5):
            with self.assertRaises(ValueError):
                with reading_queue.turn(.1):
                    raise ValueError

    def test_a_full_queue_is_explained_and_changes_nothing(self):
        client, _e, app_id = ready("admission")
        before = [tuple(r) for r in [_one("SELECT COUNT(*), MAX(id) FROM application_documents WHERE application_id=?", (app_id,))]]
        _c, _e2, sent = student()
        admin = make_admin("Reviewer")
        with mock.patch.object(reading_queue, "AT_ONCE", 1), mock.patch.object(reading_queue, "_slots", threading.BoundedSemaphore(1)), \
                mock.patch.object(reading_queue, "WAIT_SECONDS", .05), reading_queue.turn(1):
            client.upload("passport")
            self.assertIn("Please wait a minute and upload it again", page("/application/documents-step", client))
            admin.post("/admin/admission-letters", {"application_id": str(sent), "letter": (io.BytesIO(letter()), "a.pdf")}, content_type="multipart/form-data")
        self.assertEqual([tuple(r) for r in [_one("SELECT COUNT(*), MAX(id) FROM application_documents WHERE application_id=?", (app_id,))]], before)
        self.assertEqual(_one("SELECT COUNT(*) FROM admission_letter_uploads WHERE application_id=?", (sent,))[0], 0)
        self.assertIn(client.upload("passport").status_code, (200, 302), "the next one works")


if __name__ == "__main__":
    unittest.main()
