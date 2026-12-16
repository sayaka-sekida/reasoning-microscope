"""
MCP server for FE-EPMA control (epma-local).

The tools are the methods of interface.EpmaBackend, and their implementation is given by
config.EPMA_BACKEND ("package.module:Class"). If it is not given, the server starts with
the dummy (the instrument is not operated).

How to start: python -m reasoning_microscope.instruments.epma.server (HTTP on 127.0.0.1:8002)
"""

from __future__ import annotations

from ... import config
from ..plugin import load_backend
from ..server import build_app, run
from .dummy import DummyEpmaBackend
from .interface import EpmaBackend


def build_epma_app(backend: EpmaBackend | None = None):
  """Return the epma-local ASGI app. If backend is not given, build it from config."""
  if backend is None:
    backend = load_backend(config.EPMA_BACKEND, DummyEpmaBackend, "EPMA_BACKEND")
  return build_app("epma-local", config.EPMA_MCP_PORT, EpmaBackend, backend)


if __name__ == "__main__":
  run(build_epma_app(), config.EPMA_MCP_PORT, "epma-local", "EPMA_MCP_PORT")
