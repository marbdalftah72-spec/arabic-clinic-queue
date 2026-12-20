"""HTTP layer: JSON API + static RTL frontend, standard library only.

Run:  python3 -m app.server --port 8765 --db clinic_queue.db
Then open http://127.0.0.1:8765/
"""

from __future__ import annotations

import argparse
import json
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .queue_core import ClinicQueue, Priority, QueueError

WEB_DIR = Path(__file__).resolve().parent.parent / "web"


def ticket_json(t) -> dict:
    return {
        "id": t.id,
        "code": t.code,
        "department": t.department,
        "priority": t.priority.value,
        "status": t.status.value,
        "counter": t.counter,
        "created_at": t.created_at,
        "called_at": t.called_at,
    }


def make_handler(queue: ClinicQueue):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):  # keep console clean
            pass

        # -- plumbing ---------------------------------------------------
        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, payload: dict) -> None:
            self._send(
                status,
                json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                "application/json; charset=utf-8",
            )

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if not length:
                return {}
            try:
                return json.loads(self.rfile.read(length).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                raise QueueError("invalid JSON body") from None

        # -- routes -----------------------------------------------------
        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path, query = parsed.path, parse_qs(parsed.query)
            try:
                if path == "/api/departments":
                    self._json(200, {"departments": [
                        {"key": d.key, "name_ar": d.name_ar, "prefix": d.prefix}
                        for d in queue.departments.values()
                    ]})
                elif path == "/api/board":
                    dept = (query.get("department") or ["general"])[0]
                    self._json(200, queue.board(dept))
                elif path == "/api/stats":
                    dept = (query.get("department") or [None])[0]
                    self._json(200, queue.stats(dept))
                elif path.startswith("/api/tickets/"):
                    code = path.rsplit("/", 1)[-1]
                    ticket = queue.get_by_code(code)
                    payload = ticket_json(ticket)
                    if ticket.status.value == "waiting":
                        est = queue.estimate_wait(ticket.id)
                        payload["position"] = est.position
                        payload["estimated_wait_minutes"] = est.minutes
                        payload["estimate_measured"] = est.based_on_measured
                    self._json(200, payload)
                else:
                    self._static(path)
            except QueueError as exc:
                self._json(400, {"error": str(exc)})

        def do_POST(self) -> None:
            path = urlparse(self.path).path
            try:
                body = self._body()
                if path == "/api/tickets":
                    ticket = queue.issue_ticket(
                        department=body.get("department", "general"),
                        priority=Priority(body.get("priority", "normal")),
                        patient_ref=str(body.get("patient_ref", ""))[:64],
                    )
                    est = queue.estimate_wait(ticket.id)
                    payload = ticket_json(ticket)
                    payload.update(
                        position=est.position,
                        estimated_wait_minutes=est.minutes,
                        estimate_measured=est.based_on_measured,
                    )
                    self._json(201, payload)
                elif path == "/api/call-next":
                    ticket = queue.call_next(
                        body.get("department", "general"),
                        str(body.get("counter", "")),
                    )
                    self._json(200, {"ticket": ticket_json(ticket) if ticket else None})
                elif path.startswith("/api/tickets/") and path.endswith("/action"):
                    ticket_id = int(path.split("/")[3])
                    action = body.get("action")
                    actions = {
                        "start": queue.start_serving,
                        "finish": queue.finish,
                        "no_show": queue.mark_no_show,
                        "cancel": queue.cancel,
                        "recall": queue.recall,
                    }
                    if action not in actions:
                        raise QueueError(f"unknown action: {action}")
                    self._json(200, ticket_json(actions[action](ticket_id)))
                else:
                    self._json(404, {"error": "not found"})
            except (QueueError, ValueError) as exc:
                self._json(400, {"error": str(exc)})

        def _static(self, path: str) -> None:
            name = "index.html" if path in ("/", "") else path.lstrip("/")
            target = (WEB_DIR / name).resolve()
            if WEB_DIR.resolve() not in target.parents and target != WEB_DIR.resolve():
                self._json(403, {"error": "forbidden"})
                return
            if not target.is_file():
                self._json(404, {"error": "not found"})
                return
            content_type = mimetypes.guess_type(target.name)[0] or "text/plain"
            if content_type.startswith("text/") or content_type.endswith("javascript"):
                content_type += "; charset=utf-8"
            self._send(200, target.read_bytes(), content_type)

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description="Clinic queue server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--db", default="clinic_queue.db")
    args = parser.parse_args()
    queue = ClinicQueue(args.db)
    server = ThreadingHTTPServer((args.host, args.port), make_handler(queue))
    print(f"Clinic queue on http://{args.host}:{args.port}/  (db: {args.db})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        queue.close()


if __name__ == "__main__":
    main()
