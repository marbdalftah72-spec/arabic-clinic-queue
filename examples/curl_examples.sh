#!/usr/bin/env bash
# Start the server first:
#   python3 -m app.server --port 8765 --db clinic_queue.db
set -euo pipefail
BASE="${BASE:-http://127.0.0.1:8765}"

echo "== departments =="
curl -s "$BASE/api/departments"; echo

echo "== issue a normal ticket =="
curl -s -X POST "$BASE/api/tickets" -H 'Content-Type: application/json' \
  -d '{"department":"general","priority":"normal","patient_ref":"file-101"}'; echo

echo "== issue an urgent ticket =="
curl -s -X POST "$BASE/api/tickets" -H 'Content-Type: application/json' \
  -d '{"department":"general","priority":"urgent"}'; echo

echo "== look up a ticket by code =="
curl -s "$BASE/api/tickets/A-001"; echo

echo "== call next (urgent goes first) =="
curl -s -X POST "$BASE/api/call-next" -H 'Content-Type: application/json' \
  -d '{"department":"general","counter":"غرفة ١"}'; echo

echo "== board + stats =="
curl -s "$BASE/api/board?department=general"; echo
curl -s "$BASE/api/stats?department=general"; echo
