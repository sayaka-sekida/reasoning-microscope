"""
Measurement ledger (SQLite), read only.

The ledger is built outside this release. `SCHEMA` below records its layout, for anyone who builds a ledger
of their own to search with these tools. It has 2 tables:
  - `measurements`: metadata of one measurement unit (instrument, conditions, field of view, source, quality flags,
    and the links to a document and a specimen)
  - `features`    : features computed from that measurement (name, channel, value, unit, version, caveat)
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .. import config


def member_folder_name(folder: str) -> str:
  """The last segment of a member folder (`groupX/member_y` -> `member_y`; `/` and `\\` both separate)."""
  return str(folder or "").replace("\\", "/").rstrip("/").split("/")[-1]


def member_folder_clause(value: str) -> tuple[str, list[str]]:
  """SQL condition matching a member folder given in full, or by its last segment when no folder is given.

  `member_y` matches `member_y` and `groupX/member_y`; `groupX/member_y` matches only that folder
  (written with `/` or `\\`, with or without a trailing separator).
  """
  text = str(value or "").replace("\\", "/").strip("/")
  if "/" in text:
    forms = [text, text + "/", text.replace("/", "\\"), text.replace("/", "\\") + "\\"]
    return f"member_folder IN ({','.join('?' * len(forms))})", forms
  esc = text.replace("!", "!!").replace("%", "!%").replace("_", "!_")
  patterns = [f"%/{esc}", f"%/{esc}/", f"%\\{esc}", f"%\\{esc}\\"]
  clause = "(member_folder = ? OR member_folder = ? OR " + " OR ".join(
    ["member_folder LIKE ? ESCAPE '!'"] * len(patterns)) + ")"
  return clause, [text, text + "/", *patterns]


# The layout of the ledger (documentation; this release does not create or change the ledger).
SCHEMA = """
CREATE TABLE IF NOT EXISTS measurements (
  measurement_id     TEXT PRIMARY KEY,
  session_key        TEXT NOT NULL,
  member_folder      TEXT NOT NULL,
  doc_id             TEXT,
  doc_class          TEXT,               -- kind of the source document (not read by the tools)
  format             TEXT NOT NULL,
  technique          TEXT NOT NULL,
  instrument         TEXT,
  automatable        INTEGER,          -- 1/0/NULL (NULL means "unknown")
  source_path        TEXT NOT NULL,
  accel_kv           REAL,
  probe_current_na   REAL,
  mag                REAL,
  dwell_s            REAL,
  nx                 INTEGER,
  ny                 INTEGER,
  pixel_size_um      REAL,
  field_w_um         REAL,
  field_h_um         REAL,
  elements           TEXT,
  quantification     TEXT NOT NULL,
  quality_flags      TEXT,
  feature_set_version TEXT,
  preview_path       TEXT,
  acquired_at        TEXT,
  scanned_at         TEXT,
  -- When judged to be another copy of the same measurement, holds the measurement_id of the representative.
  -- The row is not deleted from the ledger (no data are lost); the tools return it, after the representatives.
  duplicate_of       TEXT,
  -- Link to the paper. standard=standard specimen (not measurement data of a paper) /
  -- composition_matched=the composition in the specimen name matches a material of the paper / unknown=undecided.
  -- **published is never written on a guess** (it would lead to wrong citations; only firm evidence is marked).
  publication_status TEXT,
  publication_note   TEXT,
  -- specimen_id in the specimen ledger (specimens.json). Only when this is filled can measurements be
  -- narrowed down by composition and heat-treatment conditions. **Automatic matching only suggests**;
  -- a person confirms (the grounds for the decision are kept in specimen_note).
  specimen_id        TEXT,
  specimen_status    TEXT,           -- suggested / confirmed / rejected
  specimen_note      TEXT
);
CREATE INDEX IF NOT EXISTS idx_meas_session ON measurements(session_key);
CREATE INDEX IF NOT EXISTS idx_meas_member  ON measurements(member_folder);
CREATE INDEX IF NOT EXISTS idx_meas_tech    ON measurements(technique);
CREATE INDEX IF NOT EXISTS idx_meas_dup      ON measurements(duplicate_of);
CREATE INDEX IF NOT EXISTS idx_meas_specimen ON measurements(specimen_id);

CREATE TABLE IF NOT EXISTS features (
  measurement_id TEXT NOT NULL,
  name           TEXT NOT NULL,
  channel        TEXT,
  value          REAL NOT NULL,
  unit           TEXT NOT NULL,
  version        TEXT NOT NULL,
  caveat         TEXT,
  PRIMARY KEY (measurement_id, name, channel)
);
"""


class MeasurementStore:
  """Reads the measurement ledger (read only; the ledger is built outside this release)."""

  def __init__(self, path: Path | None = None) -> None:
    self.path = Path(path) if path else config.MEASUREMENTS_DB_FILE

  @contextmanager
  def _conn(self) -> Iterator[sqlite3.Connection]:
    if not self.path.exists():
      raise FileNotFoundError(f"measurement ledger not found: {self.path} (see the README for the database layout)")
    conn = sqlite3.connect(f"file:{self.path.as_posix()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
      yield conn
    finally:
      conn.close()

  def search(self, technique: str | None = None, instrument: str | None = None,
             member_folder: str | None = None, element: str | None = None,
             session_key: str | None = None,
             limit: int = 50, with_features: bool = False,
             exclude_duplicates: bool = False) -> list[dict[str, Any]]:
    """Query measurements by condition (the basis of the MCP search tool).

    Args:
      with_features: if True, fold `features` (name, channel, value, unit, caveat) into each measurement.
      exclude_duplicates: duplicate copies are excluded only when True. **By default everything is returned**
        (duplicates are recorded but not excluded automatically; a person decides which copy to use).

    **Representatives come first** in the order (`duplicate_of IS NULL` first, then newest first).
    This matters when the result is cut by `limit`.
    """
    clauses, args = [], []
    if exclude_duplicates:
      clauses.append("duplicate_of IS NULL")
    if technique:
      clauses.append("lower(technique) = lower(?)")
      args.append(technique.strip())
    if instrument:
      clauses.append("lower(instrument) = lower(?)")
      args.append(instrument.strip())
    if member_folder:
      clause, clause_args = member_folder_clause(member_folder)
      clauses.append(clause)
      args.extend(clause_args)
    session_key = (session_key or "").strip()
    if session_key.lower().startswith("measurement:"):
      session_key = session_key.split(":", 1)[1]
    if session_key:
      clauses.append("session_key = ?")
      args.append(session_key)
    element = (element or "").strip().strip(",").strip()
    if element:
      clauses.append("(',' || elements || ',') LIKE ?")
      args.append(f"%,{element},%")
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    with self._conn() as conn:
      rows = conn.execute(
        f"SELECT * FROM measurements{where} "
        "ORDER BY (duplicate_of IS NULL) DESC, scanned_at DESC LIMIT ?",
        (*args, limit),
      ).fetchall()
      out = [dict(r) for r in rows]
      if with_features:
        for d in out:
          feats = conn.execute(
            "SELECT name, channel, value, unit, caveat FROM features "
            "WHERE measurement_id = ? ORDER BY channel, name",
            (d["measurement_id"],),
          ).fetchall()
          d["features"] = [dict(f) for f in feats]
    return out
