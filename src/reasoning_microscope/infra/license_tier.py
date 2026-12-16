"""Disclosure tiers of the knowledge base (license_tier), and the decision of what may be returned to each role.

Each chunk in the index gets a tier, and search results are filtered by role when they are returned.
The server in this release runs only on the local PC, and the role is always full (return everything).

There are 4 tiers. **Deny by default** throughout; anything unknown is treated in the strictest way.

  open        may be given to anyone (only items explicitly confirmed)
  publisher   full text under a publisher's subscription. Outside, reduce it to the bibliography and DOI
  internal    within the organization only. Papers and the figures and measurements from them, insights, topics, reports
  restricted  restricted by contract (instrument manuals, etc.). Never given outside

The tier is written into the metadata of each passage when the index is built (not part of this release);
this module only reads it.
"""

from __future__ import annotations

from typing import Any


OPEN = "open"
PUBLISHER = "publisher"
INTERNAL = "internal"
RESTRICTED = "restricted"

_SEVERITY = {OPEN: 0, PUBLISHER: 1, INTERNAL: 2, RESTRICTED: 3}

_ROLE_POLICY: dict[str, dict[str, str]] = {
  "full":     {OPEN: "full", PUBLISHER: "full", INTERNAL: "full", RESTRICTED: "full"},
  "public":   {OPEN: "full", PUBLISHER: "biblio", INTERNAL: "deny", RESTRICTED: "deny"},
}

def visibility(tier: str | None, role: str) -> str:
  """Return how the role treats the tier (full / biblio / deny).

  An empty or unknown tier is treated as the strictest, restricted (deny by default).
  An unknown role is treated the same as public (never fall to the permissive side).
  """
  policy = _ROLE_POLICY.get(role) or _ROLE_POLICY["public"]
  key = tier if tier in _SEVERITY else RESTRICTED
  return policy[key]


def filter_hits(hits: list[dict[str, Any]], role: str) -> tuple[list[dict[str, Any]], dict[str, int]]:
  """Filter search hits by role. Return (filtered result, breakdown).

  biblio hits have their text dropped and are kept with the reason written in `text_withheld`
  (removing them silently could be read as "that document does not exist").
  """
  out: list[dict[str, Any]] = []
  counts = {"returned": 0, "biblio_only": 0, "withheld": 0}
  for hit in hits:
    meta = hit.get("metadata") or {}
    mode = visibility(meta.get("license_tier"), role)
    if mode == "deny":
      counts["withheld"] += 1
      continue
    if mode == "biblio":
      item = dict(hit)
      item["text"] = None
      item["text_withheld"] = "publisher licence: bibliography only"
      out.append(item)
      counts["biblio_only"] += 1
      continue
    out.append(hit)
    counts["returned"] += 1
  return out, counts
