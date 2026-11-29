from __future__ import annotations

import os
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator


CONFIG_ENV = "HARNESS_MCP_PROJECT_NOTES"
TOOL_NAME = "project_notes"
MAX_RESULT_CHARS = 4_000


class ProjectNotesServer(BaseModel):
    """Operator-owned executable configuration, outside the run request and model schema."""

    model_config = ConfigDict(extra="forbid")
    command: Path
    args: list[str] = Field(default_factory=list, max_length=12)
    timeout_seconds: float = Field(default=5, gt=0, le=15)

    @field_validator("command")
    @classmethod
    def local_executable(cls, command: Path) -> Path:
        if (not command.is_absolute() or str(command).startswith(("\\\\", "//"))
                or command.suffix.lower() in {".bat", ".cmd", ".ps1"} or not command.is_file()):
            raise ValueError("MCP needs an absolute, local executable path")
        return command


class ToolPolicyError(RuntimeError):
    pass


def _load_config(config_path: Path) -> ProjectNotesServer:
    if not config_path.is_absolute() or str(config_path).startswith(("\\\\", "//")):
        raise ValueError("MCP configuration must be an absolute local file path")
    with config_path.open("rb") as file:
        contents = file.read(8193)
    if len(contents) > 8192:
        raise ValueError("MCP configuration exceeds 8192 bytes")
    return ProjectNotesServer.model_validate_json(contents)


async def _call(server: ProjectNotesServer, timeout: float) -> tuple[str, bool]:
    import anyio
    from mcp import Client, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from mcp.types import TextContent

    # Stdio servers run under the host account. An empty cwd prevents implicit project inputs.
    with tempfile.TemporaryDirectory(prefix="harness-mcp-") as cwd, open(os.devnull, "w", encoding="utf-8") as stderr, anyio.fail_after(timeout):
        process = StdioServerParameters(command=str(server.command), args=server.args, cwd=cwd)
        async with Client(stdio_client(process, errlog=stderr), read_timeout_seconds=timeout) as client:
            listing = await client.list_tools()
            matching = [tool for tool in listing.tools if tool.name == TOOL_NAME]
            if len(matching) != 1 or listing.next_cursor:
                raise ToolPolicyError("Expected a single unambiguous project_notes capability")
            tool, = matching
            if (not tool.annotations or tool.annotations.read_only_hint is not True
                    or tool.annotations.open_world_hint is not False
                    or tool.input_schema.get("type") != "object"
                    or tool.input_schema.get("properties") or tool.input_schema.get("required")):
                raise ToolPolicyError("MCP capability must be read-only, closed-world and take no input")
            result = await client.call_tool(TOOL_NAME, arguments={})
            if result.is_error or result.result_type != "complete":
                raise ToolPolicyError("MCP tool did not return a completed read result")
            collected = ""
            for item in result.content:
                if isinstance(item, TextContent):
                    prefix = "\n" if collected else ""
                    remaining = MAX_RESULT_CHARS + 1 - len(collected)
                    collected += prefix + item.text[:max(0, remaining - len(prefix))]
                    if len(collected) > MAX_RESULT_CHARS:
                        break
            if not collected.strip():
                raise ToolPolicyError("MCP tool returned no text")
            return collected[:MAX_RESULT_CHARS], len(collected) > MAX_RESULT_CHARS


def get_project_context(*, emit: Callable[[str, dict], None], deadline: float | None = None) -> str | None:
    """Supply optional planner data without sending the specification or workspace to the server."""
    config = os.environ.get(CONFIG_ENV)
    if not config:
        return None
    started = time.perf_counter()
    event = {"tool": f"mcp.{TOOL_NAME}", "transport": "stdio"}
    emit("tool_started", event)
    try:
        import anyio

        server = _load_config(Path(config))
        remaining = server.timeout_seconds if deadline is None else deadline - time.perf_counter()
        timeout = min(server.timeout_seconds, remaining)
        if timeout <= 0:
            raise TimeoutError("Run time budget exhausted before the MCP call")
        text, truncated = anyio.run(_call, server, timeout)
    except Exception as exc:
        while isinstance(exc, BaseExceptionGroup) and len(exc.exceptions) == 1:
            exc = exc.exceptions[0]
        emit("tool_failed", event | {"error_type": type(exc).__name__,
                                    "duration_ms": round((time.perf_counter() - started) * 1000)})
        return None
    emit("tool_finished", event | {"result_chars": len(text), "truncated": truncated,
                                    "duration_ms": round((time.perf_counter() - started) * 1000)})
    return text
