"""Core queue engine for an Arabic RTL clinic queue system.

Original implementation written for this project. Standard library only.

Design notes
------------
* Tickets are identified by a short human code (e.g. ``A-014``) built from a
  per-department prefix and a daily sequence number.
* Ordering is priority-first with an *aging* guard: a normal ticket that has
  waited longer than ``aging_minutes`` is promoted ahead of newer urgent
  tickets, so nobody starves in the waiting room forever.
* Wait estimates are honest: they are derived from the measured average
  service duration of completed tickets in the same department. Until enough
  tickets complete, a configurable default is used and flagged as such.
* State lives in SQLite; every mutating operation runs inside a transaction
  so two reception desks cannot call the same ticket twice.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable, Optional


class Priority(str, Enum):
    URGENT = "urgent"      # طبيًا عاجل
    ASSISTED = "assisted"  # يحتاج مساعدة (كبار سن / ذوو احتياجات)
    NORMAL = "normal"      # عادي


class Status(str, Enum):
    WAITING = "waiting"
    CALLED = "called"
    SERVING = "serving"
    DONE = "done"
    NO_SHOW = "no_show"
    CANCELLED = "cancelled"


ACTIVE_STATUSES = (Status.WAITING.value, Status.CALLED.value, Status.SERVING.value)

# Lower number = called earlier (before aging is applied).
_PRIORITY_RANK = {Priority.URGENT: 0, Priority.ASSISTED: 1, Priority.NORMAL: 2}


class QueueError(Exception):
    """Raised for invalid queue operations (bad transition, duplicate, ...)."""


@dataclass
class Ticket:
    id: int
    code: str
    department: str
    priority: Priority
    status: Status
    patient_ref: str = ""          # optional opaque reference, never a name requirement
    counter: Optional[str] = None  # room / desk that called the ticket
    created_at: float = 0.0
    called_at: Optional[float] = None
    started_at: Optional[float] = None
    finished_at: Optional[float] = None

    def wait_seconds(self, now: float) -> float:
        end = self.called_at if self.called_at is not None else now
        return max(0.0, end - self.created_at)

    def service_seconds(self) -> Optional[float]:
        if self.started_at is None or self.finished_at is None:
            return None
        return max(0.0, self.finished_at - self.started_at)


@dataclass
class Department:
    key: str
    name_ar: str
    prefix: str
    default_service_minutes: float = 10.0


DEFAULT_DEPARTMENTS = [
    Department("general", "العيادة العامة", "A", 10.0),
    Department("dental", "عيادة الأسنان", "B", 20.0),
    Department("pediatrics", "عيادة الأطفال", "C", 12.0),
    Department("lab", "المختبر", "L", 6.0),
]


@dataclass
class Estimate:
    position: int               # 1-based place among waiting tickets
    minutes: float              # estimated wait
    based_on_measured: bool     # False -> configurable default was used
    sample_size: int            # completed tickets behind the average


class ClinicQueue:
    """Thread-safe clinic queue backed by SQLite."""

    def __init__(
        self,
        db_path: str | Path = ":memory:",
        departments: Optional[list[Department]] = None,
        aging_minutes: float = 45.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._clock = clock
        self.aging_seconds = aging_minutes * 60.0
        self.departments = {d.key: d for d in (departments or DEFAULT_DEPARTMENTS)}
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    # -- schema ---------------------------------------------------------
    def _init_schema(self) -> None:
        with self._lock, self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS tickets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    code TEXT NOT NULL,
                    department TEXT NOT NULL,
                    priority TEXT NOT NULL,
                    status TEXT NOT NULL,
                    patient_ref TEXT NOT NULL DEFAULT '',
                    counter TEXT,
                    created_at REAL NOT NULL,
                    called_at REAL,
                    started_at REAL,
                    finished_at REAL
                );
                CREATE INDEX IF NOT EXISTS idx_tickets_dept_status
                    ON tickets(department, status);
                CREATE TABLE IF NOT EXISTS counters (
                    department TEXT NOT NULL,
                    day TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    PRIMARY KEY (department, day)
                );
                """
            )

    # -- helpers --------------------------------------------------------
    def _now(self) -> float:
        return float(self._clock())

    def _dept(self, key: str) -> Department:
        try:
            return self.departments[key]
        except KeyError:
            raise QueueError(f"unknown department: {key}") from None

    @staticmethod
    def _row_to_ticket(row: sqlite3.Row) -> Ticket:
        return Ticket(
            id=row["id"],
            code=row["code"],
            department=row["department"],
            priority=Priority(row["priority"]),
            status=Status(row["status"]),
            patient_ref=row["patient_ref"],
            counter=row["counter"],
            created_at=row["created_at"],
            called_at=row["called_at"],
            started_at=row["started_at"],
            finished_at=row["finished_at"],
        )

    def _get(self, ticket_id: int) -> Ticket:
        row = self._conn.execute(
            "SELECT * FROM tickets WHERE id = ?", (ticket_id,)
        ).fetchone()
        if row is None:
            raise QueueError(f"unknown ticket id: {ticket_id}")
        return self._row_to_ticket(row)

    def get_by_code(self, code: str) -> Ticket:
        row = self._conn.execute(
            "SELECT * FROM tickets WHERE code = ? ORDER BY id DESC LIMIT 1",
            (code.strip().upper(),),
        ).fetchone()
        if row is None:
            raise QueueError(f"unknown ticket code: {code}")
        return self._row_to_ticket(row)

    # -- issuing --------------------------------------------------------
    def issue_ticket(
        self,
        department: str,
        priority: Priority = Priority.NORMAL,
        patient_ref: str = "",
    ) -> Ticket:
        dept = self._dept(department)
        priority = Priority(priority)
        now = self._now()
        day = time.strftime("%Y-%m-%d", time.localtime(now))
        with self._lock, self._conn:
            if patient_ref:
                dup = self._conn.execute(
                    "SELECT id FROM tickets WHERE department = ? AND patient_ref = ? "
                    "AND status IN (?, ?, ?)",
                    (department, patient_ref, *ACTIVE_STATUSES),
                ).fetchone()
                if dup is not None:
                    raise QueueError(
                        "patient already has an active ticket in this department"
                    )
            self._conn.execute(
                "INSERT INTO counters(department, day, seq) VALUES (?, ?, 1) "
                "ON CONFLICT(department, day) DO UPDATE SET seq = seq + 1",
                (department, day),
            )
            seq = self._conn.execute(
                "SELECT seq FROM counters WHERE department = ? AND day = ?",
                (department, day),
            ).fetchone()["seq"]
            code = f"{dept.prefix}-{seq:03d}"
            cur = self._conn.execute(
                "INSERT INTO tickets(code, department, priority, status, patient_ref, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (code, department, priority.value, Status.WAITING.value, patient_ref, now),
            )
            return self._get(cur.lastrowid)

    # -- ordering -------------------------------------------------------
    def _sort_key(self, ticket: Ticket, now: float) -> tuple:
        waited = now - ticket.created_at
        aged = waited >= self.aging_seconds and ticket.priority is Priority.NORMAL
        # Aged normal tickets jump ahead of fresh urgent ones, but never
        # ahead of other aged tickets (FIFO inside the aged group).
        group = 0 if aged else 1 + _PRIORITY_RANK[ticket.priority]
        return (group, ticket.created_at, ticket.id)

    def waiting(self, department: str) -> list[Ticket]:
        self._dept(department)
        now = self._now()
        rows = self._conn.execute(
            "SELECT * FROM tickets WHERE department = ? AND status = ?",
            (department, Status.WAITING.value),
        ).fetchall()
        tickets = [self._row_to_ticket(r) for r in rows]
        return sorted(tickets, key=lambda t: self._sort_key(t, now))

    def position(self, ticket_id: int) -> int:
        ticket = self._get(ticket_id)
        if ticket.status is not Status.WAITING:
            raise QueueError("ticket is not waiting")
        for i, t in enumerate(self.waiting(ticket.department), start=1):
            if t.id == ticket_id:
                return i
        raise QueueError("ticket not found in waiting list")  # pragma: no cover

    # -- lifecycle ------------------------------------------------------
    def call_next(self, department: str, counter: str) -> Optional[Ticket]:
        """Call the next waiting ticket to ``counter`` (room/desk label)."""
        self._dept(department)
        if not counter.strip():
            raise QueueError("counter label is required")
        with self._lock, self._conn:
            nxt = self.waiting(department)
            if not nxt:
                return None
            ticket = nxt[0]
            now = self._now()
            cur = self._conn.execute(
                "UPDATE tickets SET status = ?, counter = ?, called_at = ? "
                "WHERE id = ? AND status = ?",
                (Status.CALLED.value, counter.strip(), now, ticket.id, Status.WAITING.value),
            )
            if cur.rowcount != 1:  # another desk won the race
                return self.call_next(department, counter)
            return self._get(ticket.id)

    def _transition(
        self,
        ticket_id: int,
        allowed: tuple[Status, ...],
        target: Status,
        stamp: Optional[str] = None,
    ) -> Ticket:
        with self._lock, self._conn:
            ticket = self._get(ticket_id)
            if ticket.status not in allowed:
                raise QueueError(
                    f"cannot move ticket {ticket.code} from {ticket.status.value} to {target.value}"
                )
            now = self._now()
            if stamp:
                self._conn.execute(
                    f"UPDATE tickets SET status = ?, {stamp} = ? WHERE id = ?",
                    (target.value, now, ticket_id),
                )
            else:
                self._conn.execute(
                    "UPDATE tickets SET status = ? WHERE id = ?",
                    (target.value, ticket_id),
                )
            return self._get(ticket_id)

    def start_serving(self, ticket_id: int) -> Ticket:
        return self._transition(
            ticket_id, (Status.CALLED,), Status.SERVING, stamp="started_at"
        )

    def finish(self, ticket_id: int) -> Ticket:
        return self._transition(
            ticket_id, (Status.SERVING, Status.CALLED), Status.DONE, stamp="finished_at"
        )

    def mark_no_show(self, ticket_id: int) -> Ticket:
        return self._transition(
            ticket_id, (Status.CALLED, Status.WAITING), Status.NO_SHOW, stamp="finished_at"
        )

    def cancel(self, ticket_id: int) -> Ticket:
        return self._transition(
            ticket_id, (Status.WAITING, Status.CALLED), Status.CANCELLED, stamp="finished_at"
        )

    def recall(self, ticket_id: int) -> Ticket:
        """Send a called (not yet serving) ticket back to the waiting list."""
        with self._lock, self._conn:
            ticket = self._get(ticket_id)
            if ticket.status is not Status.CALLED:
                raise QueueError("only a called ticket can be recalled")
            self._conn.execute(
                "UPDATE tickets SET status = ?, counter = NULL, called_at = NULL WHERE id = ?",
                (Status.WAITING.value, ticket_id),
            )
            return self._get(ticket_id)

    # -- estimates & stats ----------------------------------------------
    def average_service_minutes(self, department: str) -> tuple[float, int, bool]:
        """(minutes, sample_size, measured?) for one department."""
        dept = self._dept(department)
        rows = self._conn.execute(
            "SELECT started_at, finished_at FROM tickets "
            "WHERE department = ? AND status = ? AND started_at IS NOT NULL "
            "AND finished_at IS NOT NULL ORDER BY finished_at DESC LIMIT 30",
            (department, Status.DONE.value),
        ).fetchall()
        durations = [
            max(0.0, r["finished_at"] - r["started_at"]) / 60.0 for r in rows
        ]
        if len(durations) >= 3:
            return sum(durations) / len(durations), len(durations), True
        return dept.default_service_minutes, len(durations), False

    def estimate_wait(self, ticket_id: int) -> Estimate:
        ticket = self._get(ticket_id)
        pos = self.position(ticket_id)
        avg, samples, measured = self.average_service_minutes(ticket.department)
        # People ahead of you must finish first; the one being served now
        # is approximated as half a slot.
        serving = self._conn.execute(
            "SELECT COUNT(*) AS n FROM tickets WHERE department = ? AND status IN (?, ?)",
            (ticket.department, Status.CALLED.value, Status.SERVING.value),
        ).fetchone()["n"]
        slots_ahead = max(0, pos - 1) + (0.5 if serving else 0.0)
        return Estimate(
            position=pos,
            minutes=round(slots_ahead * avg, 1),
            based_on_measured=measured,
            sample_size=samples,
        )

    def board(self, department: str) -> dict:
        """Snapshot for the waiting-room display."""
        dept = self._dept(department)
        now = self._now()
        called_rows = self._conn.execute(
            "SELECT * FROM tickets WHERE department = ? AND status IN (?, ?) "
            "ORDER BY called_at DESC",
            (department, Status.CALLED.value, Status.SERVING.value),
        ).fetchall()
        waiting = self.waiting(department)
        avg, samples, measured = self.average_service_minutes(department)
        return {
            "department": department,
            "name_ar": dept.name_ar,
            "now_serving": [
                {"code": r["code"], "counter": r["counter"], "status": r["status"]}
                for r in called_rows
            ],
            "waiting_count": len(waiting),
            "next_codes": [t.code for t in waiting[:5]],
            "avg_service_minutes": round(avg, 1),
            "estimate_measured": measured,
            "estimate_samples": samples,
            "updated_at": now,
        }

    def stats(self, department: Optional[str] = None) -> dict:
        where = "WHERE department = ?" if department else ""
        params: tuple = (department,) if department else ()
        rows = self._conn.execute(
            f"SELECT status, created_at, called_at, started_at, finished_at "
            f"FROM tickets {where}",
            params,
        ).fetchall()
        by_status: dict[str, int] = {}
        waits, services = [], []
        for r in rows:
            by_status[r["status"]] = by_status.get(r["status"], 0) + 1
            if r["called_at"] is not None:
                waits.append(max(0.0, r["called_at"] - r["created_at"]) / 60.0)
            if r["started_at"] is not None and r["finished_at"] is not None:
                services.append(
                    max(0.0, r["finished_at"] - r["started_at"]) / 60.0
                )
        finished = by_status.get(Status.DONE.value, 0) + by_status.get(
            Status.NO_SHOW.value, 0
        )
        return {
            "department": department or "all",
            "total_tickets": len(rows),
            "by_status": by_status,
            "avg_wait_minutes": round(sum(waits) / len(waits), 1) if waits else None,
            "avg_service_minutes": (
                round(sum(services) / len(services), 1) if services else None
            ),
            "no_show_rate": (
                round(by_status.get(Status.NO_SHOW.value, 0) / finished, 3)
                if finished
                else None
            ),
        }

    def close(self) -> None:
        with self._lock:
            self._conn.close()
