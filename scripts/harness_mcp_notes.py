"""Trusted stdio demo serving an operator-selected, read-only project notes file."""

import argparse
from pathlib import Path

from mcp.server import MCPServer
from mcp.types import ToolAnnotations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("notes", type=Path)
    path = parser.parse_args().notes
    server = MCPServer("Harness project notes")

    @server.tool(annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False))
    def project_notes() -> str:
        """Read the project notes selected when starting this local server."""
        with path.open(encoding="utf-8") as notes:
            return notes.read(4_001)

    server.run(transport="stdio")


if __name__ == "__main__":
    main()
