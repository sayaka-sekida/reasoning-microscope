"""
Reads the decision log of closed-loop experiments (JSONL, 1 cycle = 1 line).

The decision log is written by the autonomous loop of the closed-loop experiments (the writer is not part of this release).
The knowledge graph reads it to return, as the content of an experiment node, the reasoning written when that experiment was chosen.
"""

from __future__ import annotations

import json
from pathlib import Path

from .. import config


def find_rationale_by_experiment_uuid(experiment_uuid: str) -> str | None:
  """Return the reasoning text (rationale) from the decision log linked to the experiment with the given ExperimentUUID.

  Scans the decision logs of all campaigns (subdirectories under DECISION_LOG_DIR and the
  backward-compatible root decisions.jsonl) and returns the rationale of the latest record whose
  experiment_uuid matches. None if there is no match (e.g. experiments not run through the autonomous loop).

  Raises FileNotFoundError if the decision-log folder does not exist, so that the caller can report it.
  """
  if not experiment_uuid:
    return None
  root = Path(config.DECISION_LOG_DIR)
  if not root.exists():
    raise FileNotFoundError(f"file not found: {root}")
  found: str | None = None
  for path in root.glob("**/decisions.jsonl"):
    try:
      with open(path, encoding="utf-8") as f:
        for line in f:
          line = line.strip()
          if not line:
            continue
          rec = json.loads(line)
          if rec.get("experiment_uuid") == experiment_uuid and rec.get("rationale"):
            found = str(rec["rationale"])
    except (OSError, ValueError):
      continue
  return found
