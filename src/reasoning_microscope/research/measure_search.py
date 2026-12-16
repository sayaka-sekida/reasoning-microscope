"""
Look up the measurement ledger (read only).

The ledger (store/measurement_ledger/measurements.sqlite) is built outside this release. This module only
reads it: it aggregates the measurement conditions actually used per instrument and searches measurements
with their features.
"""

from __future__ import annotations

from .. import config
from ..measure.store import MeasurementStore

POOLABILITY: dict[str, str] = {
  "correlation_length_um": "unsafe",
  "equivalent_grain_size_um": "unsafe",
  "edge_density_per_um": "unsafe",
  "indexed_fraction": "safe",
  "ebsd_step_um": "safe",
  "ebsd_n_points": "safe",
  "high_angle_fraction": "caution",
  "kam_mean_deg": "unsafe",
  "kam_p90_deg": "unsafe",
  "grain_size_um": "caution",
  "phase_fraction": "caution",
  "ci_median": "caution",
  "iq_median": "unsafe",
  "iq_cv": "caution",
  "ebsd_area_um2": "unsafe",
}


def poolability(name: str) -> str:
  """Return whether the feature may be pooled across conditions (unregistered names fall to the safe side, caution)."""
  return POOLABILITY.get(name, "caution")


def instrument_conditions(instrument: str | None = None,
                          technique: str | None = None, top: int = 8) -> dict:
  """Aggregate from the ledger, per instrument, "the measurement conditions actually used".

  Measurement conditions should be based not on nominal specifications or memory but on two things:
  (1) the actual values in the ledger returned by this function, and (2) the experimental-methods chapters of papers.
  """
  cols = [("accel_kv", "accelerating voltage kV"), ("probe_current_na", "probe current nA"),
          ("mag", "magnification"), ("dwell_s", "dwell time s")]
  import sqlite3

  if not config.MEASUREMENTS_DB_FILE.exists():
    return {"error": f"measurement ledger not found: {config.MEASUREMENTS_DB_FILE} (see the README for the database layout)"}
  con = sqlite3.connect(f"file:{config.MEASUREMENTS_DB_FILE.as_posix()}?mode=ro", uri=True)
  try:
    cur = con.cursor()
    if not instrument:
      rows = cur.execute(
        "select ifnull(instrument,'(unknown)'), technique, count(*) from measurements "
        + ("where lower(technique) = lower(?) " if technique else "")
        + "group by 1,2 order by 3 desc", [technique] if technique else []).fetchall()
      return {"mode": "overview",
              "rows": [{"instrument": a, "technique": b, "count": c} for a, b, c in rows],
              "note": "Specify an instrument to get the distribution of conditions. Rows whose instrument is (unknown) are"
                      " measurements whose instrument could not be identified; pass \"(unknown)\" to see them."}
    if instrument == "(unknown)":
      where, args = "instrument is null", []
    else:
      where, args = "lower(instrument) = lower(?)", [instrument.strip()]
    if technique:
      where += " and lower(technique) = lower(?)"
      args.append(technique)
    total = cur.execute(
      f"select count(*) from measurements where {where}", args).fetchone()[0]
    if total == 0:
      return {"mode": "conditions", "instrument": instrument, "technique": technique,
              "total": 0, "techniques": [],
              "note": "No match. **\"Not in the ledger\" does not mean \"not used\"**"
                      " (the format may be unsupported or missed by the scan). Check the counts per technique without"
                      " specifying instrument, and also look at the file extensions in the actual folders."}
    techs = [r[0] for r in cur.execute(
      f"select distinct technique from measurements where {where} order by 1", args).fetchall()]
    out = []
    for t in techs:
      w, a = (where, args) if technique else (where + " and technique = ?", [*args, t])
      n = cur.execute(f"select count(*) from measurements where {w}", a).fetchone()[0]
      dist = {}
      for col, label in cols:
        rows = cur.execute(
          f"select {col}, count(*) from measurements where {w} and {col} is not null "
          f"group by 1 order by 2 desc limit ?", (*a, top)).fetchall()
        dist[col] = [{"value": v, "count": c} for v, c in rows]
      out.append({"technique": t, "count": n, "conditions": dist})
    return {"mode": "conditions", "instrument": instrument, "technique": technique,
            "total": total, "techniques": out,
            "note": "Conditions change with the purpose, so do not reuse the most frequent value as is; compare with the"
                    " experimental-methods chapters of papers (semantic_search_knowledge(kinds=[\"paper\"]))."}
  finally:
    con.close()


def search(technique: str | None = None, instrument: str | None = None,
           member_folder: str | None = None, element: str | None = None,
           session_key: str | None = None,
           limit: int = 20, with_features: bool = True,
           poolable_only: bool = False) -> dict:
  """Look up the feature ledger by attributes (strict filtering, not semantic search).

  To search in natural language, use RAG (`semantic_search_knowledge(kinds=["measurement"])`).
  This function is for mechanical filtering such as "only the Mn maps of the iHP200F instrument".

  Args:
    poolable_only: True returns only the features that can be compared across measurement conditions
      (quantities with length or area dimensions follow the field of view, so they are dropped).
  """
  rows = MeasurementStore().search(
    technique=technique, instrument=instrument, member_folder=member_folder,
    element=element, session_key=session_key, limit=limit, with_features=with_features)
  if with_features:
    for r in rows:
      kept = []
      for f in r.get("features", []):
        f["poolable"] = poolability(f["name"])
        if not poolable_only or f["poolable"] == "safe":
          kept.append(f)
      r["features"] = kept
  return {
    "count": len(rows),
    "measurements": rows,
    "note": "Measurements whose quantification is counts_only are X-ray counts, not concentrations. "
            "A feature's poolable declares whether it may be compared across conditions (safe/caution/unsafe), "
            "based on measured condition dependence in real data. unsafe ones (quantities with dimensions, such as correlation length) "
            "follow the field of view, so do not compare them between data from different instruments or fields of view.",
  }
