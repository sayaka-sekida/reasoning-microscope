"""Combines a search and the follow-up traversal from it into one call.

What happens today: calling `semantic_search_knowledge("Mn segregation EPMA")` returns a passage of a paper.
The passage carries "which paper it came from". To find the specimens from there, you copy
that name and call the next tool. Once you know the specimen, you call yet another tool to see the
measurements. That is 5-6 round trips, copying names by hand. Nobody notices a copying mistake.

recall has Python run these round trips in one call instead.

  1. Run one semantic search
  2. Pick up the names attached to each returned hit (source document, insight or topic, measurement folder)
  3. Look up the neighbors of those names in the ledgers (specimen heat treatment, measurement sessions, authors, cited references)

**Python does not decide how far to traverse.** It stops at a limit, and if threads remain beyond it,
it returns a list of "not traversed yet from here" (frontier). Whether to continue is up to the receiver.
This keeps the division of roles between mechanism and reasoning as it is.

The depth is set by the task type:

  confirm    a confirming question. No expansion (one shot)
  design     design. Expand the neighbors by 1 step
  literature literature survey. Expand by 1 step and **judge exhaustion**

The exhaustion judgment (no new items 2 times in a row) works only for literature. Confirming exhaustion
means running many queries on one subject from different directions. Because that uses many tokens, it is not
applied to every type. Also, **documents already returned are not returned with their text again** (only names and counts are returned).
The last 2 queries that confirm exhaustion are by definition almost entirely already seen, so this is where the most waste occurs.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

from .. import config
from ..measure.store import member_folder_name

MODES: dict[str, dict[str, Any]] = {
  "confirm":    {"depth": 0, "track_saturation": False},
  "design":     {"depth": 1, "track_saturation": False},
  "literature": {"depth": 1, "track_saturation": True},
}
MAX_DEPTH = 2

SATURATION_ROUNDS = 2

_SESSION_TTL_S = 3600.0
_MAX_SESSIONS = 32


class _SessionStore:
  """Holds the already-seen set for each recall session (in-process, volatile)."""

  def __init__(self) -> None:
    self._lock = threading.Lock()
    self._data: dict[str, dict[str, Any]] = {}

  def get(self, session_id: str, now: float) -> dict[str, Any]:
    with self._lock:
      state = self._data.get(session_id)
      if state is None:
        state = {"seen": set(), "empty_rounds": 0, "queries": 0, "touched": now}
        self._data[session_id] = state
      state["touched"] = now
      self._evict(now, keep=session_id)
      return state

  def _evict(self, now: float, keep: str | None = None) -> None:
    stale = [k for k, v in self._data.items()
             if k != keep and now - v["touched"] > _SESSION_TTL_S]
    for k in stale:
      self._data.pop(k, None)
    while len(self._data) > _MAX_SESSIONS:
      oldest = min((k for k in self._data if k != keep),
                   key=lambda k: self._data[k]["touched"], default=None)
      if oldest is None:
        break
      self._data.pop(oldest, None)


_sessions = _SessionStore()


def _node_refs(hit: dict[str, Any]) -> list[str]:
  """Pick up the node IDs reachable from one hit (duplicates are removed by the caller)."""
  meta = hit.get("metadata") or {}
  refs: list[str] = []
  doc_id = meta.get("doc_id")
  if doc_id:
    refs.append(str(doc_id))
  kind = hit.get("kind")
  source_id = hit.get("source_id")
  if source_id:
    if kind == "paper":
      refs.append(str(source_id))
    elif kind == "insight":
      refs.append(f"insight:{source_id}")
    elif kind == "topic":
      refs.append(f"topic:{source_id}")
    elif kind == "measurement":
      refs.append(f"measurement:{source_id}")
  member = meta.get("member_folder")
  if member:
    refs.append(f"person:{member_folder_name(member)}")
  return refs


class Recall:
  """Plumbing that connects semantic search and neighbor expansion. Does not depend on MCP, so it can be tested on its own."""

  def __init__(self, search_fn: Callable[..., list[dict]] | None = None,
               links: Any | None = None) -> None:
    self._search_fn = search_fn
    self._links = links

  def _search(self, query: str, top_k: int, kinds: list[str] | None,
              where_extra: dict | None) -> list[dict]:
    if self._search_fn is not None:
      return self._search_fn(query, top_k=top_k, kinds=kinds, where_extra=where_extra)
    from .rag_store import RagStore

    store = RagStore.instance()
    reason = store.unavailable_reason()
    if reason:
      raise RuntimeError(reason)
    return store.query(query, top_k=top_k, kinds=kinds, where_extra=where_extra)

  def _get_related(self, node_id: str, limit: int) -> dict[str, Any]:
    if self._links is not None:
      return self._links.get_related(node_id, limit=limit)
    from . import knowledge_links

    # the shared instance reads the stores again when a file changes
    return knowledge_links._instance().get_related(node_id, limit=limit)

  def recall(self, query: str, *, mode: str = "confirm", kinds: list[str] | None = None,
             top_k: int | None = None, budget: int = 12, doc_id: str | None = None,
             session_id: str | None = None, seed_nodes: list[str] | None = None,
             now: float | None = None) -> dict[str, Any]:
    """Search, look up the neighbors of the hits in the ledgers, and return everything together.

    Args:
      query: natural-language query.
      mode: confirm (no expansion) / design (1-step expansion) / literature (1-step expansion + exhaustion judgment).
      kinds: filter by RAG kind.
      top_k: maximum number of chunks to return (default config.RAG_TOP_K).
      budget: maximum number of nodes to expand. Any beyond it go to frontier.
      doc_id: restrict the search to a source document.
      session_id: if given, remembers documents already seen, and from the 2nd call on their text is not returned (makes exhaustion checks cheap).
      seed_nodes: the previous frontier. Expanded in addition to the search results.

    Returns:
      hits / expanded / frontier / new_documents / saturated / truncated / degraded.
    """
    if mode not in MODES:
      return {"error": f"unknown mode: {mode!r} (expected one of {sorted(MODES)})"}
    settings = MODES[mode]
    depth = min(settings["depth"], MAX_DEPTH)
    now = time.time() if now is None else now

    from .rag_store import doc_filter

    where_extra = doc_filter(doc_id) if doc_id else None
    try:
      from . import rag_store

      rag_store.reset_insight_skips()
      hits = self._search(query, top_k or config.RAG_TOP_K, kinds, where_extra)
    except RuntimeError as e:
      return {"error": "semantic search unavailable", "reason": str(e)}

    state = _sessions.get(session_id, now) if session_id else None
    seen: set[str] = state["seen"] if state else set()
    before = set(seen)  # only documents of earlier calls are suppressed, not further passages of this call

    out_hits: list[dict[str, Any]] = []
    new_documents = 0
    for hit in hits:
      source_id = str(hit.get("source_id") or "")
      already = source_id in before
      item = {k: hit.get(k) for k in ("kind", "source_id", "score", "metadata")}
      if hit.get("retracted"):
        item["retracted"] = True
        item["retracted_reason"] = hit.get("retracted_reason")
      if already:
        item["text"] = None
        item["suppressed"] = "already returned in this session"
      else:
        item["text"] = hit.get("text")
        if source_id not in seen:
          new_documents += 1  # documents, not passages
        seen.add(source_id)
      out_hits.append(item)

    saturated = False
    if state is not None:
      state["queries"] += 1
      if settings["track_saturation"]:
        state["empty_rounds"] = 0 if new_documents else state["empty_rounds"] + 1
        saturated = state["empty_rounds"] >= SATURATION_ROUNDS

    expanded: dict[str, Any] = {}
    frontier: list[str] = []
    degraded: list[dict[str, str]] = []
    truncated = False
    if depth <= 0 and seed_nodes:
      degraded.append({"source": "seed_nodes", "relations": "",
                       "reason": f"not expanded in this mode (no graph expansion): {list(seed_nodes)}; use mode=\"design\" or \"literature\""})
    if depth > 0:
      wanted: list[str] = []
      for node in (seed_nodes or []):
        if node not in wanted:
          wanted.append(node)
      for hit in hits:
        for ref in _node_refs(hit):
          if ref not in wanted:
            wanted.append(ref)
      for node in wanted[:budget]:
        result = self._get_related(node, limit=max(1, budget))
        if result.get("error") and node in (seed_nodes or []):
          entry = {"source": f"seed node {node}", "relations": "", "reason": str(result["error"])}
          if entry not in degraded:
            degraded.append(entry)
        related = result.get("related") or {}
        if related:
          expanded[node] = related
        for entry in result.get("degraded") or []:
          if entry not in degraded:
            degraded.append(entry)
      if len(wanted) > budget:
        truncated = True
        frontier = wanted[budget:]
    from . import rag_store

    for entry in rag_store.insight_degraded():
      if entry not in degraded:
        degraded.append(entry)

    return {
      "query": query,
      "mode": mode,
      "hits": out_hits,
      "expanded": expanded,
      "frontier": frontier,
      "new_documents": new_documents,
      "saturated": saturated,
      "truncated": truncated,
      "degraded": degraded,
    }


_default: Recall | None = None


def _instance() -> Recall:
  global _default
  if _default is None:
    _default = Recall()
  return _default


def recall(query: str, **kwargs: Any) -> dict[str, Any]:
  """recall with the default store (the entry point used from MCP)."""
  return _instance().recall(query, **kwargs)


