"""Canonical form of knowledge-node identifiers (node id), and checks and conversions for it.

A single canonical form is defined so that paper IDs are written the same way across ledgers.

  Canonical form: 2018_ExampleJ_Yamada / 10.9999_example-0001

Colons and slashes are not used because they cannot be used in Windows file names; a colon in particular
creates an alternate data stream (a data area hidden in and attached to a file), so the file is no longer
visible as a normal file. Extracted texts, RAG source_id, measurement-ledger doc_id and papers.jsonl
are all brought to this form.

**Do not change an identifier once it is assigned.** Changing an ID breaks, all at once,
the references from measurement-ledger rows and RAG chunks. Information about people that can change
(names, years of enrollment) is kept as attributes in persons.json, not in person IDs.

Two uses:
- Producer side: pass every new ID through to_node_id() (normalize spelling variants at the entrance).
- Reader side: normalize IDs received from outside with to_node_id() before matching.
"""

from __future__ import annotations

import re

_UNSAFE = re.compile(r'[<>:"/|?*\s]+|[\\]+')

_DOI = re.compile(r"^10\.\d{4,9}/\S+$")


def to_node_id(raw: str) -> str:
  """Fold any identifier into the canonical form. Nothing changes if it is already canonical (idempotent).

  Examples:
    2018:ExampleJ_Yamada      -> 2018_ExampleJ_Yamada
    10.9999/example-0001      -> 10.9999_example-0001
    "2025 Yamada"             -> 2025_Yamada
  """
  if not raw:
    return ""
  return _UNSAFE.sub("_", str(raw)).strip("_")


def looks_like_doi(value: str) -> bool:
  """Whether the value is a raw DOI before normalization (contains a slash)."""
  return bool(_DOI.match(str(value or "")))
