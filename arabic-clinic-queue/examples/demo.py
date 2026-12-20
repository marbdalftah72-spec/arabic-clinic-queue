"""Scripted morning-rush demo — no server needed.

Run from the repository root:
    python3 examples/demo.py

Uses a fake clock, so the whole scenario (including the 45-minute aging
guard) plays out instantly and deterministically.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.queue_core import ClinicQueue, Priority


class FakeClock:
    def __init__(self, start=1_700_000_000.0):
        self.now = start
    def __call__(self):
        return self.now
    def advance(self, minutes):
        self.now += minutes * 60.0


def main() -> None:
    clock = FakeClock()
    q = ClinicQueue(":memory:", aging_minutes=45, clock=clock)

    print("== إصدار التذاكر / Issuing tickets ==")
    a1 = q.issue_ticket("general", Priority.NORMAL, patient_ref="file-101")
    a2 = q.issue_ticket("general", Priority.ASSISTED, patient_ref="file-102")
    a3 = q.issue_ticket("general", Priority.URGENT, patient_ref="file-103")
    b1 = q.issue_ticket("dental", Priority.NORMAL)
    for t in (a1, a2, a3, b1):
        est = q.estimate_wait(t.id)
        print(f"{t.code}  dept={t.department:<8} priority={t.priority.value:<8} "
              f"position={est.position} est_wait={est.minutes:.1f} min "
              f"(measured={est.based_on_measured})")

    print("\n== ترتيب الانتظار / Waiting order (urgent > assisted > normal) ==")
    print(" -> ".join(t.code for t in q.waiting("general")))

    print("\n== النداء والخدمة / Call & serve ==")
    called = q.call_next("general", "غرفة ١")
    print(f"called {called.code} to {called.counter}")
    q.start_serving(called.id)
    clock.advance(8)
    q.finish(called.id)
    print(f"finished {called.code} after 8 minutes")

    print("\n== حارس الشيخوخة / Aging guard ==")
    # a1 (normal) has now waited 8 min; push it past 45 and add a fresh urgent.
    clock.advance(40)
    a4 = q.issue_ticket("general", Priority.URGENT)
    print(f"a1 waited 48 min; fresh urgent is {a4.code}")
    print("order now:", " -> ".join(t.code for t in q.waiting("general")),
          " (aged normal first — nobody starves)")

    print("\n== لوحة الانتظار / Board ==")
    board = q.board("general")
    print(board)

    print("\n== إحصائيات / Stats ==")
    print(q.stats("general"))
    print(q.stats())
    q.close()


if __name__ == "__main__":
    main()
