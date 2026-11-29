"""Public acceptance checks evaluated in the controller, outside the application."""
from __future__ import annotations

import csv
import io
import stat
import tempfile
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from time import sleep

from app.validators.artifacts import ValidationRunner, _copy_application
from harness.contracts import Acceptance, Task
from harness.probe import observe


def request(name, method, path, body=None, params=None):
    return {"name": name, "method": method, "path": path, "body": body, "params": params}


def require(condition, message: str):
    if not condition:
        raise ValueError(message)


def records_roundtrip(rows, _root):
    created = rows["created"]["body"]
    require(rows["created"]["status"] in (200, 201) and created["title"] == "Independent title", "Record was not created")
    require(rows["listed"]["status"] == 200 and created in rows["listed"]["body"], "Created record missing from listing")


def records_blank(rows, _root):
    require(rows["blank"]["status"] == 422, f"Blank title expected 422, got {rows['blank']['status']}")


def records_delete(rows, _root):
    require(rows["removed"]["status"] in (200, 204) and rows["again"]["status"] == 404, "Deletion did not remove the record")
    require(rows["listed"]["status"] == 200 and rows["created"]["body"] not in rows["listed"]["body"], "Deleted record still listed")


RECORDS = {
    "record_roundtrip": ([
        request("created", "POST", "/records", {"title": "Independent title", "description": "roundtrip"}),
        request("listed", "GET", "/records"),
    ], records_roundtrip),
    "blank_title_rejected": ([
        request("blank", "POST", "/records", {"title": ""}),
    ], records_blank),
    "deletion": ([
        request("created", "POST", "/records", {"title": "Delete this entry"}),
        request("removed", "DELETE", "/records/{created.body.id}"),
        request("again", "DELETE", "/records/{created.body.id}"),
        request("listed", "GET", "/records"),
    ], records_delete),
}


def vehicle_capacity(rows, _root):
    require(rows["configured"]["status"] == 200, "Campus configuration failed")
    require(rows["first"]["body"]["success"] is True and rows["second"]["body"]["success"] is True, "Expected both reservations")
    require(rows["availability"]["body"]["remaining"] == 0, "Expected no slots remaining")
    require(rows["third"]["body"]["success"] is False, "Reservation beyond capacity unexpectedly succeeded")


def _csv_rows(root: Path, name: str):
    data = root / "data"
    path = data / name
    if data.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
        raise ValueError("Invalid output CSV location")
    metadata = path.lstat()
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > 65536:
        raise ValueError("Expected bounded regular output CSV")
    with path.open("rb") as stream:
        content = stream.read(65537)
    if len(content) > 65536:
        raise ValueError("Output CSV exceeded its size limit")
    return csv.DictReader(io.StringIO(content.decode("utf-8")))


def vehicle_payment(rows, root):
    require(rows["configured"]["status"] == 200 and rows["first"]["body"]["success"] is True, "Reservation setup failed")
    require(rows["paid"]["body"]["success"] is True, "Payment failed")
    require(rows["cancelled"]["body"]["success"] is True, "Cancellation failed")
    require(rows["availability"]["body"]["remaining"] == 2, "Cancellation did not restore capacity")
    require(any(row.get("campus") == "Dongguan" for row in _csv_rows(root, "payment_records.csv")), "Payment was not persisted")
    require(any(row.get("status") == "cancelled" for row in _csv_rows(root, "ketuo_reservation_archive.csv")), "Cancellation was not persisted")


VEHICLES = {"two_reservations": vehicle_capacity, "payment_and_cancellation": vehicle_payment}


def vehicle_requests(name):
    day = (date.today() + timedelta(days=1)).isoformat()
    quota = {"weekday_quota": 2, "rest_day_quota": 2, "enabled": True, "instruction": "Test"}
    reservation = {"name": "Alice", "employee_id": "E001", "mobile": "13800000000", "campus": "Dongguan",
                   "reservation_date": day, "plate_no": "鲁G12345"}
    availability = request("availability", "GET", "/availability", params={"campus": "Dongguan", "reservation_date": day})
    setup = [request("configured", "PUT", "/campuses/Dongguan", quota),
             request("first", "POST", "/reservations", reservation)]
    if name == "two_reservations":
        return [*setup, request("second", "POST", "/reservations", {**reservation, "plate_no": "鲁G12345E"}),
                availability, request("third", "POST", "/reservations", {**reservation, "plate_no": "鲁G12346"})]
    return [*setup, request("paid", "POST", "/reservations/{first.body.reservation_id}/pay"),
            request("cancelled", "POST", "/reservations/{first.body.reservation_id}/cancel"), availability]


@contextmanager
def acceptance_workspace():
    folder = tempfile.TemporaryDirectory(prefix="harness-acceptance-")
    try:
        yield Path(folder.name) / "application"
    finally:
        for delay in (0.025, 0.1, 0.25, 0.5, None):
            try:
                folder.cleanup()
                break
            except PermissionError as error:
                if getattr(error, "winerror", None) != 32 or delay is None:
                    raise
                # A process handle can keep the directory open briefly after exit.
                sleep(delay)


def evaluate(task: Task, root: Path, runner: ValidationRunner) -> Acceptance:
    checks = RECORDS if task == "records" else VEHICLES
    report = Acceptance(expected=len(checks), exit_code=0)
    for name, test in checks.items():
        requests, verdict = test if task == "records" else (vehicle_requests(name), test)
        with acceptance_workspace() as workspace:
            _copy_application(root, workspace)
            rows, exit_code = observe(runner, workspace, requests, 35)
            if exit_code:
                report.exit_code = report.exit_code or exit_code
                report.failures.append({"check": name, "detail": f"Application observation failed (exit {exit_code})"})
                continue
            try:
                if errors := {key: row["error"] for key, row in rows.items() if "error" in row}:
                    raise ValueError(f"Missing HTTP responses: {errors}")
                verdict(rows, workspace)
            except (ValueError, OSError, KeyError, IndexError, TypeError, csv.Error) as error:
                report.failures.append({"check": name, "detail": str(error)[:500]})
            else:
                report.passed += 1
    return report
