from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from app.validators.artifacts import ValidationRunner, _copy_application
from harness.contracts import Acceptance, Task


RECORDS = {
    "record_roundtrip": """
created = client.post('/records', json={'title': 'Independent title', 'description': 'roundtrip'})
assert created.status_code in (200, 201), f'create status was {created.status_code}'
record = created.json()
assert record['title'] == 'Independent title'
assert record in client.get('/records').json()
""",
    "blank_title_rejected": """
status = client.post('/records', json={'title': ''}).status_code
assert status == 422, f'blank title expected 422, got {status}'
""",
    "deletion": """
created = client.post('/records', json={'title': 'Delete this entry'}).json()
record_url = '/records/' + created['id']
assert client.delete(record_url).status_code in (200, 204)
assert client.delete(record_url).status_code == 404
assert created not in client.get('/records').json()
""",
}

VEHICLES = {
    "two_reservations": """
assert client.put('/campuses/Dongguan', json=quota).status_code == 200
a = client.post('/reservations', json=reservation).json()
b = client.post('/reservations', json={**reservation, 'plate_no': '鲁G12345E'}).json()
assert a['success'] and b['success']
assert client.get('/availability', params=availability).json()['remaining'] == 0
assert not client.post('/reservations', json={**reservation, 'plate_no': '鲁G12346'}).json()['success']
""",
    "payment_and_cancellation": """
assert client.put('/campuses/Dongguan', json=quota).status_code == 200
created = client.post('/reservations', json=reservation).json()
assert created['success']
rid = created['reservation_id']
assert client.post('/reservations/' + rid + '/pay').json()['success']
assert client.post('/reservations/' + rid + '/cancel').json()['success']
assert client.get('/availability', params=availability).json()['remaining'] == 2
with Path('data/payment_records.csv').open(encoding='utf-8') as f:
    assert any(row['campus'] == 'Dongguan' for row in csv.DictReader(f))
with Path('data/ketuo_reservation_archive.csv').open(encoding='utf-8') as f:
    assert any(row['status'] == 'cancelled' for row in csv.DictReader(f))
""",
}

_RUN_PROFILE = """
import csv
import json
from datetime import date, timedelta
from pathlib import Path
from fastapi.testclient import TestClient
from src.api import app

day = (date.today() + timedelta(days=1)).isoformat()
quota = {'weekday_quota': 2, 'rest_day_quota': 2, 'enabled': True, 'instruction': 'Test'}
reservation = {'name':'Alice','employee_id':'E001','mobile':'13800000000','campus':'Dongguan',
               'reservation_date':day,'plate_no':'鲁G12345'}
availability = {'campus': 'Dongguan', 'reservation_date': day}
failed = []
passed = 0
with TestClient(app) as client:
    for name, check in checks.items():
        try:
            exec(check)
            passed += 1
        except Exception as exc:
            failed.append({'check': name, 'detail': f'{type(exc).__name__}: {exc}'[:500]})
print('HARNESS_ACCEPTANCE=' + json.dumps({'passed': passed, 'failures': failed}))
"""


def evaluate(task: Task, root: Path, runner: ValidationRunner) -> Acceptance:
    checks = RECORDS if task == "records" else VEHICLES
    prefix = "HARNESS_ACCEPTANCE="
    report = Acceptance(expected=len(checks), exit_code=0)
    for name, script in checks.items():
        with tempfile.TemporaryDirectory(prefix="harness-acceptance-") as temp:
            workspace = Path(temp) / "application"
            _copy_application(root, workspace)
            result = runner([sys.executable, "-c", f"checks = {{ {name!r}: {script!r} }}\n" + _RUN_PROFILE],
                            workspace, 35)
        line = next((line for line in reversed(result.stdout.splitlines()) if line.startswith(prefix)), "")
        if result.returncode == 0 and line:
            parsed = json.loads(line[len(prefix):])
            report.passed += int(parsed["passed"] == 1 and not parsed["failures"])
            report.failures.extend(parsed["failures"])
        else:
            report.exit_code = result.returncode or 2
            report.failures.append({"check": name, "detail": (result.stdout + result.stderr)[-700:]})
    return report
