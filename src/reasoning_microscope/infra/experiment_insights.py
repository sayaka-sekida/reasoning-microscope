"""
Reads the insights gained from experiments (internal knowledge), kept as JSONL. This release only reads them.

Three kinds of records are kept in the same JSONL, tagged with their kind:
- "measurement": measured facts recorded from the results of an experiment (fixed values).
- "finding":     reasoned insights that the LLM put into words from results, tc calculations and quality.
- "retraction":  withdrawal of an insight found to be wrong (not a deletion). The ledger is append-only, so
                 the target record is not removed; the fact of the withdrawal and its reason are added. It disappears
                 from searches immediately, but "why it was wrong" is kept as an asset.

search() is an attribute-filter search; semantic search over the insights is done by the retrieval index
(semantic_search_knowledge with kinds=["insight"]).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .. import config

RETRACTION_KIND = "retraction"


class ExperimentInsights:
  """Reading and searching the experiment-insight JSONL."""

  def __init__(self, path: str | Path | None = None) -> None:
    self.path = Path(path) if path is not None else config.INSIGHTS_FILE
    self.skipped_lines: list[int] = []

  def _records(self) -> list[dict[str, Any]]:
    """Read all records. Lines that are not JSON objects are skipped and their numbers left in skipped_lines."""
    self.skipped_lines = []
    if not self.path.exists():
      return []
    records: list[dict[str, Any]] = []
    with open(self.path, encoding="utf-8") as f:
      for number, line in enumerate(f, 1):
        line = line.strip()
        if not line:
          continue
        try:
          rec = json.loads(line)
        except ValueError:
          self.skipped_lines.append(number)
          continue
        if isinstance(rec, dict):
          records.append(rec)
        else:
          self.skipped_lines.append(number)
    return records

  def retractions(self) -> dict[str, str]:
    """Return {id of a retracted insight: reason}."""
    return _retractions(self._records())

  def search(
    self,
    composition: dict[str, float] | None = None,
    tags: list[str] | None = None,
    objective: str | None = None,
    kind: str | None = None,
    limit: int = 20,
    include_retracted: bool = False,
  ) -> list[dict[str, Any]]:
    """Return insights matching attribute filters, newest first.

    composition matches records whose contained elements and values match exactly; tags matches records
    that contain all the given tags. For semantic search in natural language, use the retrieval index.

    Withdrawn insights are not returned by default. With include_retracted=True, they are returned too, with the
    withdrawal reason in retracted_reason (so the history of corrections can be read back).
    Lines that are not valid JSON are skipped; their line numbers are left in `skipped_lines`.
    """
    records = self._records()
    if not records:
      return []
    retracted = _retractions(records)

    def matches(rec: dict[str, Any]) -> bool:
      if rec.get("kind") == RETRACTION_KIND and kind != RETRACTION_KIND:
        return False
      if not include_retracted and str(rec.get("id") or "") in retracted:
        return False
      if kind is not None and rec.get("kind") != kind:
        return False
      if objective is not None and rec.get("objective") != objective:
        return False
      if composition is not None and rec.get("composition") != composition:
        return False
      if tags:
        rec_tags = set(rec.get("tags", []))
        if not set(tags).issubset(rec_tags):
          return False
      return True

    filtered = []
    for rec in records:
      if not matches(rec):
        continue
      rid = str(rec.get("id") or "")
      if rid in retracted:
        rec = dict(rec)
        rec["retracted"] = True
        rec["retracted_reason"] = retracted[rid]
      filtered.append(rec)
    return list(reversed(filtered))[:limit]


def _retractions(records: list[dict[str, Any]]) -> dict[str, str]:
  return {str(r["target_id"]): str(r.get("reason", "")) for r in records
          if r.get("kind") == RETRACTION_KIND and r.get("target_id")}
