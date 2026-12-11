import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from evaluation.effectiveness_runner import analyze, execute, live_generator, main, wave
from evaluation.phase6_store import ExperimentStore
from evaluation.swe_lite_manifest import REPOSITORIES


def scenario():
    tasks = [{'instance_id': f'{repo.replace("/", "__")}-{i}', 'repo': repo, 'base_commit': 'a'*40,
              'version': 'fixture', 'problem_statement': 'Repair a public data formatting bug',
              'split': 'development' if i < 2 else 'holdout'} for repo in REPOSITORIES for i in range(6)]
    return json.dumps({'tasks': tasks, 'revision': 'fixture'}).encode(), tasks[0]['instance_id']


def test_blinded_wave_cache_and_official_paired_denominator(tmp_path):
    data, task = scenario()
    study, tasks = wave(data, 'development', ['A', 'D'], [task], 'tight')
    assert study['budget'] == {'calls': 10, 'tokens': 36000}
    called = []

    def generate(cell, _, run_id, store):
        called.append(cell['arm'])
        if cell['arm'] == 'A':
            return {'completed': False, 'reason': 'fixture_failed'}
        patch = b'diff --git a/example.py b/example.py\n'
        folder = store.output / 'work' / run_id
        folder.mkdir(parents=True)
        (folder / 'change.patch').write_bytes(patch)
        return {'completed': True, 'patch_sha256': hashlib.sha256(patch).hexdigest(),
                'tool_calls': 2, 'model_usage': {'input_tokens': 3, 'output_tokens': 2}}

    execute(study, tasks, tmp_path, generate)
    execute(study, tasks, tmp_path, generate)
    assert called == ['A', 'D']
    assert not (tmp_path / 'A.predictions.jsonl').read_text()
    assert json.loads((tmp_path / 'D.predictions.jsonl').read_text())['instance_id'] == task
    result = analyze(study, ExperimentStore(tmp_path, study).rows(),
                     {'A': {'resolved_ids': []}, 'D': {'resolved_ids': [task]}})
    assert result['A']['denominator'] == 1 and result['A']['paired_delta'] == -1
    assert result['D']['cost_per_resolved_usd'] is None
    assert result['A']['outcomes']['no_prediction'] == 1
    assert result['D']['outcomes']['resolved'] == 1
    attempts = ExperimentStore(tmp_path, study).rows()
    reports = {'A': {'resolved_ids': []},
               'D': {'resolved_ids': [], 'completed_ids': [task], 'task_ids': [task]}}
    assert analyze(study, attempts, reports)['D']['outcomes']['graded_unresolved'] == 1
    reports['D']['completed_ids'] = []
    assert analyze(study, attempts, reports)['D']['outcomes']['grader_incomplete'] == 1
    reports['D']['dataset_revision'] = 'incorrect-revision'
    with pytest.raises(ValueError, match='frozen paired wave'):
        analyze(study, attempts, reports)


def test_interruption_recovery_requires_explicit_retry(tmp_path):
    data, task = scenario()
    study, tasks = wave(data, 'development', ['A'], [task], 'tight')
    store = ExperimentStore(tmp_path, study)
    with store:
        store.begin(study['cells'][0])
    execute(study, tasks, tmp_path, lambda *_: pytest.fail('implicit resend'))
    assert store.rows()[0]['status'] == 'interrupted'
    execute(study, tasks, tmp_path, lambda *_: {'completed': False}, retry=True)
    assert len(store.rows()) == 2
    wrong = json.loads(data)
    wrong['tasks'][0]['test_patch'] = 'private fixture'
    with pytest.raises(ValueError, match='unblinded'):
        wave(json.dumps(wrong).encode(), 'development', ['A'], [task], 'tight')


def test_authorized_cli_enforces_provider_gate_without_dispatch(tmp_path, monkeypatch):
    from app.config import Settings
    import app.config

    data, task = scenario()
    manifest = tmp_path / 'blinded.json'
    manifest.write_bytes(data)
    profiles = tmp_path / 'profiles.json'
    profiles.write_text('{}', encoding='utf8')
    monkeypatch.setattr(app.config, 'get_settings', Settings)
    monkeypatch.setattr(sys, 'argv', ['runner', str(manifest), str(tmp_path / 'run'), '--arm', 'D',
                                    '--ids', task, '--execute-authorized', '--profiles', str(profiles)])
    with pytest.raises(ValueError, match='one configured model'):
        main()


def test_evaluation_keeps_structured_rejection_without_model_text(tmp_path, monkeypatch):
    from app.config import Settings

    data, task = scenario()
    study, tasks = wave(data, "development", ["A"], [task], "tight")
    settings = Settings(openai_api_key="offline-placeholder", design_model="fixture",
                        code_model="fixture", test_model="fixture")
    monkeypatch.setattr("app.config.get_settings", lambda: settings)
    monkeypatch.setattr("harness.repository_sandbox.RepositoryDocker.probe", lambda _: "fixture-image")
    monkeypatch.setattr("harness.repository_workflow.model_for",
                        lambda *_: SimpleNamespace(ledger=SimpleNamespace(), usage=lambda: None))

    def run_fixture(request, profile, workspace, emit, **kwargs):
        assert profile.require_baseline_rejection
        assert profile.hidden.read_text(encoding="utf-8") == check
        emit("repository_tool_finished", {
            "tool": "apply_patch", "error": "ValueError", "patch_reason": "missing_anchor",
            "path": "pkg/module.py", "old": "raw rejected model text",
        })
        emit("repository_diagnostic", {"kind": "plan_scope_rejected", "reason": "protected_path", "step": "one"})
        emit("repository_context_denied", {"stage": "repository_plan", "limit": 0})
        return {"completed": False, "reason": "context_budget"}

    monkeypatch.setattr("harness.repository_workflow.run_repository", run_fixture)
    output = tmp_path / "runs"
    check = "def test_reported_behavior():\n    assert False\n"
    repro = tmp_path / "public.py"
    repro.write_text(check, encoding="utf-8")
    profile = {"source": str(tmp_path / "source"), "write_roots": ["pkg"],
               "public_acceptance": {"path": str(repro), "sha256": hashlib.sha256(check.encode()).hexdigest()}}
    generator = live_generator(study, {task: profile}, output, "fixture-image")
    repro.write_text("changed after loading", encoding="utf-8")
    with pytest.raises(ValueError, match="SHA-256"):
        live_generator(study, {task: profile}, output, "fixture-image")
    execute(study, tasks, output, generator)
    events_path, = (output / "events").glob("*.jsonl")
    raw = events_path.read_text(encoding="utf8")
    by_kind = {row["kind"]: row["data"] for row in map(json.loads, raw.splitlines())}
    assert by_kind["repository_tool_finished"] == {
        "tool": "apply_patch", "error": "ValueError", "patch_reason": "missing_anchor", "path": "pkg/module.py",
    }
    assert by_kind["repository_diagnostic"]["reason"] == "protected_path"
    assert by_kind["repository_context_denied"] == {"stage": "repository_plan", "limit": 0}
    assert "raw rejected model text" not in raw


def test_long_issue_is_preserved_and_provider_caps_still_apply(tmp_path):
    from evaluation.phase6_budget import ExperimentBudgetExceeded, ProviderBudget
    from harness.context_budget import ContextItem, pack_context
    from harness.repository_profiles import Profile

    issue = "\n" + ("Full issue line.\r\n" * 1300) + "\n"
    profile = Profile(source=tmp_path, commit="a" * 40, issue=issue,
                      hidden=tmp_path / "acceptance.py", write_roots=["src"])
    assert profile.issue == issue

    def encoder(text):
        return len(text.split())

    packed = pack_context([ContextItem("issue", profile.issue, pinned=True)], 6500, encoder=encoder)
    assert json.loads(packed.text)["issue"] == issue
    ledger = ProviderBudget(tmp_path / "budget.sqlite", max_calls=1, max_tokens=18000,
                            max_output_tokens=256, input_encoder=encoder)
    request = {"model": "fixture", "messages": [{"role": "user", "content": packed.text}]}
    ticket, sent = ledger.reserve(request, run_id="test", run_token_limit=18000)
    assert sent["messages"] == request["messages"] and sent["max_tokens"] == 256
    ledger.finish(ticket, {"input_tokens": 1000, "output_tokens": 10})
    with pytest.raises(ExperimentBudgetExceeded, match="global_call_limit"):
        ledger.reserve(request, run_id="test", run_token_limit=18000)
