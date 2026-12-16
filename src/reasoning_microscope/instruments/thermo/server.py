"""
MCP server for thermodynamic calculation (tc-local).

The tools are the methods of interface.ThermoBackend, and their implementation is given by
config.THERMO_BACKEND ("package.module:Class"). If it is not given, the server starts with
the dummy.

How to start: python -m reasoning_microscope.instruments.thermo.server (HTTP on 127.0.0.1:8001)
"""

from __future__ import annotations

import logging
from typing import Any

from ... import config
from ..plugin import load_backend
from ..server import build_app, run
from .dummy import DummyThermoBackend
from .interface import SCM435_WT, ThermoBackend

logger = logging.getLogger(__name__)


def load_composition(lot_no: int) -> dict[str, float]:
  """Return the composition [wt%] of a lot from the composition table (config.COMPOSITIONS_FILE).

  The table has the column SampleLotNo and, for each element, <element>_Max / <element>_Min;
  their mean is used as the composition (Fe is the balance and is not in the table).
  Raises ValueError if the lot is not found.
  """
  import pandas as pd

  df = pd.read_excel(config.COMPOSITIONS_FILE)
  matched = df[df["SampleLotNo"] == lot_no]
  if matched.empty:
    raise ValueError(f"SampleLotNo {lot_no} not found in {config.COMPOSITIONS_FILE}")
  row = matched.iloc[0]
  elements = sorted({c.split("_")[0] for c in df.columns if c.endswith(("_Max", "_Min"))})
  return {el: (float(row[f"{el}_Max"]) + float(row[f"{el}_Min"])) / 2.0 for el in elements}


def resolve_composition(name: str, kwargs: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
  """Decide the composition: composition > sample_lot_no > the SCM435 approximation.

  Returns the arguments for the backend and notes added to the tool result, so that the
  agent can see where the composition came from.
  """
  if "sample_lot_no" not in kwargs and "composition" not in kwargs:
    return kwargs, {}
  if kwargs.get("composition"):
    return kwargs, {"composition_source": "given"}
  lot = kwargs.get("sample_lot_no")
  if lot is not None:
    try:
      kwargs["composition"] = load_composition(lot)
      return kwargs, {"composition_source": f"compositions table, SampleLotNo {lot}"}
    except (OSError, ValueError, KeyError) as e:
      reason = f"composition of SampleLotNo {lot} not available ({e})"
  else:
    reason = "neither composition nor sample_lot_no was given"
  logger.warning("%s; using the SCM435 approximation", reason)
  kwargs["composition"] = dict(SCM435_WT)
  return kwargs, {"composition_source": "SCM435 approximation",
                  "warning": f"{reason}; the approximate composition of SCM435 was used"}


def build_thermo_app(backend: ThermoBackend | None = None):
  """Return the tc-local ASGI app. If backend is not given, build it from config."""
  if backend is None:
    backend = load_backend(config.THERMO_BACKEND, DummyThermoBackend, "THERMO_BACKEND")
  return build_app("tc-local", config.THERMO_MCP_PORT, ThermoBackend, backend, prepare=resolve_composition)


if __name__ == "__main__":
  run(build_thermo_app(), config.THERMO_MCP_PORT, "tc-local", "THERMO_MCP_PORT")
