"""
Shared helper that builds MCP tools from a plug-in point (interface) class.

For instrument control and thermodynamic calculation, the user writes the implementation
(the backend). The interface class has one method per tool, and its name, arguments and
description become the MCP tool as they are. A backend inherits that class and only needs
to implement the methods of the tools it uses (a tool that is not implemented returns
"not implemented").

  class MyEpma(EpmaBackend):
    def get_chamber_status(self):
      return {"vacuum_state": "chamber_vacuum", ...}

The backend is given as a "package.module:Class" string (config.EPMA_BACKEND /
config.THERMO_BACKEND; it can also be given by an environment variable).
"""

from __future__ import annotations

import functools
import importlib
import inspect
import typing
from collections.abc import Callable
from typing import Any


def tool(fn: Callable) -> Callable:
  """Mark a method of an interface class so that it is exposed as an MCP tool."""
  fn._is_tool = True
  return fn


def tool_names(interface_cls: type) -> list[str]:
  """Return the names of the tools of an interface class, in definition order."""
  return [n for n, f in vars(interface_cls).items() if getattr(f, "_is_tool", False)]


def load_backend(spec: str, default_cls: type, setting: str = "backend") -> Any:
  """Create a backend from "package.module:Class". If empty, use default_cls.

  `setting` is the name of the setting that gave `spec` (e.g. EPMA_BACKEND); it is named in error messages.
  """
  if not spec:
    return default_cls()
  module_name, _, class_name = spec.partition(":")
  if not class_name:
    raise SystemExit(f"{setting} must be given as 'package.module:Class', got {spec!r}")
  try:
    module = importlib.import_module(module_name)
  except ImportError as exc:
    raise SystemExit(f"{setting}={spec!r}: cannot import module {module_name!r} ({exc}). "
                     "Check the name and that the module is on PYTHONPATH.") from exc
  cls = getattr(module, class_name, None)
  if cls is None:
    raise SystemExit(f"{setting}={spec!r}: module {module_name!r} has no class {class_name!r}")
  return cls()


def register_tools(
  mcp: Any,
  interface_cls: type,
  backend: Any,
  *,
  prepare: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
) -> list[str]:
  """Register the interface methods on mcp as tools that forward to backend.

  The tool names, arguments and descriptions are taken from the interface class (the
  backend's docstrings are not used, so that the contract shown to the agent lives in
  one place). If prepare is given, it adjusts the arguments before they are passed to
  the backend (for example, resolving the composition).
  """
  if not isinstance(backend, interface_cls):
    raise TypeError(f"{type(backend).__name__} must inherit {interface_cls.__name__}")
  names = tool_names(interface_cls)
  for name in names:
    mcp.tool()(_make_tool(name, getattr(interface_cls, name), backend, prepare))
  return names


def _make_tool(name: str, spec_fn: Callable, backend: Any, prepare: Callable | None) -> Callable:
  """Build one tool. Its signature is that of the interface method without self."""
  hints = typing.get_type_hints(spec_fn)
  sig = inspect.signature(spec_fn)
  params = [
    p.replace(annotation=hints.get(p.name, p.annotation))
    for p in list(sig.parameters.values())[1:]
  ]
  new_sig = sig.replace(parameters=params, return_annotation=hints.get("return", sig.return_annotation))

  @functools.wraps(spec_fn)
  def _tool(**kwargs: Any) -> Any:
    notes: dict[str, Any] = {}
    if prepare is not None:
      prepared = prepare(name, kwargs)
      kwargs, notes = prepared if isinstance(prepared, tuple) else (prepared, {})
    try:
      result = getattr(backend, name)(**kwargs)
    except NotImplementedError:
      result = {"error": f"{name} is not implemented by the backend {type(backend).__name__}"}
    except ValueError as e:
      # an argument the backend refused; returned like the other errors so that the agent can read it
      result = {"error": f"{name}: {e}"}
    if notes and isinstance(result, dict):
      result = {**result, **notes}
    return result

  _tool.__signature__ = new_sig
  _tool.__annotations__ = {p.name: p.annotation for p in params} | {"return": new_sig.return_annotation}
  del _tool.__wrapped__
  return _tool
