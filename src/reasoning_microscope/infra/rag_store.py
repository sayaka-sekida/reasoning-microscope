"""
Local RAG (semantic search) store, read only.

Searches a ChromaDB collection (persisted in `config.CHROMA_DIR`) with a local embedding model
(`config.EMBEDDING_MODEL` = multilingual e5). The collection is built outside this release; it holds chunks
of these kinds, each with its source (kind / source_id) in the metadata:

- "paper"       : full text of the documents
- "report"      : full text of reports written by the agent or the laboratory
- "insight"     : experiment insights
- "topic"       : domain-knowledge topics (the body of `config.KNOWLEDGE_MD_DIR/*.md`)
- "figure"      : figure captions (metadata["image_path"] refers to the cropped image)
- "measurement" : one measurement session written as text (instrument conditions and features in physical units)

Even without chromadb / sentence-transformers the import itself succeeds, and an explicit error is returned
only on use. e5 models expect a "query:" prefix on search input; it is added internally.
"""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Any

from .. import config

logger = logging.getLogger(__name__)

_COLLECTION_NAME = "domain_knowledge"
_TEXT_PAGE = 5000


class _E5EmbeddingFunction:
  """Wraps a sentence-transformers e5 model as a chromadb embedding function.

  When documents were indexed, "passage: " was put in front of each text for embedding (the stored text has no prefix).
  "query: " is put in front of search queries through a separate path.
  """

  def __init__(self, model_name: str) -> None:
    from sentence_transformers import SentenceTransformer

    self._model = SentenceTransformer(model_name)
    self._model_name = model_name

  def embed_query(self, text: str) -> list[float]:
    vec = self._model.encode([f"query: {text}"], normalize_embeddings=True)
    return vec[0].tolist()

  def name(self) -> str:
    return f"e5::{self._model_name}"


class _CrossEncoderReranker:
  """Thin wrapper that re-scores (query, doc) pairs with a sentence-transformers CrossEncoder.

  Vector search embeds query and doc separately and measures their distance, whereas a CrossEncoder
  passes both through one model together and scores the relevance directly, so it is more accurate (and heavier).
  It acts only at search time and does not affect the index.
  """

  def __init__(self, model_name: str) -> None:
    from sentence_transformers import CrossEncoder

    self._model = CrossEncoder(model_name)
    self._model_name = model_name

  def rerank(self, query: str, docs: list[str]) -> list[float]:
    """Return the relevance score of each doc to the query (higher is more relevant)."""
    if not docs:
      return []
    pairs = [[query, d] for d in docs]
    scores = self._model.predict(pairs)
    return [float(s) for s in scores]


def doc_filter(doc_id: str) -> dict:
  """Chroma filter for the chunks of one source document. Accepts a kind prefix such as "paper:".

  Document chunks carry the document id in source_id; figure and measurement chunks carry it in doc_id.
  The id is matched as given and in its canonical form (node_id.to_node_id), as get_related and describe_node do.
  """
  from .node_id import to_node_id

  did = doc_id.strip()
  prefix, _, rest = did.partition(":")
  if rest and prefix.lower() in ("paper", "report", "topic", "insight", "figure", "measurement"):
    did = rest.strip()
  ids = {did, to_node_id(did)} - {""}
  # the index may hold the id as written in papers.jsonl: add every listed id with the same canonical form
  key = to_node_id(did).lower()
  if key and config.PAPERS_META_FILE.exists():
    try:
      for line in config.PAPERS_META_FILE.read_text(encoding="utf-8").splitlines():
        try:
          raw = str(json.loads(line).get("id") or "")
        except (ValueError, AttributeError):
          continue
        if raw and to_node_id(raw).lower() == key:
          ids |= {raw, to_node_id(raw)}
    except OSError:
      pass
  return {"$or": [{"source_id": {"$in": sorted(ids)}}, {"doc_id": {"$in": sorted(ids)}}]}


class RagStore:
  """Semantic search store based on ChromaDB (an in-process singleton is recommended)."""

  _instance: "RagStore | None" = None
  _instance_lock = threading.Lock()

  def __init__(
    self,
    persist_dir: Path | None = None,
    model_name: str | None = None,
    collection_name: str | None = None,
  ) -> None:
    self.persist_dir = Path(persist_dir) if persist_dir else config.CHROMA_DIR
    self.model_name = model_name or config.EMBEDDING_MODEL
    self.collection_name = collection_name or _COLLECTION_NAME
    self._lock = threading.Lock()
    self._client = None
    self._collection = None
    self._embedder: _E5EmbeddingFunction | None = None
    self._reranker: _CrossEncoderReranker | None = None
    self._reranker_tried = False

  @classmethod
  def instance(cls) -> "RagStore":
    """Return the shared instance (avoids loading the embedding model more than once)."""
    if cls._instance is None:
      with cls._instance_lock:
        if cls._instance is None:
          cls._instance = cls()
    return cls._instance

  def _ensure(self) -> None:
    """Lazily initialize the chromadb client, collection and embedding function.

    Raises RuntimeError if the dependencies are not installed (the caller can then disable only semantic search).
    """
    if self._collection is not None:
      return
    with self._lock:
      if self._collection is not None:
        return
      try:
        import chromadb
        from chromadb.config import Settings
      except ImportError as e:
        raise RuntimeError(
          "chromadb is not installed; semantic search is unavailable. "
          "Install with: pip install chromadb sentence-transformers"
        ) from e

      if not self.persist_dir.exists():
        raise RuntimeError(f"search index not found: {self.persist_dir} (see the README for the database layout)")
      self._embedder = _E5EmbeddingFunction(self.model_name)
      self._client = chromadb.PersistentClient(
        path=str(self.persist_dir),
        settings=Settings(anonymized_telemetry=False, allow_reset=False),
      )
      try:
        self._collection = self._client.get_collection(name=self.collection_name)
      except Exception as e:
        raise RuntimeError(f"search index {self.persist_dir} has no collection {self.collection_name!r}") from e

  def is_available(self) -> bool:
    """Return whether semantic search is available (dependencies installed, index found). Raises no exception."""
    return self.unavailable_reason() is None

  def unavailable_reason(self) -> str | None:
    """Why semantic search is unavailable (missing package or missing index), or None if it is available."""
    try:
      self._ensure()
      return None
    except Exception as e:
      logger.info("RAG store unavailable: %s", e)
      return str(e)

  def _ensure_reranker(self) -> _CrossEncoderReranker | None:
    """Lazily load the reranker. None if not installed or if loading fails (= reranking disabled).

    Loading is tried only once; after a failure, None is returned quietly from then on (degradation).
    """
    if self._reranker is not None or self._reranker_tried:
      return self._reranker
    with self._lock:
      if self._reranker is not None or self._reranker_tried:
        return self._reranker
      self._reranker_tried = True
      try:
        self._reranker = _CrossEncoderReranker(config.RERANK_MODEL)
      except Exception as e:
        logger.info("Reranker unavailable, falling back to vector search: %s", e)
        self._reranker = None
    return self._reranker


  def query(
    self,
    text: str,
    top_k: int | None = None,
    kinds: list[str] | None = None,
    rerank: bool | None = None,
    where_extra: dict[str, Any] | None = None,
  ) -> list[dict[str, Any]]:
    """Run a semantic search and return the top chunks.

    Args:
      text: search query (natural language).
      top_k: maximum number of chunks to return (default config.RAG_TOP_K).
      kinds: restrict the kind with "paper" / "report" / "topic" / "insight" / "figure" / "measurement" (None for all kinds).
      rerank: whether to re-score with the CrossEncoder (None follows config.RAG_RERANK).
        If the reranker is unavailable, the vector-search results are returned as they are (degradation).
      where_extra: additional metadata filter (Chroma where syntax). Combined with kinds by AND.
        e.g. restrict to class "x" only: {"doc_class": "x"},
        exclude class "x": {"doc_class": {"$nin": ["x"]}}
        (for example, to keep some documents out of a search. However, how $nin treats chunks without doc_class
        depends on the Chroma version, so exclusion is more reliably ensured with a positive filter).

    Returns:
      a list of {text, kind, source_id, score, metadata}.
      With the reranker, score = reranker score (higher is more relevant);
      without it, score = vector similarity (0-1). The original vector similarity is
      kept in metadata["vector_score"].
    """
    self._ensure()
    n = top_k or config.RAG_TOP_K
    use_rerank = config.RAG_RERANK if rerank is None else rerank

    reranker = self._ensure_reranker() if use_rerank else None
    n_fetch = max(n, config.RAG_RERANK_CANDIDATES) if reranker is not None else n

    where = self._build_where(kinds, where_extra)

    qvec = self._embedder.embed_query(text)
    with self._lock:
      res = self._collection.query(
        query_embeddings=[qvec],
        n_results=n_fetch,
        where=where,
        include=["documents", "metadatas", "distances"],
      )

    docs = (res.get("documents") or [[]])[0]
    metas = (res.get("metadatas") or [[]])[0]
    dists = (res.get("distances") or [[]])[0]
    vec_scores = [round(1.0 - float(d), 4) for d in dists]

    if reranker is not None and docs:
      try:
        rerank_scores = reranker.rerank(text, list(docs))
      except Exception as e:
        logger.info("Reranker failed at query-time, falling back to vector scores: %s", e)
        rerank_scores = None
    else:
      rerank_scores = None

    items = []
    for i, (doc, meta, vs) in enumerate(zip(docs, metas, vec_scores)):
      meta_out = dict(meta) if isinstance(meta, dict) else {}
      meta_out["vector_score"] = vs
      score = round(float(rerank_scores[i]), 4) if rerank_scores is not None else vs
      items.append({
        "text": doc,
        "kind": meta_out.get("kind"),
        "source_id": meta_out.get("source_id"),
        "score": score,
        "metadata": meta_out,
      })

    if rerank_scores is not None:
      items.sort(key=lambda x: x["score"], reverse=True)
    _mark_retracted(items)
    return items[:n]

  @staticmethod
  def _build_where(kinds: list[str] | None, where_extra: dict[str, Any] | None) -> dict[str, Any] | None:
    """Combine the kinds and the additional filter into Chroma where syntax."""
    clauses: list[dict[str, Any]] = []
    if kinds:
      clauses.append({"kind": {"$in": list(kinds)}} if len(kinds) > 1 else {"kind": kinds[0]})
    if where_extra:
      clauses.append(where_extra)
    return clauses[0] if len(clauses) == 1 else ({"$and": clauses} if clauses else None)

  def text_search(
    self,
    terms: list[str],
    kinds: list[str] | None = None,
    where_extra: dict[str, Any] | None = None,
    max_sources: int = 20,
    samples_per_term: int = 3,
  ) -> list[dict[str, Any]]:
    """Count all chunks whose text contains the terms verbatim, without using vectors.

    Semantic search (query) returns only the neighbors of the question's vector, so if the neighborhood is filled by another kind,
    it does not reach knowledge that is in the index. For example, prior reports that are plentiful in English passages
    may return not even 1 hit for a question in Japanese. Counting by term match
    measures how much semantic search misses. Latin letters are looked up in 3 forms (as given, lowercase, capitalized)
    and combined, absorbing differences in case.

    Returns:
      a list of {term, n_chunks, n_sources, by_kind, sources, samples} per term.
      sources are max_sources items in descending order of passage count ({source_id, n_chunks, title, license_tier}),
      samples are up to samples_per_term items, one passage each from the top sources (same form as query).
    """
    self._ensure()
    where = self._build_where(kinds, where_extra)
    out: list[dict[str, Any]] = []
    for raw in terms:
      term = str(raw).strip()
      if not term:
        continue
      variants = list(dict.fromkeys([term, term.lower(), term[:1].upper() + term[1:].lower()]))
      metas: dict[str, dict[str, Any]] = {}
      for v in variants:
        offset = 0
        while True:
          with self._lock:
            got = self._collection.get(where=where, where_document={"$contains": v},
                                       include=["metadatas"], limit=_TEXT_PAGE, offset=offset)
          ids = list(got.get("ids") or [])
          for cid, m in zip(ids, got.get("metadatas") or []):
            metas[cid] = dict(m or {})
          if len(ids) < _TEXT_PAGE:
            break
          offset += _TEXT_PAGE
      by_source: dict[str, list[str]] = {}
      by_kind: dict[str, int] = {}
      for cid, m in metas.items():
        by_source.setdefault(str(m.get("source_id") or "?"), []).append(cid)
        k = str(m.get("kind") or "?")
        by_kind[k] = by_kind.get(k, 0) + 1
      ranked = sorted(by_source.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:max_sources]
      sources = []
      for sid, cids in ranked:
        m = metas[cids[0]]
        sources.append({"source_id": sid, "n_chunks": len(cids), "title": m.get("title"),
                        "license_tier": m.get("license_tier")})
      sample_ids = [sorted(cids)[0] for _, cids in ranked[:samples_per_term]]
      samples: list[dict[str, Any]] = []
      if sample_ids:
        with self._lock:
          got = self._collection.get(ids=sample_ids, include=["documents", "metadatas"])
        for doc, m in zip(got.get("documents") or [], got.get("metadatas") or []):
          meta_out = dict(m or {})
          samples.append({"text": doc, "kind": meta_out.get("kind"),
                          "source_id": meta_out.get("source_id"), "metadata": meta_out})
        _mark_retracted(samples)
      out.append({"term": term, "n_chunks": len(metas), "n_sources": len(by_source),
                  "by_kind": by_kind, "sources": sources, "samples": samples})
    return out


_insight_skips: set[int] = set()


def reset_insight_skips() -> None:
  """Forget the unreadable insight lines seen by earlier searches (call before a search)."""
  _insight_skips.clear()


def insight_degraded() -> list[dict[str, str]]:
  """degraded entries for the insight lines that the searches since the last reset could not read."""
  if not _insight_skips:
    return []
  return [{"source": "experiment_insights.jsonl", "relations": "retracted",
           "reason": f"skipped lines that are not JSON objects: {sorted(_insight_skips)} (the other lines were read)"}]


def _mark_retracted(items: list[dict[str, Any]]) -> None:
  """Mark insight chunks whose record was retracted (the index is not rebuilt when a retraction is added)."""
  if not any(it.get("kind") == "insight" for it in items):
    return
  from .experiment_insights import ExperimentInsights

  insights = ExperimentInsights()
  retracted = insights.retractions()
  _insight_skips.update(insights.skipped_lines)
  for it in items:
    sid = str(it.get("source_id") or "")
    if it.get("kind") == "insight" and sid in retracted:
      it["retracted"] = True
      it["retracted_reason"] = retracted[sid]
