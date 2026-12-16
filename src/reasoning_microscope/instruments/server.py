"""
Shared helper that builds a plug-in point server (used by both epma-local and tc-local).

Like the lab-automation server (core/mcp_server.py), it accepts connections only from the
same PC and listens on stateless HTTP.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from .. import config
from .plugin import register_tools


def build_app(
  name: str,
  port: int,
  interface_cls: type,
  backend: Any,
  *,
  prepare: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
):
  """Return a FastMCP ASGI app holding the interface tools (the FastMCP instance is app.state.fastmcp)."""
  mcp = FastMCP(
    name,
    host=config.MCP_HOST,
    port=port,
    stateless_http=True,
    transport_security=TransportSecuritySettings(
      enable_dns_rebinding_protection=True,
      allowed_hosts=config.MCP_ALLOWED_HOSTS,
      allowed_origins=config.MCP_ALLOWED_ORIGINS,
    ),
  )
  register_tools(mcp, interface_cls, backend, prepare=prepare)
  app = mcp.streamable_http_app()
  app.state.fastmcp = mcp
  app.state.backend = backend
  return app


def ensure_port_free(port: int, env_name: str) -> None:
  """If something is already listening on port, refuse to start and raise SystemExit.

  On Windows, a server can listen on 127.0.0.1 on top of a port that another program
  already listens on at 0.0.0.0, and then it is unclear which one receives a request.
  This stops that before starting.
  """
  import socket

  try:
    with socket.create_connection((config.MCP_HOST, port), timeout=0.3):
      pass
  except OSError:
    return
  raise SystemExit(f"Port {port} is already in use by another program. "
                   f"Choose another port with the environment variable {env_name}, "
                   "and change the URL in .mcp.json to match.")


def run(app, port: int, label: str, env_name: str) -> None:
  """Start the app. env_name is the environment variable that changes the port (shown in the message when the port is in use)."""
  import uvicorn

  ensure_port_free(port, env_name)
  backend = type(app.state.backend).__name__
  print(f"Starting {label} on http://{config.MCP_HOST}:{port}/mcp with backend {backend} (local access only)",
        flush=True)
  uvicorn.run(app, host=config.MCP_HOST, port=port)
