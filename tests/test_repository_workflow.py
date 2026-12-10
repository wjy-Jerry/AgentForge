import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.adapters.llm import LLMError
from harness.repository_patch import ChangeSet, amend, git_patch, workspace_version
from harness.repository_profiles import Profile, RepositoryRunRequest
from harness.repository_sandbox import RepositoryTestResult
from harness.repository_workflow import RepositoryPlan, run_repository
from harness.retrievalforge_client import RetrievalForgeBinding


def git(root, *args):
    return subprocess.check_output(["git", "-c", "core.longpaths=true", "-C", str(root), *args],
                                   stderr=subprocess.PIPE, text=True).strip()


@pytest.fixture
def target(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    git(source, "init", "-q")
    (source / "pkg").mkdir()
    (source / "pkg" / "helpers.py").write_bytes(b"def value():\n    return 1\n")
    (source / "pkg" / "api.py").write_bytes(b"from .helpers import value\n\ndef total():\n    return value()\n")
    (source / "test_public.py").write_bytes(b"def test_original():\n    assert True\n")
    git(source, "add", ".")
    git(source, "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", "fixture")
    hidden = tmp_path / "private.py"
    hidden.write_text("INDEPENDENT_SENTINEL", encoding="utf-8")
    profile = Profile(source=source, hidden=hidden, commit=git(source, "rev-parse", "HEAD"),
                      issue="Make total return 4 using two cross-file changes.", write_roots=("pkg",))
    return source, profile


class ScriptedModel:
    def __init__(self):
        self.plans = 0
        self.feedback = []

    def generate_json(self, **kwargs):
        raw = kwargs["user"]
        assert "INDEPENDENT_SENTINEL" not in raw
        context = json.loads(raw)
        if kwargs["schema"] is RepositoryPlan:
            self.plans += 1
            self.feedback.append(context.get("prior_attempts"))
            return {"acceptance": ["total returns 4"],
                    "reads": [{"name": "read", "argument": "pkg/helpers.py"}],
                    "steps": [
                        {"id": "helper", "goal": "Change helper", "after": [], "paths": ["pkg/helpers.py"]},
                        {"id": "api", "goal": "Compose API", "after": ["helper"], "paths": ["pkg/api.py"]},
                    ]}
        assert kwargs["schema"] is ChangeSet
        if context["step"]["id"] == "helper":
            path, old, new = "pkg/helpers.py", "return 1", "return 3" if self.plans == 1 else "return 2"
            if self.plans > 1 and "return 3" in json.dumps(context.get("path_0")):
                old = "return 3"
        else:
            path, old, new = "pkg/api.py", "return value()", "return 2 * value()"
            if self.plans > 1 and new in json.dumps(context.get("path_0")):
                old, new = new, "return value() * 2"
        return {"workspace_version": context["workspace_version"],
                "edits": [{"operation": "replace", "path": path, "old": old, "new": new}]}


class ScriptedTests:
    def __init__(self, collection_error=False):
        self.collection_error = collection_error

    def probe(self):
        return "scripted-backend"

    def test(self, candidate, *, selector, hidden, timeout):
        assert timeout > 0
        helper = (candidate / "pkg/helpers.py").read_text()
        api = (candidate / "pkg/api.py").read_text()
        success = "return 2" in helper and "* 2" in api
        if hidden:
            return RepositoryTestResult(0 if success else 1, {
                "tests": 1, "failures": int(not success), "errors": 0, "skipped": 0,
            })
        failures = ("public::known_existing",)
        if "return 3" in helper:
            if self.collection_error:
                return RepositoryTestResult(2, {"tests": 1, "failures": 0, "errors": 1, "skipped": 0},
                                            ("public::collection",), "ImportError: example diagnostic")
            failures += ("public::new_regression",)
        return RepositoryTestResult(1, {"tests": 2, "failures": len(failures), "errors": 0, "skipped": 0},
                                    failures)


def test_cross_file_repair_preserves_existing_failure_and_approval(target, tmp_path):
    source, profile = target
    request = RepositoryRunRequest(task="two-file", engine="parallel")
    events = []
    model = ScriptedModel()
    folder = tmp_path / "run"
    emit = lambda kind, event: events.append((kind, event))
    paused = run_repository(request, profile, folder, emit, model=model, backend=ScriptedTests())
    assert paused["waiting_approval"] and paused["repairs"] == 1
    assert paused["verification"]["preexisting_failures"] == ["public::known_existing"]
    assert paused["verification"]["new_failures"] == []
    assert "new_regression" in json.dumps(model.feedback[1])
    assert not (folder / "change.patch").exists()
    assert any(data["parallel"] for kind, data in events if kind == "repository_review")
    accepted = run_repository(request, profile, folder, emit, approval=True)
    assert accepted["completed"] and accepted["artifact"] == "change.patch"
    patch = folder / accepted["artifact"]
    git(source, "apply", "--check", str(patch))
    assert "a/pkg/api.py" in patch.read_text() and "a/pkg/helpers.py" in patch.read_text()
    assert git(source, "status", "--porcelain") == ""


def test_repository_schedulers_produce_same_repair_and_approval(target, tmp_path):
    _, profile = target
    request = RepositoryRunRequest(task='scheduler-ab', engine='parallel')
    outcomes = []
    for scheduler in ('langgraph', 'native'):
        selected = profile.model_copy(update={'workflow_backend': scheduler})
        events = []

        def emit(kind, data):
            events.append((kind, data))

        folder = tmp_path / scheduler
        paused = run_repository(request, selected, folder, emit, model=ScriptedModel(), backend=ScriptedTests())
        assert paused['waiting_approval'] and not (folder / 'change.patch').exists()
        result = run_repository(request, selected, folder, emit, approval=True)
        assert result['completed']
        assert ('workflow_backend', {'backend': scheduler}) in events
        outcomes.append((result['repairs'], result['verification'], (folder / 'change.patch').read_bytes(),
                         [kind for kind, _ in events if kind != 'workflow_backend']))
    assert outcomes[0] == outcomes[1]


def test_repair_admission_keeps_hard_limits_and_reports_conservative_stop(target, tmp_path, record_property):
    _, profile = target
    profile = profile.model_copy(update={'workflow_backend': 'native', 'wall_time_seconds': 22})
    request = RepositoryRunRequest(task='repair-admission', engine='adaptive')
    arms = {}
    for name, changes in [('repair-off', {'repair_limit': 0}), ('fixed', {}),
                          ('budgeted', {'repair_admission': 'budgeted'}),
                          ('balanced-context', {'context_allocation': 'balanced'})]:
        model, events = ScriptedModel(), []
        selected = profile.model_copy(update=changes)
        result = run_repository(request, selected, tmp_path / name, lambda kind, data: events.append((kind, data)),
                                model=model, backend=ScriptedTests())
        arms[name] = {'accepted': bool(result.get('waiting_approval')), 'reason': result.get('reason'),
                      'plans': model.plans, 'repairs': result['repairs'],
                      'estimated_context_units': sum(data['estimated_tokens'] for kind, data in events
                                                     if kind == 'context_packed'),
                      'provider_requests': 0}
    record_property('repair_admission_arms', json.dumps(arms))
    assert arms['fixed']['accepted'] and arms['balanced-context']['accepted'], arms
    assert not arms['repair-off']['accepted']
    assert arms['budgeted']['reason'] == 'insufficient_repair_budget'
    assert arms['budgeted']['plans'] < arms['fixed']['plans']


def test_bound_search_observation_is_refreshed_when_a_previous_step_edits_the_file(target, tmp_path, monkeypatch):
    _, profile = target
    binding = RetrievalForgeBinding(base_url='http://127.0.0.1:8080', snapshot='a' * 64, repository='fixture')
    gathered, events = [], []

    class SearchFixture:
        def __init__(self, binding):
            pass

        def search(self, repo, query, limit, *, remaining):
            return [repo.read('pkg/helpers.py')]

        def close(self):
            pass

    class Observer(ScriptedModel):
        def generate_json(self, **kwargs):
            context = json.loads(kwargs['user'])
            result = super().generate_json(**kwargs)
            if kwargs['schema'] is RepositoryPlan:
                result['reads'] = [{'name': 'search', 'argument': 'value'}]
            else:
                gathered.append((context['step']['id'], context.get('tool_0', [])))
            return result

    monkeypatch.setattr('harness.repository_workflow.BoundRetrievalClient', SearchFixture)
    selected = profile.model_copy(update={'workflow_backend': 'native', 'retrievalforge': binding,
                                          'context_mode': 'legacy'})
    request = RepositoryRunRequest(task='candidate-observation', engine='parallel')
    result = run_repository(request, selected, tmp_path / 'candidate-run', lambda kind, data: events.append((kind, data)),
                            model=Observer(), backend=ScriptedTests())
    assert result['waiting_approval']
    assert gathered[0][0] == 'helper' and gathered[0][1][0]['path'] == 'pkg/helpers.py'
    assert gathered[1][0] == 'api' and all(row['path'] != 'pkg/helpers.py' for row in gathered[1][1])
    assert any(kind == 'external_retrieval' and data.get('reason') == 'candidate_overlay' for kind, data in events)


def test_auto_failure_escalation_and_rejection(target, tmp_path):
    _, profile = target
    request = RepositoryRunRequest(task="simple", issue="Make total return 4.", require_approval=True)
    folder = tmp_path / "run"

    class AlternateModel(ScriptedModel):
        def generate_json(self, **kwargs):
            data = super().generate_json(**kwargs)
            if self.plans > 1 and kwargs["schema"] is ChangeSet and data["edits"][0]["path"] == "pkg/api.py":
                data["edits"][0]["new"] = "return value() * 2"
            return data

    paused = run_repository(request, profile, folder, lambda *_: None, model=AlternateModel(), backend=ScriptedTests())
    assert paused["waiting_approval"]
    assert [item["strategy"] for item in paused["routes"]] == ["hardening", "adaptive"]
    assert paused["routes"][1]["reason"] == "test_regression"
    denied = run_repository(request, profile, folder, lambda *_: None, approval=False)
    assert denied["reason"] == "approval_rejected" and not (folder / "change.patch").exists()


def test_collection_regression_is_repairable_with_public_diagnostics(target, tmp_path):
    _, profile = target
    model = ScriptedModel()
    run = run_repository(RepositoryRunRequest(task="collection", engine="adaptive"), profile, tmp_path / "run",
                         lambda *_: None, model=model, backend=ScriptedTests(collection_error=True))
    assert run["waiting_approval"] and run["repairs"] == 1
    assert "candidate_collection_regression" in json.dumps(model.feedback[1])
    assert "ImportError: example diagnostic" in json.dumps(model.feedback[1])


@pytest.mark.parametrize("frame,reason", [
    ("/tmp/repository/pkg/helpers.py", "candidate_internal_regression"),
    ("/usr/local/lib/pytest/runner.py", "verification_infrastructure"),
])
def test_internal_error_requires_a_changed_source_frame(target, tmp_path, frame, reason):
    _, profile = target
    model = ScriptedModel()

    class InternalErrorTests(ScriptedTests):
        def test(self, candidate, *, selector, hidden, timeout):
            if not hidden and "return 3" in (candidate / "pkg/helpers.py").read_text():
                return RepositoryTestResult(
                    3, {"tests": 1, "failures": 0, "errors": 1, "skipped": 0},
                    ("pytest::internal",), f'INTERNALERROR> File "{frame}", line 2, in value',
                )
            return super().test(candidate, selector=selector, hidden=hidden, timeout=timeout)

    events = []
    result = run_repository(RepositoryRunRequest(task="internal-error", engine="adaptive"), profile, tmp_path / "run",
                            lambda kind, data: events.append((kind, data)), model=model,
                            backend=InternalErrorTests())
    if reason == "candidate_internal_regression":
        assert result["waiting_approval"] and result["repairs"] == 1
        assert reason in json.dumps(model.feedback[1])
    else:
        assert result["reason"] == reason and model.plans == 1
    assert not (tmp_path / "run" / "change.patch").exists()


def test_out_of_plan_edits_are_rejected_before_atomic_same_step_retry(target, tmp_path):
    _, profile = target
    events = []

    class OvereagerModel(ScriptedModel):
        def generate_json(self, **kwargs):
            data = super().generate_json(**kwargs)
            if kwargs["schema"] is ChangeSet:
                context = json.loads(kwargs["user"])
                edit = data["edits"][0]
                if edit["path"] == "pkg/helpers.py" and not context.get("previous_edit_rejection"):
                    data["edits"].append({"operation": "replace", "path": "pkg/api.py",
                                          "old": "return value()", "new": "return -100"})
                elif edit["path"] == "pkg/helpers.py":
                    assert context["previous_edit_rejection"]["rejected_paths"] == ["pkg/api.py"]
                    edit["new"] = "return 2"
                else:
                    assert not context.get("previous_edit_rejection")
                    edit["new"] = "return value() * 2"
            return data

    run = run_repository(RepositoryRunRequest(task="scope", engine="parallel"), profile, tmp_path / "run",
                         lambda kind, row: events.append((kind, row)), model=OvereagerModel(), backend=ScriptedTests())
    assert run["waiting_approval"] and run["repairs"] == 0
    assert len([row for kind, row in events if kind == "repository_change"]) == 2
    assert "return -100" not in (tmp_path / "run/draft.patch").read_text()


@pytest.mark.parametrize("failure", ["missing_anchor", "invalid_python"])
def test_exact_anchor_retry_preserves_prior_step_and_never_replans(target, tmp_path, failure):
    _, profile = target
    events = []

    class FailedAnchor(ScriptedModel):
        def generate_json(self, **kwargs):
            data = super().generate_json(**kwargs)
            if kwargs["schema"] is ChangeSet:
                context = json.loads(kwargs["user"])
                edit = data["edits"][0]
                if edit["path"] == "pkg/helpers.py":
                    edit["new"] = "return 2"
                elif not context.get("previous_edit_rejection"):
                    if failure == "missing_anchor":
                        edit["old"] = "return missing_anchor"
                    else:
                        edit["new"] = "return ("
                else:
                    receipt = context["previous_edit_rejection"]
                    assert receipt["reason"] == failure and receipt["path"] == "pkg/api.py"
                    assert "return value()" in context["path_0"]["text"]
                    if failure == "invalid_python":
                        assert receipt["proposed_line"] == 4
                    edit["new"] = "return value() * 2"
            return data

    model = FailedAnchor()
    run = run_repository(RepositoryRunRequest(task="anchor", engine="adaptive"),
                         profile.model_copy(update={"repair_edit_in_place": True, "repair_limit": 1}),
                         tmp_path / "run", lambda kind, row: events.append((kind, row)),
                         model=model, backend=ScriptedTests())
    assert model.plans == 1 and run["repairs"] == 1 and run["waiting_approval"]
    assert [row["step"] for kind, row in events if kind == "repository_change"] == ["helper", "api"]
    assert len([row for kind, row in events if kind == "repository_candidate"]) == 1


def test_plan_repair_receives_a_bounded_scope_diagnostic(target, tmp_path):
    source, profile = target
    events = []

    class ScopeModel(ScriptedModel):
        def generate_json(self, **kwargs):
            context = json.loads(kwargs["user"])
            data = super().generate_json(**kwargs)
            if kwargs["schema"] is RepositoryPlan:
                assert "under write_roots" in kwargs["system"]
                if self.plans == 1:
                    data["steps"][0]["paths"] = ["test_public.py"]
                else:
                    assert context["previous_constraint_rejection"] == {
                        "reason": "protected_path", "step": "helper", "path": "test_public.py",
                    }
            elif data["edits"][0]["path"] == "pkg/api.py":
                data["edits"][0]["new"] = "return value() * 2"
            return data

    model = ScopeModel()
    result = run_repository(RepositoryRunRequest(task="scope-replan", engine="adaptive"), profile, tmp_path / "run",
                            lambda kind, row: events.append((kind, row)), model=model, backend=ScriptedTests())
    assert model.plans == 2 and result["repairs"] == 1 and result["waiting_approval"]
    assert not (tmp_path / "run/change.patch").exists()
    assert git(source, "status", "--porcelain") == ""


@pytest.mark.parametrize("repair_limit", [0, 1])
def test_patch_failure_is_atomic_and_reuses_existing_repair_limit(target, tmp_path, repair_limit):
    _, profile = target
    events = []

    class RejectedBatchModel(ScriptedModel):
        def generate_json(self, **kwargs):
            context = json.loads(kwargs["user"])
            data = super().generate_json(**kwargs)
            if kwargs["schema"] is RepositoryPlan and self.plans == 2:
                assert context["previous_constraint_rejection"] == {
                    "reason": "delete_contract_rejected", "step": "helper", "path": "pkg/helpers.py",
                }
            if kwargs["schema"] is ChangeSet and context["step"]["id"] == "helper":
                assert "return 1" in context["path_0"]["text"]
                if self.plans == 1:
                    data["edits"].append({"operation": "delete", "path": "pkg/helpers.py", "old": "", "new": ""})
            elif kwargs["schema"] is ChangeSet:
                data["edits"][0]["new"] = "return value() * 2"
            return data

    model = RejectedBatchModel()
    profile = profile.model_copy(update={"repair_limit": repair_limit})
    folder = tmp_path / "run"
    result = run_repository(RepositoryRunRequest(task="batch-replan", engine="adaptive"), profile, folder,
                            lambda kind, row: events.append((kind, row)), model=model, backend=ScriptedTests())
    rejection = next(row for kind, row in events
                     if kind == "repository_tool_finished" and row.get("patch_reason") == "delete_contract_rejected")
    assert rejection["path"] == "pkg/helpers.py"
    assert model.plans == 1 + repair_limit and result["repairs"] == repair_limit
    if repair_limit:
        assert result["waiting_approval"] and not (folder / "change.patch").exists()
        assert len([row for kind, row in events if kind == "repository_change"]) == 2
    else:
        assert result["reason"] == "patch_ValueError" and not (folder / "draft.patch").exists()
        assert not any(kind == "repository_change" for kind, _ in events)


@pytest.mark.parametrize("allowance", [0, 12])
def test_pinned_context_exhaustion_stops_before_model_dispatch(target, tmp_path, allowance):
    _, profile = target
    events = []

    class NoDispatch:
        ledger = SimpleNamespace(global_budget=SimpleNamespace(input_encoder=lambda text: len(text.encode())), calls=[])

        def user_content_allowance(self, system, schema, metadata):
            assert schema is RepositoryPlan
            return allowance

        def generate_json(self, **kwargs):
            pytest.fail("Tight context must stop before dispatch")

    result = run_repository(RepositoryRunRequest(task="tight-context", engine="adaptive"), profile,
                            tmp_path / "run", lambda kind, row: events.append((kind, row)),
                            model=NoDispatch(), backend=ScriptedTests())
    assert result["reason"] == "context_budget" and result["repairs"] == 0
    assert ("repository_context_denied", {"stage": "repository_plan", "limit": allowance}) in events


@pytest.mark.parametrize(("candidate_limit", "request_limit"), [(1, 8), (2, 8), (2, 5)],
                         ids=["single-moderate", "alternate-moderate", "alternate-tight"])
def test_alternate_candidate_starts_from_the_pinned_baseline(target, tmp_path, candidate_limit, request_limit):
    source, profile = target
    events = []

    class AlternateModel(ScriptedModel):
        ledger = SimpleNamespace(calls=[])

        def generate_json(self, **kwargs):
            if len(self.ledger.calls) >= request_limit:
                raise LLMError("Scripted request budget exhausted.")
            self.ledger.calls.append({"input_tokens": 80, "output_tokens": 10})
            context = json.loads(kwargs["user"])
            if kwargs["schema"] is RepositoryPlan and self.plans == 1:
                if candidate_limit == 2 and request_limit == 8:
                    assert context["alternate_attempt"]["previous_branch"] == 1
                    assert context["alternate_attempt"]["failure"] == "test_regression"
                    assert "candidate_changes" not in context
                else:
                    assert "alternate_attempt" not in context and "candidate_changes" in context
            data = super().generate_json(**kwargs)
            if kwargs["schema"] is ChangeSet and self.plans == 2:
                edit = data["edits"][0]
                if edit["path"] == "pkg/helpers.py" and candidate_limit == 2 and request_limit == 8:
                    assert edit["old"] == "return 1"
                if edit["path"] == "pkg/api.py":
                    edit["new"] = "return value() * 2"
            return data

    folder = tmp_path / "run"
    model = AlternateModel()
    run = run_repository(RepositoryRunRequest(task="alternate", engine="adaptive"),
                         profile.model_copy(update={"candidate_limit": candidate_limit, "repair_limit": 1,
                                                    "model_call_limit": request_limit}), folder,
                         lambda kind, row: events.append((kind, row)), model=model, backend=ScriptedTests())
    candidates = [row for kind, row in events if kind == "repository_candidate"]
    assert "return 1" in (source / "pkg" / "helpers.py").read_text()
    if request_limit == 5:
        assert len(model.ledger.calls) == 5 and run["reason"] == "model_failure"
        assert run["candidate_branches"] == 1 and len(candidates) == 1
        return
    assert run["waiting_approval"] and len(model.ledger.calls) == 6
    if candidate_limit == 2:
        assert run["candidate_branches"] == 2 and [row["branch"] for row in candidates] == [1, 2]
    assert [row["verification"]["acceptance"]["passed"] for row in candidates] == [False, True]
    assert "return 3" in (folder / candidates[0]["directory"] / "pkg" / "helpers.py").read_text()
    assert "return 2" in (folder / candidates[1]["directory"] / "pkg" / "helpers.py").read_text()


def test_generated_reproduction_must_change_from_mismatch_to_match(target, tmp_path):
    _, profile = target
    events = []

    class ReproducingModel(ScriptedModel):
        def generate_json(self, **kwargs):
            if kwargs["metadata"]["purpose"] == "repository_reproduction":
                return {"reproduction": {"path": "pkg/helpers.py", "function": "value", "expected": {
                    "kind": "return", "value": 2}}}
            assert json.loads(kwargs["user"])["baseline_reproduction"]["expected"]["value"] == 2
            return super().generate_json(**kwargs)

    class ReproductionBackend(ScriptedTests):
        def test(self, candidate, *, timeout, selector=None, hidden=None, reproduction=None):
            if reproduction is not None:
                assert selector is None and hidden is None and not reproduction.is_relative_to(candidate)
                source = (candidate / "pkg" / "helpers.py").read_text()
                return RepositoryTestResult(0, {}, reproduction_outcome="matched" if "return 2" in source
                                            else "mismatch")
            return super().test(candidate, selector=selector, hidden=hidden, timeout=timeout)

    result = run_repository(RepositoryRunRequest(task="repro", engine="adaptive"),
                            profile.model_copy(update={"reproduce_bug": True}), tmp_path / "run",
                            lambda kind, row: events.append((kind, row)), model=ReproducingModel(),
                            backend=ReproductionBackend())
    assert result["waiting_approval"] and result["reproduction"]["baseline"] == "mismatch"
    assert result["verification"]["reproduction"] == "matched"
    assert result["verification"]["acceptance"]["passed"]
    assert [row["outcome"] for kind, row in events if kind == "repository_reproduction"] == [
        "mismatch", "mismatch", "matched",
    ]


@pytest.mark.parametrize("policy", ["on", "auto"])
def test_repository_agent_consumes_same_commit_experience(target, tmp_path, policy):
    from harness.experience import ExperienceStore, MemoryDraft, memory_namespace
    from harness.experience_policy import CROSS_FILE, ExperienceSession

    _, profile = target
    namespace = memory_namespace("operator", "sample")
    memory = ExperienceStore(tmp_path / "experience.sqlite")
    memory.put(MemoryDraft(namespace=namespace, commit=profile.commit, source_run="prior-run",
                           source_task="prior-task", kind="procedural", topic=CROSS_FILE,
                           content="Previously accepted API work.", terms=("api", "cross-file"),
                           evidence=("independent-acceptance",), applicability="Related API task",
                           verification="verified", outcome="success"))
    profile = profile.model_copy(update={"memory_namespace": namespace, "issue": "Cross-file public API change."})
    session = ExperienceSession(memory, namespace, profile.commit, "target", "model-run")
    records = []

    class ObservingModel(ScriptedModel):
        def generate_json(self, **kwargs):
            if kwargs["schema"] is RepositoryPlan:
                records.append(json.loads(kwargs["user"]))
            return super().generate_json(**kwargs)

    events = []
    request = RepositoryRunRequest(task="target", engine="adaptive", memory_policy=policy)
    result = run_repository(request, profile, tmp_path / "run", lambda kind, row: events.append((kind, row)),
                            backend=ScriptedTests(), model=ObservingModel(), memory=session)
    assert result["waiting_approval"]
    assert any(key.startswith("memory_") for key in records[0])
    assert any(item["source_run"] == "prior-run"
               for kind, row in events if kind == "memory_retrieval" for item in row["candidates"])
    uses = memory.usage(namespace)
    assert uses
    if policy == "auto":
        assert not any(key.startswith("memory_") for key in records[1])
        assert [row["reason"] for kind, row in events if kind == "memory_auto_gate"] == [
            "budget_available", "repair_evidence_preferred",
        ]


def test_focused_workflow_records_duplicate_read_and_stops_no_progress(target, tmp_path):
    _, profile = target
    events = []

    class RepeatingModel:
        def generate_json(self, **kwargs):
            if kwargs["schema"] is RepositoryPlan:
                read = {"name": "read", "argument": "pkg/helpers.py"}
                return {"acceptance": ["Fix total"], "reads": [read, read],
                        "steps": [{"id": "helper", "goal": "Update helper", "after": [],
                                   "paths": ["pkg/helpers.py"]}]}
            context = json.loads(kwargs["user"])
            return {"workspace_version": context["workspace_version"], "edits": [
                {"path": "pkg/helpers.py", "operation": "replace", "old": "return 1", "new": "return 2"},
                {"path": "pkg/helpers.py", "operation": "replace", "old": "return 2", "new": "return 1"},
            ]}

    run = run_repository(RepositoryRunRequest(task="repeat"), profile, tmp_path / "repeat",
                         lambda kind, row: events.append((kind, row)), backend=ScriptedTests(),
                         model=RepeatingModel())
    assert run["reason"] == "patch_no_progress" and not run["completed"]
    assert sum(kind == "repository_tool_cache_hit" for kind, _ in events) == 1
    assert not any(kind == "repository_candidate" for kind, _ in events)


def test_exact_patches_are_atomic_and_frozen_tests_are_uneditable(target):
    root, profile = target
    changes = {}
    version = workspace_version(profile.commit, changes)
    Patch = lambda *edits: ChangeSet(workspace_version=version, edits=list(edits))
    first = {"path": "pkg/helpers.py", "operation": "replace", "old": "return 1", "new": "return 2"}
    with pytest.raises(ValueError):
        amend(root, profile.commit, changes, Patch(first, {**first, "path": "pkg/test_x.py"}), profile)
    assert changes == {} and not git_patch(root, changes)
    create = {"path": "pkg/new.py", "operation": "create", "old": "", "new": "answer = 2"}
    with pytest.raises(ValueError):
        amend(root, profile.commit, changes, Patch(create), profile)
    enabled = profile.model_copy(update={"allow_create": True, "allow_delete": True})
    delete = {"path": "pkg/helpers.py", "operation": "delete", "old": "def value():\n    return 1\n", "new": ""}
    changes = amend(root, profile.commit, changes, Patch(create, delete), enabled)
    assert git_patch(root, changes).count("No newline at end of file") == 1
    with pytest.raises(ValueError, match="stale"):
        amend(root, profile.commit, changes, Patch(first), enabled)
