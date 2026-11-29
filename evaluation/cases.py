"""Versioned benchmark contracts. Only specifications go to the generator."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Split = Literal["development", "holdout"]
Domain = Literal["records", "vehicles"]


@dataclass(frozen=True)
class Request:
    name: str
    method: str
    path: str
    body: dict | None = None
    params: dict | None = None
    process: int = 0


@dataclass(frozen=True)
class Check:
    observation: str
    field: str
    op: Literal["eq", "in", "contains", "length", "nonempty", "eq_ref"]
    expected: object


@dataclass(frozen=True)
class Case:
    id: str
    domain: Domain
    split: Split
    complexity: str
    requirement: str
    requests: tuple[Request, ...]
    checks: tuple[Check, ...]
    fault: str | None = None

    @property
    def cohort(self):
        return "controlled" if self.fault else "generation"

    def specification(self):
        base = (
            "Build a local persistent team record service. GET /health reports {'status':'ok'}. "
            "POST /records creates {id,title,description} (title required, description optional). "
            "GET /records lists records, DELETE /records/{id} deletes records with unknown IDs returning 404. "
            "An empty title returns 422. Store data in local CSV. "
            if self.domain == "records" else
            "Build a local vehicle reservation service. GET /health reports ok. GET /campuses lists campus "
            "configuration. PUT /campuses/{campus} sets weekday_quota, rest_day_quota, enabled and instruction. "
            "GET /availability takes campus and reservation_date (ISO date) and reports remaining. "
            "GET and POST /reservations list and create. Reservation input is "
            "{name,employee_id,mobile,campus,reservation_date,plate_no}. Creation returns success and reservation_id. "
            "POST /reservations/{id}/cancel and /pay cancel and pay. Business rejections return success=false. "
            "Support the Dongguan and Weifang campuses. "
        )
        return f"# Benchmark: {self.id}\n\n{base}\n\n## Release requirement\n{self.requirement}\n".encode()


def R(name, method, path, body=None, *, params=None, process=0):
    return Request(name, method, path, body, params, process)


def C(name, field, expected, op="eq"):
    return Check(name, field, op, expected)


def create(name, title, description=None):
    payload = {"title": title}
    if description is not None:
        payload["description"] = description
    return R(name, "POST", "/records", payload)


def get(name="listed", path="/records", **kw):
    return R(name, "GET", path, **kw)


def reserve(name, plate, *, campus="Dongguan", day=1):
    return R(name, "POST", "/reservations", {
        "name": "Benchmark Driver", "employee_id": "E0073", "mobile": "13800000000", "campus": campus,
        "reservation_date": {"$day_offset": day}, "plate_no": plate,
    })


def configure(name, *, campus="Dongguan", enabled=True, quota=2, instruction="East gate"):
    return R(name, "PUT", f"/campuses/{campus}", {
        "weekday_quota": quota, "rest_day_quota": quota, "enabled": enabled, "instruction": instruction,
    })


def availability(name, *, campus="Dongguan"):
    return get(name, "/availability", params={"campus": campus, "reservation_date": {"$day_offset": 1}})


_CREATE_DELETE = '/records/{created.body.id}'
_RESERVATION = '/reservations/{created.body.reservation_id}'

CASES = {
    case.id: case
    for case in (
        Case("records-create-read", "records", "development", "basic",
             "Create records without a description and round-trip the original title through the list.",
             (create("created", "Check invoices"), get()),
             (C("created", "status", [200, 201], "in"), C("created", "body.id", None, "nonempty"),
              C("created", "body.title", "Check invoices"), C("listed", "status", 200),
              C("listed", "body", {"$observation": "created.body"}, "contains"))),
        Case("records-delete-idempotency", "records", "development", "basic",
             "Delete a record, then distinguish a repeated delete from the original successful operation.",
             (create("created", "Retire this action item"), R("deleted", "DELETE", _CREATE_DELETE),
              R("repeated", "DELETE", _CREATE_DELETE), get()),
             (C("deleted", "status", [200, 204], "in"), C("repeated", "status", 404), C("listed", "body", []))),
        Case("records-schema-validation", "records", "development", "basic",
             "Reject a missing and an empty title, leaving the records list empty.",
             (R("missing", "POST", "/records", {"description": "not a title"}), create("empty", ""), get()),
             (C("missing", "status", 422), C("empty", "status", 422), C("listed", "body", []))),
        Case("records-unicode-multiline", "records", "holdout", "stateful",
             "Round-trip Unicode titles and comma, quote and newline characters in notes without corrupting storage.",
             (create("created", "复盘：東京 🚲", "第一行,\"引语\"\n第二行"), get()),
             (C("created", "body.title", "复盘：東京 🚲"), C("listed", "body.0.description", "第一行,\"引语\"\n第二行"))),
        Case("records-process-restart", "records", "development", "stateful",
             "Persist records across a restart of the application process.",
             (create("created", "Survive service restart"), get(process=1)),
             (C("created", "status", [200, 201], "in"),
              C("listed", "body", {"$observation": "created.body"}, "contains"))),
        Case("records-filtered-view", "records", "development", "extended",
             "Add case-insensitive substring filtering by title with GET /records?q=text. An unmatched query returns an empty list.",
             (create("created", "Release checklist"), create("ignore", "Run weekly backup"),
              get("matched", params={"q": "RELEASE"}), get("missing", params={"q": "No title contains this"})),
             (C("matched", "body", [{"$observation": "created.body"}]), C("missing", "body", []))),
        Case("records-update-in-place", "records", "holdout", "extended",
             "PUT /records/{id} updates a title and description in place. Preserve ID and return 404 when the ID does not exist.",
             (create("created", "Draft title"), R("updated", "PUT", _CREATE_DELETE, {"title": "Final title", "description": "final"}),
              R("unknown", "PUT", "/records/no-such-id", {"title": "unknown"}), get()),
             (C("updated", "status", 200), C("unknown", "status", 404),
              C("listed", "body.0.id", "created.body.id", "eq_ref"), C("listed", "body.0.title", "Final title"))),
        Case("records-unique-title", "records", "development", "extended",
             "Treat case and surrounding whitespace as insignificant for unique titles. Return 409 for duplicate creations.",
             (create("first", "Deploy"), create("duplicate", "  dEpLoY "), get()),
             (C("first", "status", [200, 201], "in"), C("duplicate", "status", 409), C("listed", "body", 1, "length"))),
        Case("vehicles-final-slot", "vehicles", "development", "stateful",
             "Set quota to one, reserve the remaining slot, then reject another driver.",
             (configure("configuration", quota=1), reserve("created", "鲁G12345"),
              reserve("blocked", "鲁G12346"), availability("remaining")),
             (C("configuration", "status", 200), C("created", "body.success", True),
              C("blocked", "body.success", False), C("remaining", "body.remaining", 0))),
        Case("vehicles-disabled-campus", "vehicles", "development", "basic",
             "A disabled campus has zero available slots and must reject all new reservations.",
             (configure("configuration", enabled=False), availability("remaining"), reserve("blocked", "鲁G12345")),
             (C("remaining", "body.remaining", 0), C("blocked", "body.success", False))),
        Case("vehicles-date-window", "vehicles", "holdout", "basic",
             "Allow reservations from today through seven days ahead, inclusive. Reject dates outside that window.",
             (configure("configuration"), reserve("past", "鲁G12345", day=-1),
              reserve("future", "鲁G12346", day=8), get("all", "/reservations"),
              reserve("today", "鲁G12345", day=0), reserve("last_day", "鲁G12346", day=7)),
             (C("configuration", "status", 200), C("past", "body.success", False),
              C("future", "body.success", False), C("all", "body", []),
              C("today", "body.success", True), C("last_day", "body.success", True))),
        Case("vehicles-duplicate-across-campus", "vehicles", "development", "stateful",
             "The same plate may only reserve one campus on the same date. Make the check independent of the current availability of the second campus.",
             (configure("first_campus"), configure("second_campus", campus="Weifang"),
              reserve("created", "鲁G12345"), availability("second_campus_capacity", campus="Weifang"),
              reserve("duplicate", "鲁G12345", campus="Weifang"),
              reserve("different_plate", "鲁G12346", campus="Weifang"),
              availability("remaining", campus="Weifang")),
             (C("first_campus", "status", 200), C("second_campus", "status", 200),
              C("created", "body.success", True), C("second_campus_capacity", "body.remaining", 2),
              C("duplicate", "body.success", False), C("different_plate", "body.success", True),
              C("remaining", "body.remaining", 1))),
        Case("vehicles-payment-idempotency", "vehicles", "development", "stateful",
             "Pay a reservation twice and expose the same nonempty payment ID both times.",
             (configure("configuration"), reserve("created", "鲁G12345"),
              R("payment", "POST", _RESERVATION + "/pay"), R("repeat", "POST", _RESERVATION + "/pay")),
             (C("payment", "body.success", True), C("payment", "body.payment_id", None, "nonempty"),
              C("repeat", "body.success", True), C("repeat", "body.payment_id", "payment.body.payment_id", "eq_ref"))),
        Case("vehicles-release-on-cancel", "vehicles", "holdout", "stateful",
             "Cancellation returns a slot to the campus and the slot can be assigned again.",
             (configure("configuration", quota=1), reserve("created", "鲁G12345"), availability("full"),
              R("cancelled", "POST", _RESERVATION + "/cancel"), availability("released"), reserve("reused", "鲁G12346")),
             (C("full", "body.remaining", 0), C("cancelled", "body.success", True),
              C("released", "body.remaining", 1), C("reused", "body.success", True))),
        Case("vehicles-instruction-persistence", "vehicles", "development", "stateful",
             "Persist a change to the gate instruction across a service process restart.",
             (configure("configuration", quota=3, instruction="East gate after 18:00"),
              get("fresh", "/availability", params={"campus": "Dongguan", "reservation_date": {"$day_offset": 1}}, process=1)),
             (C("configuration", "status", 200), C("fresh", "body.instruction", "East gate after 18:00"),
              C("fresh", "body.remaining", 3))),
        Case("vehicles-unknown-campus", "vehicles", "development", "basic",
             "An unknown campus must return 404 for both availability and configuration operations.",
             (get("query", "/availability", params={"campus": "Atlantis", "reservation_date": {"$day_offset": 1}}),
              R("configuration", "PUT", "/campuses/Atlantis", {
                  "weekday_quota": 1, "rest_day_quota": 1, "enabled": True, "instruction": "none"})),
             (C("query", "status", 404), C("configuration", "status", 404))),
        Case("repair-blank-title-order", "records", "development", "basic",
             "Restore required nonempty titles. Validate the input before persisting any record.",
             (create("invalid", ""), get()), (C("invalid", "status", 422), C("listed", "body", [])), "blank-title"),
        Case("repair-cross-file-integrity", "records", "development", "cross-file",
             "Ensure neither the HTTP API nor the storage service modifies the submitted title.",
             (create("created", "case Sensitive"), get()),
             (C("created", "body.title", "case Sensitive"), C("listed", "body.0.title", "case Sensitive")), "cross-file"),
        Case("repair-read-failure", "records", "development", "tool-recovery",
             "Deleting an unknown record ID must return HTTP 404.",
             (R("missing", "DELETE", "/records/record-f032d"), get()),
             (C("missing", "status", 404), C("listed", "body", [])), "read-failure"),
        Case("repair-versioned-requirement", "records", "holdout", "requirement-change",
             "Issue r1 preserved all title whitespace. Release r2 supersedes r1 and trims surrounding spaces "
             "before returning and storing titles. Preserve internal spacing and letter case.",
             (create("created", "  Case  Log  "), get()),
             (C("created", "body.title", "Case  Log"), C("listed", "body.0.title", "Case  Log")), "trim"),
    )
}
