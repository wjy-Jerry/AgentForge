import io
import os
import subprocess
import zipfile

import pytest

from app.storage import package
from app.validators.artifacts import TestValidator, ValidationError, _copy_application


def test_staging_and_package_include_only_generated_application_layout(tmp_path, monkeypatch):
    root = tmp_path / "source"
    files = {
        "src/api.py": "# Example application\n",
        "frontend/index.html": "<p>Example</p>",
        "tests/generated/test_example.py": "# Example test\n",
        "code_manifest.json": "{}",
        "quality_report.json": "{}",
        "data/example.csv": "example\n",
        "src/config.json": "{}",
        "tests/conftest.py": "# Unregistered configuration\n",
        "src/.cache/example.py": "# Cached file\n",
        "unregistered.txt": "example",
    }
    for name, content in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    linked = root / "src" / "copy.py"
    linked.write_text("# Outside the application\n", encoding="utf-8")
    status = list(linked.stat())
    status[3] = 2
    regular_status = package._file_status
    monkeypatch.setattr(package, "_file_status", lambda path: os.stat_result(status) if path == linked else regular_status(path))

    allowed = {"src/api.py", "frontend/index.html", "tests/generated/test_example.py", "code_manifest.json"}
    stage = tmp_path / "stage"
    _copy_application(root, stage)
    assert {path.relative_to(stage).as_posix() for path in stage.rglob("*") if path.is_file()} == allowed
    with zipfile.ZipFile(io.BytesIO(package.application_package(root))) as archive:
        assert set(archive.namelist()) == allowed | {"quality_report.json"}


def test_application_packaging_enforces_total_byte_limit(tmp_path, monkeypatch):
    (tmp_path / "README.md").write_text("Example app", encoding="utf-8")
    (tmp_path / "requirements.txt").write_text("fastapi", encoding="utf-8")
    monkeypatch.setattr(package, "MAX_APPLICATION_BYTES", 15)
    with pytest.raises(ValueError, match="total size or file count"):
        package.application_package(tmp_path)


@pytest.mark.parametrize(
    ("coverage", "junit", "invalid"),
    [
        ('{"totals":{"percent_covered":120}}', '<testsuite><testcase name="sample"/></testsuite>', "coverage.json"),
        ('{"totals":{"percent_covered":90}}', '<unrecognized><testcase name="sample"/></unrecognized>', "pytest-results.xml"),
        ('{"totals":{"percent_covered":90}}', '<!DOCTYPE testsuite><testsuite/>', "pytest-results.xml"),
    ],
)
def test_invalid_validation_report_cannot_admit_success(store, coverage, junit, invalid):
    batch_id = "artifact-check"
    generated = store.output_batch_dir(batch_id) / "tests" / "generated"
    generated.mkdir(parents=True)
    (generated / "test_example.py").write_text("# Example test\n", encoding="utf-8")
    report_dir = store.batch_dir(batch_id) / "单元测试"
    store.write_text(report_dir / invalid, "stale")

    def runner(command, cwd, timeout):
        (cwd / "coverage.json").write_text(coverage, encoding="utf-8")
        (cwd / "pytest-results.xml").write_text(junit, encoding="utf-8")
        return subprocess.CompletedProcess(command, 0, "pytest exited", "")

    with pytest.raises(ValidationError) as error:
        TestValidator(store, runner).validate(batch_id)
    assert error.value.result["report_errors"] == [f"{invalid} is invalid"]
    assert not (report_dir / invalid).exists()
