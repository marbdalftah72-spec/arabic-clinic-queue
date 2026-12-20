"""Custom departments + custom aging threshold.

Run from the repository root:
    python3 examples/custom_departments.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.queue_core import ClinicQueue, Department, Priority

departments = [
    Department("cardiology", "عيادة القلب", "K", default_service_minutes=15.0),
    Department("dermatology", "عيادة الجلدية", "D", default_service_minutes=8.0),
    Department("pharmacy", "الصيدلية", "P", default_service_minutes=3.0),
]

q = ClinicQueue(":memory:", departments=departments, aging_minutes=30)
for dept in ("cardiology", "dermatology", "pharmacy"):
    t = q.issue_ticket(dept, Priority.NORMAL)
    print(t.code, q.departments[dept].name_ar)
print("board:", q.board("cardiology"))
q.close()
