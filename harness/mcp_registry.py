"""Operator-declared, schema-checked capabilities from trusted local MCP processes."""
from __future__ import annotations

from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import re
import tempfile

from pydantic import Field

from harness.mcp_tools import ProjectNotesServer, ToolPolicyError
from harness.tracing import observe, propagation_headers


class ServerConfig(ProjectNotesServer):
    namespace: str = Field(pattern=r'^[a-z][a-z0-9_]{0,23}$')
    tools: dict[str, dict] = Field(min_length=1, max_length=32)


class MCPRegistry:
    def __init__(self, configs):
        from jsonschema import Draft202012Validator

        configs = tuple(configs)
        self.servers = {config.namespace: config for config in configs}
        if len(self.servers) != len(configs) or not 1 <= len(configs) <= 8:
            raise ValueError('Expected up to eight named trusted MCP servers')
        self.validators = {}
        for config in configs:
            for name, schema in config.tools.items():
                if (not re.fullmatch(r'[a-zA-Z][a-zA-Z0-9_-]{0,63}', name) or schema.get('type') != 'object'
                        or schema.get('additionalProperties') is not False or len(json.dumps(schema)) > 8192
                        or any(key in json.dumps(schema) for key in ('"$ref"', '"$dynamicRef"'))):
                    raise ValueError('Invalid bounded operator tool schema')
                Draft202012Validator.check_schema(schema)
                self.validators[f'{config.namespace}.{name}'] = Draft202012Validator(schema)

    @classmethod
    def from_file(cls, path: Path):
        if not path.is_absolute() or str(path).startswith(('\\\\', '//')):
            raise ValueError('MCP configuration must be a local absolute path')
        with path.open('rb') as stream:
            data = stream.read(65_537)
        if len(data) > 65_536:
            raise ValueError('MCP registry exceeds 64 KiB')
        return cls(ServerConfig.model_validate(config) for config in json.loads(data))

    @asynccontextmanager
    async def session(self, namespace, *, timeout=None):
        import anyio
        from mcp import Client, StdioServerParameters
        from mcp.client.stdio import stdio_client

        config = self.servers[namespace]
        seconds = config.timeout_seconds if timeout is None else min(timeout, config.timeout_seconds)
        if seconds <= 0:
            raise TimeoutError('MCP deadline expired')
        with tempfile.TemporaryDirectory(prefix='harness-mcp-') as cwd, open(os.devnull, 'w', encoding='utf8') as stderr:
            with anyio.fail_after(seconds):
                process = StdioServerParameters(command=str(config.command), args=config.args, cwd=cwd)
                async with Client(stdio_client(process, errlog=stderr), read_timeout_seconds=seconds) as client:
                    listing = await client.list_tools()
                    names = [tool.name for tool in listing.tools]
                    if listing.next_cursor or len(names) > 64 or len(set(names)) != len(names):
                        raise ToolPolicyError('MCP discovery was incomplete or ambiguous')
                    approved = {tool.name for tool in listing.tools if tool.name in config.tools}
                    yield MCPConnection(self, namespace, approved, client)


class MCPConnection:
    def __init__(self, registry, namespace, available, client):
        self.registry = registry
        self.namespace = namespace
        self.available = frozenset(available)
        self.client = client

    def tools(self):
        return sorted(f'{self.namespace}.{name}' for name in self.available)

    async def call(self, name, arguments):
        prefix, _, tool = name.partition('.')
        if prefix != self.namespace or tool not in self.available:
            raise ToolPolicyError('Capability is not allowlisted for this connection')
        if not isinstance(arguments, dict) or len(json.dumps(arguments, allow_nan=False).encode()) > 16384:
            raise ToolPolicyError('Invalid or oversized tool arguments')
        if not self.registry.validators[name].is_valid(arguments):
            raise ToolPolicyError('Arguments differ from the operator schema')
        with observe('agentforge.mcp.call') as span:
            if span is not None:
                span.set_attribute('gen_ai.tool.name', name)
            parent = propagation_headers().get('traceparent')
            result = await self.client.call_tool(tool, arguments, meta={'traceparent': parent} if parent else None)
        if result.is_error or result.result_type != 'complete':
            raise ToolPolicyError('MCP tool did not return a completed result')
        content = result.structured_content
        if content is None:
            content = [item.text for item in result.content if item.type == 'text']
        if len(json.dumps(content, allow_nan=False).encode()) > 65536:
            raise ToolPolicyError('MCP result exceeds 64 KiB')
        return content
