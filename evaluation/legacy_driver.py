"""Run a pinned historical Orchestrator in its own interpreter."""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

RESULT = "HARNESS_LEGACY="

_VALIDATE = """
import importlib
import json
import sys
from pathlib import Path
sys.path.insert(0, '/workspace/platform')
from app.storage.file_store import FileStore
from app.validators import artifacts
name, batch = sys.argv[1:]
try:
    validator = getattr(artifacts, name)(FileStore(Path('/workspace/batch')))
    result = {'value': validator.validate(batch)}
except Exception as error:
    result = {'error': str(error)[-2000:], 'report': getattr(error, 'result', None)}
print('HARNESS_LEGACY=' + json.dumps(result, ensure_ascii=False))
"""


def _parse(text: str):
    output = next((line for line in reversed(text.splitlines()) if line.startswith(RESULT)), None)
    if output is None:
        raise RuntimeError("Historical process did not produce a structured report.")
    return json.loads(output[len(RESULT):])


def _safe_report(root: Path, name: str):
    path = root / name
    if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(root.resolve()):
        if path.stat().st_size <= 4 * 1024 * 1024:
            return path.read_bytes()
    return None


def install_docker_validation(engine_module, archive: Path, store, docker):
    validation_error = engine_module.CodeValidator.validate.__globals__["ValidationError"]

    def proxy(name):
        class ContainerValidator:
            def __init__(self, storage):
                self.storage = storage

            def validate(self, batch_id):
                with tempfile.TemporaryDirectory(prefix="historical-validator-") as folder:
                    stage = Path(folder)
                    shutil.copytree(archive / "app", stage / "platform/app")
                    app_workspace = stage / "batch"
                    for source in (store.pending_dir, store.generated_dir, store.output_dir):
                        relative = source.relative_to(store.root_dir)
                        shutil.copytree(source, app_workspace / relative)
                    outcome = docker([sys.executable, "-c", _VALIDATE, name, batch_id], stage, 140)
                    if outcome.returncode:
                        raise RuntimeError(f"Historical validation process exited with {outcome.returncode}.")
                    result = _parse(outcome.stdout)
                    if name == "TestValidator":
                        report = app_workspace / store.batch_dir(batch_id).relative_to(store.root_dir) / "单元测试"
                        if report.resolve().is_relative_to(stage.resolve()):
                            for filename in ("pytest-results.xml", "coverage.json", "test_result.json", "pytest_output.txt"):
                                data = _safe_report(report, filename)
                                if data is not None:
                                    destination = store.batch_dir(batch_id) / "单元测试" / filename
                                    destination.parent.mkdir(parents=True, exist_ok=True)
                                    destination.write_bytes(data)
                    if "error" in result:
                        if result.get("report"):
                            raise validation_error(result["error"], result["report"])
                        raise validation_error(result["error"])
                    return result["value"]

        return ContainerValidator

    engine_module.CodeValidator = proxy("CodeValidator")
    engine_module.TestValidator = proxy("TestValidator")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("root", type=Path)
    parser.add_argument("spec", type=Path)
    parser.add_argument("--fixture", action="store_true")
    parser.add_argument("--model", action="store_true")
    parser.add_argument("--model-call-limit", type=int, default=24)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    sys.path.insert(0, str(args.archive))
    from app.adapters.llm import MockLLMAdapter
    from app.adapters.openai_adapter import OpenAIAdapter
    from app.config import get_settings
    from app.orchestrator import engine as engine_module
    from app.storage.file_store import FileStore

    store = FileStore(args.root)
    shutil.copytree(args.archive / "prompts", store.root_dir / "prompts", dirs_exist_ok=True)
    ledger = None
    events = []
    if args.model:
        from harness.model_gateway import ProviderLedger
        from harness.sandbox import DockerExecutor
        settings = get_settings().model_copy(update={"llm_strict": True})
        adapter = OpenAIAdapter(settings=settings)
        if not adapter.available or not all((settings.design_model, settings.code_model, settings.test_model)):
            raise ValueError("Real mode requires a provider key and all three model settings.")
        ledger = ProviderLedger(args.model_call_limit, lambda kind, event: events.append({"kind": kind, "data": event}))
        client = adapter._client.with_options(max_retries=0, timeout=60.0)

        def wrap(method):
            return lambda **kwargs: ledger.invoke(method, **kwargs)

        adapter._client = SimpleNamespace(
            responses=SimpleNamespace(create=wrap(client.responses.create)),
            chat=SimpleNamespace(completions=SimpleNamespace(create=wrap(client.chat.completions.create))),
        )
        install_docker_validation(engine_module, args.archive, store, DockerExecutor())
    else:
        adapter = MockLLMAdapter()
    engine = engine_module.Orchestrator(store=store, llm=adapter)
    kwargs = {"sample_fixture": "vehicle_reservations"} if args.fixture else {}
    started = time.perf_counter()
    batch = engine.create_batch_from_path(args.spec, **kwargs)
    batch = engine.run_batch(batch.batch_id)
    quality = batch.nodes["test"].quality_check_result
    print(RESULT + json.dumps({
        "batch_id": batch.batch_id, "pipeline_status": batch.status,
        "generation_ms": round((time.perf_counter() - started) * 1000),
        "repair_attempts": getattr(batch, "repair_attempts", 0),
        "generated_tests": quality.get("test_counts"), "coverage": quality.get("coverage_pct"),
        "model_usage": ledger.usage() if ledger else None, "events": events,
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
