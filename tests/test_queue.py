"""Tests for the clinic queue engine and HTTP API. Run: python3 -m unittest discover -s tests -v"""

import json
import sys
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.queue_core import ClinicQueue, Priority, QueueError, Status
from app.server import make_handler


class FakeClock:
    def __init__(self, start=1_700_000_000.0):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, minutes):
        self.now += minutes * 60.0


class QueueEngineTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.q = ClinicQueue(":memory:", aging_minutes=45, clock=self.clock)

    def tearDown(self):
        self.q.close()

    def test_ticket_codes_are_sequential_per_department(self):
        a = self.q.issue_ticket("general")
        b = self.q.issue_ticket("general")
        c = self.q.issue_ticket("dental")
        self.assertEqual((a.code, b.code, c.code), ("A-001", "A-002", "B-001"))

    def test_fifo_within_same_priority(self):
        first = self.q.issue_ticket("general")
        self.q.issue_ticket("general")
        called = self.q.call_next("general", "غرفة ١")
        self.assertEqual(called.id, first.id)
        self.assertEqual(called.status, Status.CALLED)

    def test_priority_order_urgent_then_assisted_then_normal(self):
        normal = self.q.issue_ticket("general", Priority.NORMAL)
        assisted = self.q.issue_ticket("general", Priority.ASSISTED)
        urgent = self.q.issue_ticket("general", Priority.URGENT)
        order = [t.id for t in self.q.waiting("general")]
        self.assertEqual(order, [urgent.id, assisted.id, normal.id])

    def test_aging_promotes_long_waiting_normal_ticket(self):
        old_normal = self.q.issue_ticket("general", Priority.NORMAL)
        self.clock.advance(46)  # past the 45-minute aging threshold
        urgent = self.q.issue_ticket("general", Priority.URGENT)
        order = [t.id for t in self.q.waiting("general")]
        self.assertEqual(order, [old_normal.id, urgent.id])

    def test_no_aging_before_threshold(self):
        normal = self.q.issue_ticket("general", Priority.NORMAL)
        self.clock.advance(44)
        urgent = self.q.issue_ticket("general", Priority.URGENT)
        order = [t.id for t in self.q.waiting("general")]
        self.assertEqual(order, [urgent.id, normal.id])

    def test_full_lifecycle_and_stats(self):
        t = self.q.issue_ticket("lab")
        self.clock.advance(5)
        self.q.call_next("lab", "شباك ٢")
        self.q.start_serving(t.id)
        self.clock.advance(6)
        done = self.q.finish(t.id)
        self.assertEqual(done.status, Status.DONE)
        stats = self.q.stats("lab")
        self.assertEqual(stats["avg_wait_minutes"], 5.0)
        self.assertEqual(stats["avg_service_minutes"], 6.0)
        self.assertEqual(stats["no_show_rate"], 0.0)

    def test_invalid_transitions_rejected(self):
        t = self.q.issue_ticket("general")
        with self.assertRaises(QueueError):
            self.q.finish(t.id)  # not called yet
        with self.assertRaises(QueueError):
            self.q.start_serving(t.id)

    def test_duplicate_active_patient_ref_rejected(self):
        self.q.issue_ticket("general", patient_ref="file-123")
        with self.assertRaises(QueueError):
            self.q.issue_ticket("general", patient_ref="file-123")
        # same ref in another department is fine
        self.q.issue_ticket("dental", patient_ref="file-123")

    def test_call_next_empty_queue_returns_none(self):
        self.assertIsNone(self.q.call_next("general", "غرفة ١"))

    def test_recall_returns_ticket_to_waiting(self):
        t = self.q.issue_ticket("general")
        self.q.call_next("general", "غرفة ١")
        back = self.q.recall(t.id)
        self.assertEqual(back.status, Status.WAITING)
        self.assertIsNone(back.counter)

    def test_estimate_uses_default_until_measured(self):
        self.q.issue_ticket("general")
        second = self.q.issue_ticket("general")
        est = self.q.estimate_wait(second.id)
        self.assertEqual(est.position, 2)
        self.assertFalse(est.based_on_measured)
        self.assertEqual(est.minutes, 10.0)  # one person ahead x 10 min default

    def test_estimate_switches_to_measured_average(self):
        for _ in range(3):  # three completed 4-minute services
            t = self.q.issue_ticket("lab")
            self.q.call_next("lab", "شباك ١")
            self.q.start_serving(t.id)
            self.clock.advance(4)
            self.q.finish(t.id)
        self.q.issue_ticket("lab")
        second = self.q.issue_ticket("lab")
        est = self.q.estimate_wait(second.id)
        self.assertTrue(est.based_on_measured)
        self.assertEqual(est.sample_size, 3)
        self.assertEqual(est.minutes, 4.0)

    def test_board_snapshot(self):
        self.q.issue_ticket("general")
        self.q.issue_ticket("general")
        self.q.call_next("general", "غرفة ٣")
        board = self.q.board("general")
        self.assertEqual(board["now_serving"][0]["code"], "A-001")
        self.assertEqual(board["now_serving"][0]["counter"], "غرفة ٣")
        self.assertEqual(board["waiting_count"], 1)
        self.assertEqual(board["next_codes"], ["A-002"])

    def test_unknown_department_rejected(self):
        with self.assertRaises(QueueError):
            self.q.issue_ticket("radiology")

    def test_persistence_across_reopen(self):
        import tempfile, os
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "q.db")
            q1 = ClinicQueue(path, clock=self.clock)
            q1.issue_ticket("general")
            q1.close()
            q2 = ClinicQueue(path, clock=self.clock)
            nxt = q2.issue_ticket("general")
            self.assertEqual(nxt.code, "A-002")  # sequence survived restart
            q2.close()


class HttpApiTests(unittest.TestCase):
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

    def _call(self, method, path, payload=None):
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=data,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=5) as res:
            return res.status, json.loads(res.read().decode())

    def test_issue_call_finish_flow(self):
        status, ticket = self._call(
            "POST", "/api/tickets", {"department": "dental", "priority": "urgent"}
        )
        self.assertEqual(status, 201)
        self.assertEqual(ticket["code"], "B-001")
        self.assertEqual(ticket["position"], 1)

        status, called = self._call(
            "POST", "/api/call-next", {"department": "dental", "counter": "غرفة ٢"}
        )
        self.assertEqual(called["ticket"]["code"], "B-001")

        tid = ticket["id"]
        self._call("POST", f"/api/tickets/{tid}/action", {"action": "start"})
        status, done = self._call(
            "POST", f"/api/tickets/{tid}/action", {"action": "finish"}
        )
        self.assertEqual(done["status"], "done")

        status, board = self._call("GET", "/api/board?department=dental")
        self.assertEqual(board["waiting_count"], 0)

    def test_frontend_is_rtl_arabic(self):
        with urllib.request.urlopen(
            f"http://127.0.0.1:{self.port}/", timeout=5
        ) as res:
            html = res.read().decode("utf-8")
        self.assertIn('dir="rtl"', html)
        self.assertIn('lang="ar"', html)


if __name__ == "__main__":
    unittest.main()
