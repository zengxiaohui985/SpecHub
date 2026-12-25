"""Entrypoint for `python -m spechub_bridge` (stdio MCP Server).

Stdout purity invariant: logging is strictly directed to stderr.
"""

from __future__ import annotations

import logging
import sys

from spechub_bridge.server import create_mcp_server


def main() -> None:
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
    mcp = create_mcp_server()
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
