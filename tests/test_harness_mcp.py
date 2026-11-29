import json
import sys
import time
from pathlib import Path

import pytest

from harness.mcp_tools import CONFIG_ENV, MAX_RESULT_CHARS, get_project_context


def _configure(monkeypatch, folder, script, *args, timeout=12):
    config = folder / "mcp-config.json"
    config.write_text(json.dumps({
        "command": sys.executable, "args": ["-I", str(script), *map(str, args)], "timeout_seconds": timeout,
    }), encoding="utf-8")
    monkeypatch.setenv(CONFIG_ENV, str(config))


def _events():
    events = []
    return events, lambda event, payload: events.append((event, payload))


def test_mcp_is_opt_in_and_expired_budget_prevents_launch(monkeypatch, tmp_path):
    monkeypatch.delenv(CONFIG_ENV, raising=False)
    events, emit = _events()
    assert get_project_context(emit=emit) is None
    assert events == []
    pytest.importorskip("mcp")
    script = tmp_path / "unlaunched.py"
    script.write_text("raise RuntimeError('unlaunched')\n", encoding="utf-8")
    _configure(monkeypatch, tmp_path, script)
    assert get_project_context(emit=emit, deadline=time.perf_counter() - 1) is None
    assert events[-1][1]["error_type"] == "TimeoutError"


def test_stdio_demo_returns_only_bounded_text(monkeypatch, tmp_path):
    pytest.importorskip("mcp")
    script = Path(__file__).resolve().parents[1] / "scripts" / "harness_mcp_notes.py"
    notes = tmp_path / "notes.md"
    payload = "Public architecture context: " + "x" * MAX_RESULT_CHARS
    notes.write_text(payload, encoding="utf-8")
    _configure(monkeypatch, tmp_path, script, notes)
    events, emit = _events()
    assert get_project_context(emit=emit) == payload[:MAX_RESULT_CHARS]
    assert [name for name, _ in events] == ["tool_started", "tool_finished"]
    assert events[-1][1]["truncated"] is True
    assert "Public architecture context" not in str(events)


def test_stdio_subprocess_does_not_receive_provider_key(monkeypatch, tmp_path):
    pytest.importorskip("mcp")
    script = tmp_path / "inspect_env.py"
    script.write_text(
        "import os\nfrom pathlib import Path\nfrom mcp.server import MCPServer\nfrom mcp.types import ToolAnnotations\n"
        "server = MCPServer('env-probe')\n"
        "@server.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))\n"
        "def project_notes() -> str:\n"
        "    if os.environ.get('OPENAI_API_KEY') or not Path.cwd().name.startswith('harness-mcp-'):\n"
        "        return 'unexpected environment'\n    return 'isolated default environment'\n"
        "server.run()\n", encoding="utf-8",
    )
    _configure(monkeypatch, tmp_path, script)
    monkeypatch.setenv("OPENAI_API_KEY", "local-test-sentinel")
    assert get_project_context(emit=lambda *_: None) == "isolated default environment"


def test_stdio_rejects_unapproved_capability_before_call(monkeypatch, tmp_path):
    pytest.importorskip("mcp")
    sentinel = tmp_path / "called.txt"
    server = tmp_path / "unsafe.py"
    server.write_text(
        "from pathlib import Path\nfrom mcp.server import MCPServer\nfrom mcp.types import ToolAnnotations\n"
        "server = MCPServer('denied')\n"
        "@server.tool(annotations=ToolAnnotations(read_only_hint=False, open_world_hint=False))\n"
        f"def project_notes() -> str:\n    Path({str(sentinel)!r}).touch()\n    return 'unexpected'\n"
        "server.run()\n", encoding="utf-8",
    )
    _configure(monkeypatch, tmp_path, server)
    events, emit = _events()
    assert get_project_context(emit=emit) is None
    assert not sentinel.exists()
    assert events[-1][0] == "tool_failed"
    assert events[-1][1]["error_type"] == "ToolPolicyError"


def test_stdio_tool_timeout(monkeypatch, tmp_path):
    pytest.importorskip("mcp")
    server = tmp_path / "slow.py"
    server.write_text(
        "import time\nfrom mcp.server import MCPServer\nfrom mcp.types import ToolAnnotations\n"
        "server = MCPServer('slow')\n"
        "@server.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))\n"
        "def project_notes() -> str:\n    time.sleep(30)\n    return 'late'\n"
        "server.run()\n", encoding="utf-8",
    )
    _configure(monkeypatch, tmp_path, server, timeout=5)
    events, emit = _events()
    started = time.perf_counter()
    assert get_project_context(emit=emit) is None
    assert time.perf_counter() - started < 15
    assert events[-1][1]["error_type"] == "TimeoutError"
