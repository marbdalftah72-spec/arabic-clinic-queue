# Arabic Clinic Queue — نظام طابور العيادات

![Python](https://img.shields.io/badge/Python-3.10%2B-blue)
![Dependencies](https://img.shields.io/badge/dependencies-none-brightgreen)
![Tests](https://img.shields.io/badge/tests-42%20passing-brightgreen)
![License: MIT](https://img.shields.io/badge/License-MIT-green)

Arabic clinic queue system with priority scheduling, an anti-starvation
aging guard, and honest wait-time estimates — plus a full Arabic
right-to-left waiting-room board.

نظام طابور عيادات عربي كامل: إصدار تذاكر، أولويات طبية، حارس ضد
الانتظار اللانهائي، وتقدير صادق لوقت الانتظار، مع شاشة انتظار عربية
من اليمين لليسار.

Built by **Ammar Studio** — AI engineering student, Egypt.
[LinkedIn](https://www.linkedin.com/in/ammar-abdelfttah-4279b0325/) ·
[GitHub](https://github.com/marbdalftah72-spec)

---

## Why this exists / ليه المشروع ده

Small clinics often run their waiting room on paper lists or shouting
names. That breaks down exactly when it matters: an urgent case arrives,
an elderly patient needs help, and someone who has waited an hour keeps
getting skipped. This system models that reality directly:

- **Priority that cannot starve anyone** — urgent first, but a normal
  ticket waiting 45+ minutes is promoted ahead of newer urgent tickets.
- **Estimates that admit their basis** — wait estimates come from the
  *measured* average service time once enough tickets complete; before
  that a configurable default is used and the API/UI flag it as
  default-based (`estimate_measured: false`) instead of pretending.
- **Zero dependencies** — Python standard library only (SQLite +
  `http.server`). No `pip install`, no build step; it runs anywhere
  Python 3.10+ runs, including an old reception-desk PC.

## Quick start / التشغيل

```bash
git clone https://github.com/marbdalftah72-spec/arabic-clinic-queue.git
cd arabic-clinic-queue

# 1) Run the server + RTL waiting-room board
python3 -m app.server --port 8765 --db clinic_queue.db
# open http://127.0.0.1:8765/

# 2) Or run the scripted demo (no server, fake clock, deterministic)
python3 examples/demo.py

# 3) Tests
python3 -m unittest discover -s tests -v   # 42 tests
```

## Demo output / مخرجات المثال

Real output of `python3 examples/demo.py` (scripted scenario, fake clock):

```text
== إصدار التذاكر / Issuing tickets ==
A-001  dept=general  priority=normal   position=3 est_wait=20.0 min (measured=False)
A-002  dept=general  priority=assisted position=2 est_wait=10.0 min (measured=False)
A-003  dept=general  priority=urgent   position=1 est_wait=0.0 min (measured=False)
B-001  dept=dental   priority=normal   position=1 est_wait=0.0 min (measured=False)

== ترتيب الانتظار / Waiting order (urgent > assisted > normal) ==
A-003 -> A-002 -> A-001

== النداء والخدمة / Call & serve ==
called A-003 to غرفة ١
finished A-003 after 8 minutes

== حارس الشيخوخة / Aging guard ==
a1 waited 48 min; fresh urgent is A-004
order now: A-001 -> A-004 -> A-002  (aged normal first — nobody starves)
```

More examples: [`examples/custom_departments.py`](examples/custom_departments.py)
(custom departments + aging threshold) and
[`examples/curl_examples.sh`](examples/curl_examples.sh) (full API walkthrough).

## How it works / إزاي بيشتغل

### Departments / الأقسام

Each department has an Arabic name, a ticket prefix (`A-014`) and a
default service time. Four ship by default; pass your own list to
`ClinicQueue(departments=[...])` to change them.

| Key | الاسم | Prefix | Default service |
|---|---|---|---|
| `general` | العيادة العامة | `A` | 10 min |
| `dental` | عيادة الأسنان | `B` | 20 min |
| `pediatrics` | عيادة الأطفال | `C` | 12 min |
| `lab` | المختبر | `L` | 6 min |

Ticket codes are sequential **per department per day** and the sequence
persists in SQLite across restarts.

### Priorities & the aging guard / الأولويات

```text
aged normal (waiting >= 45 min)   <- promoted first, FIFO among themselves
urgent                            <- طبيًا عاجل
assisted (elderly / needs help)   <- يحتاج مساعدة
normal                            <- عادي, FIFO
```

FIFO inside each group. The aging guard applies to *normal* tickets
only (assisted tickets already outrank normal ones), and the threshold
is configurable (`aging_minutes=45`).

### Honest wait estimates / تقدير وقت الانتظار

```text
estimated wait = (people ahead + 0.5 if someone is being served)
                 x average service time
```

- The average is **measured** from the last 30 completed tickets in the
  same department once at least 3 exist.
- Before that, the department's configurable default is used and the
  result is flagged `estimate_measured: false` with the sample size, so
  a UI can say "تقدير مبدئي" instead of showing a fake-precise number.

### Ticket lifecycle / دورة حياة التذكرة

```mermaid
stateDiagram-v2
    [*] --> waiting: issue_ticket
    waiting --> called: call_next(counter)
    called --> serving: start
    called --> done: finish
    serving --> done: finish
    called --> waiting: recall
    waiting --> no_show: no_show
    called --> no_show: no_show
    waiting --> cancelled: cancel
    called --> cancelled: cancel
```

Invalid transitions raise `QueueError` (HTTP 400) — e.g. you cannot
finish a ticket that was never called, and terminal tickets
(`done` / `no_show` / `cancelled`) cannot move again.

### Safety / الأمان التشغيلي

- **Duplicate guard**: one active ticket per `patient_ref` per
  department (the ref is an opaque file number, never a required name).
- **Transactional calling**: `call_next` updates with a status check
  inside a transaction, so two reception desks cannot call the same
  ticket twice.
- **Persistence**: all state, including the daily sequence, lives in
  SQLite and survives restarts.
- **Static-file guard**: the HTTP layer refuses paths outside `web/`.

## API (JSON)

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/departments` | list departments |
| POST | `/api/tickets` | issue ticket `{department, priority, patient_ref?}` → 201 + position + estimate |
| GET | `/api/tickets/{code}` | ticket + position + estimate (code is case-insensitive) |
| POST | `/api/call-next` | `{department, counter}` → next ticket, or `{"ticket": null}` when empty |
| POST | `/api/tickets/{id}/action` | `start` / `finish` / `no_show` / `cancel` / `recall` |
| GET | `/api/board?department=general` | waiting-room display snapshot (now serving, next 5 codes) |
| GET | `/api/stats?department=general` | counts, avg wait/service, no-show rate (omit dept = all) |

Errors return `{"error": "..."}` with HTTP 400 (bad department /
priority / action / transition) or 404 (unknown path).

```bash
curl -s -X POST http://127.0.0.1:8765/api/tickets \
  -H 'Content-Type: application/json' \
  -d '{"department":"general","priority":"urgent","patient_ref":"file-101"}'

curl -s -X POST http://127.0.0.1:8765/api/call-next \
  -H 'Content-Type: application/json' \
  -d '{"department":"general","counter":"غرفة ١"}'

curl -s "http://127.0.0.1:8765/api/board?department=general"
```

## Use as a library / الاستخدام كمكتبة

```python
from app.queue_core import ClinicQueue, Priority

q = ClinicQueue("clinic_queue.db", aging_minutes=45)
ticket = q.issue_ticket("general", Priority.ASSISTED, patient_ref="file-102")
print(ticket.code, q.estimate_wait(ticket.id))

called = q.call_next("general", "غرفة ١")
q.start_serving(called.id)
# ... consultation ...
q.finish(called.id)
print(q.board("general"))
print(q.stats("general"))
q.close()
```

## Project structure / بنية المشروع

```text
arabic-clinic-queue/
├── app/
│   ├── __init__.py        # public exports
│   ├── queue_core.py      # engine: priorities, aging, estimates, SQLite
│   └── server.py          # JSON API + static RTL frontend (stdlib http)
├── web/
│   ├── index.html         # Arabic RTL waiting-room board (lang=ar, dir=rtl)
│   ├── app.js
│   └── styles.css
├── examples/
│   ├── demo.py                  # scripted morning rush, fake clock
│   ├── custom_departments.py    # your own departments + threshold
│   └── curl_examples.sh         # full API walkthrough
└── tests/
    ├── test_queue.py       # engine + HTTP flows (17 tests)
    └── test_edge_cases.py  # lifecycle guards, stats, HTTP errors (25 tests)
```

## Tests / الاختبارات

```bash
python3 -m unittest discover -s tests -v
# Ran 42 tests in ~2s — OK
```

Coverage highlights: priority ordering, aging before/after the
threshold, FIFO among aged tickets, measured-vs-default estimate switch,
half-slot serving approximation, duplicate-ref guard (and reuse after
closing), recall/cancel/no-show paths, terminal-state guards,
persistence across reopen, department isolation, board cap at 5 next
codes, no-show rate, and HTTP 400/404 behaviour. A fake clock makes
every time-dependent test deterministic — no sleeping, no flakiness.

## Configuration / الإعدادات

| Option | Where | Default |
|---|---|---|
| `--host` / `--port` / `--db` | `python3 -m app.server` | `127.0.0.1` / `8765` / `clinic_queue.db` |
| `aging_minutes` | `ClinicQueue(...)` | `45` |
| `departments` | `ClinicQueue(...)` | general, dental, pediatrics, lab |
| `clock` | `ClinicQueue(...)` | `time.time` (injectable for tests) |

## Scope and limits (honest) / النطاق والحدود

Built and tested as a working single-clinic system. **Not yet included:**
staff authentication, SMS/WhatsApp notifications, multi-branch sync, or
printer integration. It has not been deployed in a real clinic yet; the
demo numbers come from a scripted simulation run, labelled as such.
The server binds to localhost by default — put it behind a proper
reverse proxy and add authentication before exposing it on a network.

## Roadmap / خطة التطوير

- [ ] Staff login + per-counter permissions
- [ ] WhatsApp/SMS "your turn is near" notifications
- [ ] Ticket printer (ESC/POS) integration
- [ ] Daily report export (CSV) from `/api/stats`
- [ ] Multi-branch sync

## License

MIT — see [LICENSE](LICENSE).


## 🖼️ Project Snapshot

<p align="center"><img src="https://capsule-render.vercel.app/api?type=waving&color=0:11998e,100:38ef7d&height=160&section=header&text=Arabic%20Clinic%20Queue&fontSize=36&fontColor=ffffff&animation=fadeIn" alt="Arabic Clinic Queue cover" width="100%"/></p>

<p align="center"><a href="https://github.com/marbdalftah72-spec/arabic-clinic-queue"><img src="https://github-readme-stats.vercel.app/api/pin/?username=marbdalftah72-spec&repo=arabic-clinic-queue&theme=tokyonight&hide_border=true" alt="Arabic Clinic Queue card"/></a></p>

<p align="center"><a href="https://marbdalftah72-spec.github.io/portfolio/">🌐 Portfolio</a> · <a href="https://github.com/marbdalftah72-spec">GitHub Profile</a></p>
