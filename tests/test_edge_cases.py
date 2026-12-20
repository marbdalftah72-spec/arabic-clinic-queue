"""Edge cases: lifecycle guards, estimates, stats, HTTP errors."""
import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.queue_core import ClinicQueue, Department, Priority, QueueError, Status
from app.server import make_handler


class FakeClock:
    def __init__(self, start=1_700_000_000.0):
        self.now = start
    def __call__(self):
        return self.now
    def advance(self, minutes):
        self.now += minutes * 60.0


class LifecycleEdgeTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.q = ClinicQueue(":memory:", aging_minutes=45, clock=self.clock)
    def tearDown(self):
        self.q.close()

    def test_cancel_waiting_and_called(self):
        a = self.q.issue_ticket("general")
        self.assertEqual(self.q.cancel(a.id).status, Status.CANCELLED)
        b = self.q.issue_ticket("general")
        self.q.call_next("general", "غرفة ١")
        self.assertEqual(self.q.cancel(b.id).status, Status.CANCELLED)

    def test_no_show_from_waiting_and_called(self):
        a = self.q.issue_ticket("general")
        self.assertEqual(self.q.mark_no_show(a.id).status, Status.NO_SHOW)
        b = self.q.issue_ticket("general")
        self.q.call_next("general", "غرفة ١")
        self.assertEqual(self.q.mark_no_show(b.id).status, Status.NO_SHOW)

    def test_finish_directly_from_called(self):
        t = self.q.issue_ticket("general")
        self.q.call_next("general", "غرفة ١")
        self.assertEqual(self.q.finish(t.id).status, Status.DONE)

    def test_recall_rejected_when_not_called(self):
        t = self.q.issue_ticket("general")
        with self.assertRaises(QueueError):
            self.q.recall(t.id)

    def test_terminal_tickets_cannot_transition(self):
        t = self.q.issue_ticket("general")
        self.q.cancel(t.id)
        for fn in (self.q.start_serving, self.q.finish, self.q.cancel, self.q.mark_no_show):
            with self.assertRaises(QueueError):
                fn(t.id)

    def test_call_next_requires_counter(self):
        self.q.issue_ticket("general")
        with self.assertRaises(QueueError):
            self.q.call_next("general", "   ")

    def test_unknown_ticket_and_code_rejected(self):
        with self.assertRaises(QueueError):
            self.q.start_serving(9999)
        with self.assertRaises(QueueError):
            self.q.get_by_code("Z-999")

    def test_get_by_code_is_case_insensitive(self):
        t = self.q.issue_ticket("dental")
        self.assertEqual(self.q.get_by_code("b-001").id, t.id)

    def test_patient_ref_reusable_after_ticket_closes(self):
        a = self.q.issue_ticket("general", patient_ref="file-9")
        self.q.cancel(a.id)
        b = self.q.issue_ticket("general", patient_ref="file-9")
        self.assertEqual(b.code, "A-002")

    def test_empty_patient_ref_never_duplicates(self):
        self.q.issue_ticket("general")
        self.q.issue_ticket("general")  # no ref -> no duplicate check

    def test_position_rejected_when_not_waiting(self):
        t = self.q.issue_ticket("general")
        self.q.call_next("general", "غرفة ١")
        with self.assertRaises(QueueError):
            self.q.position(t.id)

    def test_aged_tickets_keep_fifo_among_themselves(self):
        first = self.q.issue_ticket("general", Priority.NORMAL)
        self.clock.advance(1)
        second = self.q.issue_ticket("general", Priority.NORMAL)
        self.clock.advance(60)
        urgent = self.q.issue_ticket("general", Priority.URGENT)
        order = [t.id for t in self.q.waiting("general")]
        self.assertEqual(order, [first.id, second.id, urgent.id])

    def test_assisted_does_not_age(self):
        # Aging only promotes NORMAL tickets (documented behaviour).
        assisted = self.q.issue_ticket("general", Priority.ASSISTED)
        self.clock.advance(120)
        urgent = self.q.issue_ticket("general", Priority.URGENT)
        order = [t.id for t in self.q.waiting("general")]
        self.assertEqual(order, [urgent.id, assisted.id])

    def test_estimate_counts_half_slot_for_serving(self):
        first = self.q.issue_ticket("general")
        second = self.q.issue_ticket("general")
        self.q.call_next("general", "غرفة ١")
        est = self.q.estimate_wait(second.id)
        self.assertEqual(est.position, 1)
        self.assertEqual(est.minutes, 5.0)  # 0 ahead + 0.5 serving x 10 min

    def test_board_next_codes_capped_at_five(self):
        for _ in range(8):
            self.q.issue_ticket("general")
        board = self.q.board("general")
        self.assertEqual(board["waiting_count"], 8)
        self.assertEqual(len(board["next_codes"]), 5)

    def test_stats_empty_and_no_show_rate(self):
        empty = self.q.stats("general")
        self.assertEqual(empty["total_tickets"], 0)
        self.assertIsNone(empty["avg_wait_minutes"])
        self.assertIsNone(empty["no_show_rate"])
        a = self.q.issue_ticket("general")
        self.q.mark_no_show(a.id)
        b = self.q.issue_ticket("general")
        self.q.call_next("general", "غرفة ١")
        self.q.finish(b.id)
        self.assertEqual(self.q.stats("general")["no_show_rate"], 0.5)

    def test_custom_departments(self):
        q = ClinicQueue(":memory:", departments=[
            Department("cardiology", "عيادة القلب", "K", 15.0)], clock=self.clock)
        self.assertEqual(q.issue_ticket("cardiology").code, "K-001")
        with self.assertRaises(QueueError):
            q.issue_ticket("general")
        q.close()

    def test_departments_are_isolated(self):
        self.q.issue_ticket("general", Priority.URGENT)
        dental = self.q.issue_ticket("dental", Priority.NORMAL)
        called = self.q.call_next("dental", "غرفة ٢")
        self.assertEqual(called.id, dental.id)
        self.assertEqual(len(self.q.waiting("general")), 1)


class HttpEdgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.queue = ClinicQueue(":memory:")
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(cls.queue))
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.queue.close()

    def _raw(self, method, path, payload=None):
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=data, method=method,
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=5) as res:
                return res.status, json.loads(res.read().decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode())

    def test_departments_endpoint_lists_four(self):
        status, body = self._raw("GET", "/api/departments")
        self.assertEqual(status, 200)
        self.assertEqual(len(body["departments"]), 4)
        self.assertIn("name_ar", body["departments"][0])

    def test_unknown_department_is_400(self):
        status, body = self._raw("POST", "/api/tickets", {"department": "xray"})
        self.assertEqual(status, 400)
        self.assertIn("error", body)

    def test_invalid_priority_is_400(self):
        status, _ = self._raw("POST", "/api/tickets",
                              {"department": "general", "priority": "vip"})
        self.assertEqual(status, 400)

    def test_unknown_action_is_400(self):
        _, ticket = self._raw("POST", "/api/tickets", {"department": "lab"})
        status, _ = self._raw("POST", f"/api/tickets/{ticket['id']}/action",
                              {"action": "explode"})
        self.assertEqual(status, 400)

    def test_call_next_empty_returns_null_ticket(self):
        status, body = self._raw("POST", "/api/call-next",
                                 {"department": "pediatrics", "counter": "غرفة ١"})
        self.assertEqual(status, 200)
        self.assertIsNone(body["ticket"])

    def test_unknown_path_is_404(self):
        status, _ = self._raw("POST", "/api/nope", {})
        self.assertEqual(status, 404)

    def test_stats_endpoint(self):
        status, body = self._raw("GET", "/api/stats")
        self.assertEqual(status, 200)
        self.assertEqual(body["department"], "all")


if __name__ == "__main__":
    unittest.main()
