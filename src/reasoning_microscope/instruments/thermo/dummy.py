"""
Dummy thermodynamic backend (for checking the wiring).

It does no calculation and returns the received arguments with a "dummy" mark. Use it to
confirm that the server starts, the tools are listed, and the composition has been
resolved. The numbers have no meaning.
"""

from __future__ import annotations

from typing import Any

from ..plugin import tool_names
from .interface import ThermoBackend


class DummyThermoBackend(ThermoBackend):
  """Return, for every tool, a fixed result showing that nothing was calculated."""

  def list_databases(self) -> dict[str, Any]:
    return {"dummy": True, "databases": ["DUMMY"], "default": "DUMMY"}


def _dummy_method(name: str):
  def method(self, **kwargs: Any) -> dict[str, Any]:
    return {"dummy": True, "tool": name,
            "error": "no calculation was done: no thermodynamic backend is configured (set THERMO_BACKEND); "
                     "this is the dummy backend",
            "arguments": kwargs}

  method.__name__ = name
  return method


for _name in tool_names(ThermoBackend):
  if _name not in vars(DummyThermoBackend):
    setattr(DummyThermoBackend, _name, _dummy_method(_name))
