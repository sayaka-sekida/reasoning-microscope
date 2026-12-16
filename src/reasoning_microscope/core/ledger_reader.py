"""Read-only helper for the closed-loop experiment ledger (condition_list/exp_list.xlsx).

Reads the ledger Excel file directly and returns the results (the same way it was read in the paper's runs).
"""
from __future__ import annotations

import json
from typing import Any

import pandas as pd

from .. import config


_RANGE_FILTERS = (
  ("exp_id_min", "ExpID", "ge"), ("exp_id_max", "ExpID", "le"),
  ("temperature_min", "Temperature-1(degC)", "ge"), ("temperature_max", "Temperature-1(degC)", "le"),
  ("time_min", "time-1(s)", "ge"), ("time_max", "time-1(s)", "le"),
)


def _ledger() -> pd.DataFrame:
  df = pd.read_excel(config.DEFAULT_EXP_LIST_FILE)
  return df.where(df.notna(), None)


def _missing() -> dict | None:
  if config.DEFAULT_EXP_LIST_FILE.exists():
    return None
  return {"error": f"experiment ledger not found: {config.DEFAULT_EXP_LIST_FILE} "
                   f"({config.exp_list_hint()}; see the README)"}


def _rows(df: pd.DataFrame) -> list[dict[str, Any]]:
  return json.loads(df.to_json(orient="records", force_ascii=False))


_KEYS = {"exp_ids", "sample_name", "sort_by", "descending", "limit"} | {k for k, _, _ in _RANGE_FILTERS}


def query_experiments(filters: dict | None = None) -> list[dict[str, Any]]:
  """Filter the ledger rows by filters and return the condition and result columns as a list of dicts."""
  if _missing():
    return [_missing()]
  df, f = _ledger(), (filters or {})
  unknown = sorted(set(f) - _KEYS)
  if unknown:
    return [{"error": f"unknown filter keys: {unknown}", "supported": sorted(_KEYS)}]
  if f.get("sort_by") and f["sort_by"] not in df.columns:
    return [{"error": f"unknown sort_by column: {f['sort_by']!r}", "columns": list(df.columns)}]
  if f.get("exp_ids"):
    try:
      ids = [int(_strip_exp(x)) for x in f["exp_ids"]]
    except (TypeError, ValueError):
      return [{"error": f"exp_ids must be integers (ExpID): {f['exp_ids']!r}"}]
    df = df[df["ExpID"].isin(ids)]
  for key, col, op in _RANGE_FILTERS:
    if f.get(key) is not None:
      v = pd.to_numeric(df[col], errors="coerce")
      df = df[(v >= float(f[key])) if op == "ge" else (v <= float(f[key]))]
  if f.get("sample_name"):
    df = df[df["SampleName"] == f["sample_name"]]
  if f.get("sort_by") in df.columns:
    df = df.sort_values(f["sort_by"], ascending=not f.get("descending"))
  if f.get("limit"):
    df = df.head(int(f["limit"]))
  return _rows(df)


def _strip_exp(value: Any) -> str:
  """Accept an ExpID also in the node form exp:<ExpID>."""
  text = str(value).strip()
  return text.split(":", 1)[1].strip() if text.lower().startswith("exp:") else text


def get_experiment_results(exp_id: str) -> dict[str, Any]:
  """Return one ledger row, split into the specimen information and the results (Results)."""
  if _missing():
    return _missing()
  df = _ledger()
  exp_id = _strip_exp(exp_id)
  hit = df[df["ExpID"].astype(str) == exp_id]
  if hit.empty:
    return {"error": f"ExpID {exp_id} is not in the ledger"}
  row = _rows(hit)[0]
  out = {"ExperimentID": str(row.get("ExpID")), "ExpDate": row.get("ExpDate"),
         "SampleName": row.get("SampleName")}
  if row.get("SampleDate") is not None and row.get("SampleNo") is not None:
    out["SampleID"] = f"{str(row['SampleDate'])[:8]}-{int(row['SampleNo']):03d}"
  out["Results"] = {str(k).split("(")[0]: v for k, v in row.items() if "(" in str(k)}
  return out
