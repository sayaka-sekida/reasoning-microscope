"""
Supplies domain knowledge to the LLM (external knowledge = literature-based Markdown, internal knowledge = experiment insights).

Returns curated Markdown (config.KNOWLEDGE_MD_DIR); if no matching topic exists,
searches every kind in the index (papers, reports, topics, insights, figures, measurements) with RAG semantic search. Experiment insights (ExperimentInsights) are
bundled through the same entry point.
"""

from __future__ import annotations

import logging
import re
from typing import Any

import yaml

from .. import config
from .experiment_insights import ExperimentInsights

logger = logging.getLogger(__name__)

_FRONTMATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.DOTALL)

def split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
  """Split a topic md into its frontmatter and body.

  If there is no frontmatter, return ({}, full text) (so that topics written before frontmatter was introduced still work).
  If the YAML is broken, still return the body (so that a defect in one file does not bring everything down).
  """
  m = _FRONTMATTER.match(text)
  if not m:
    return ({}, text)
  try:
    meta = yaml.safe_load(m.group(1)) or {}
  except yaml.YAMLError as e:
    logger.warning("Invalid topic frontmatter, ignoring: %s", e)
    return ({}, m.group(2))
  return (meta if isinstance(meta, dict) else {}, m.group(2))


def frontmatter_error(text: str) -> str | None:
  """Why the YAML header of a topic cannot be read (None when there is none or it is valid)."""
  m = _FRONTMATTER.match(text)
  if not m:
    return None
  try:
    meta = yaml.safe_load(m.group(1))
  except yaml.YAMLError as e:
    mark = getattr(e, "problem_mark", None)
    where = f" (header line {mark.line + 1}, column {mark.column + 1})" if mark else ""
    return f"invalid YAML: {getattr(e, 'problem', None) or str(e).splitlines()[0]}{where}"
  return None if meta is None or isinstance(meta, dict) else "the header is not a mapping"


def topic_body(topic: str) -> str:
  """Return the topic body (the part without the frontmatter). An empty string if it does not exist.

  Only a name in list_topics() is opened, as written there: a name in other case or with a path
  (such as "../") is not a topic.
  """
  if topic not in list_topics():
    return ""
  path = config.KNOWLEDGE_MD_DIR / f"{topic}.md"
  try:
    _, body = split_frontmatter(path.read_text(encoding="utf-8"))
  except OSError:
    return ""
  return body


def topic_exists(name: str) -> bool:
  """Whether the name is a topic, written exactly as in list_topics()."""
  return bool(name) and name in list_topics()


def list_topics() -> list[str]:
  """Return the list of available domain knowledge topics (stems of the Markdown file names)."""
  md_dir = config.KNOWLEDGE_MD_DIR
  if not md_dir.exists():
    return []
  return sorted(p.stem for p in md_dir.glob("*.md"))


def get_domain_knowledge(
  topic: str = "",
  insights: ExperimentInsights | None = None,
  include_insights: bool = True,
  semantic: bool = True,
) -> str:
  """Return the domain knowledge for the given topic (external knowledge Markdown + internal knowledge experiment insights).

  If topic is not given, return the list of topics. If topic matches a curated Markdown name,
  return its body; otherwise (treating it as a free-text query) return excerpts from a RAG semantic search
  across every kind in the index. With include_insights=True,
  related experiment insights (finding) are appended as well. semantic=False disables semantic search.
  """
  parts: list[str] = []
  topic = (topic or "").strip()
  if topic[:6].lower() == "topic:":
    topic = topic[6:].strip()  # also accept the node form topic:<name>

  if not topic:
    topics = list_topics()
    if topics:
      parts.append("Available topics: " + ", ".join(topics))
    else:
      parts.append(f"No domain knowledge topics found in {config.KNOWLEDGE_MD_DIR}.")
  else:
    if topic_exists(topic):
      parts.append(topic_body(topic))
    else:
      available = ", ".join(list_topics()) or "(none)"
      hits = _semantic_section(topic) if semantic else ""
      if hits:
        parts.append(f"There is no topic named '{topic}' (available: {available}). "
                     "The text below is not a topic: it is the result of a semantic search with "
                     f"'{topic}' as the query.\n")
        parts.append(hits)
      else:
        msg = f"Topic '{topic}' not found in {config.KNOWLEDGE_MD_DIR}. Available: {available}"
        reason = _index_reason() if semantic else None
        if reason:
          msg += f" (no semantic search was run instead: {reason})"
        parts.append(msg)

  if include_insights:
    store = insights or ExperimentInsights()
    if not store.path.exists():
      parts.append(f"\n(No experiment insights are appended: file not found: {store.path})")
    findings = store.search(kind="finding", limit=10)
    if store.skipped_lines:
      parts.append(f"\n(Skipped lines of {store.path.name} that could not be read: {store.skipped_lines})")
    if findings:
      lines = ["", "## Accumulated experiment insights"]
      for rec in findings:
        lines.append(f"- {rec.get('finding', '')}")
      parts.append("\n".join(lines))

  return "\n".join(parts)


def _index_reason() -> str | None:
  """Why the search index cannot be used (None when it can)."""
  try:
    from .rag_store import RagStore

    return RagStore.instance().unavailable_reason()
  except Exception as e:
    return str(e)


def _semantic_section(query: str) -> str:
  """Search all kinds of passages with RAG semantic search and format the result as Markdown excerpts.

  Returns an empty string when the dependencies are not installed, the index is not built, or there are no hits.
  """
  try:
    from .rag_store import RagStore

    store = RagStore.instance()
    if not store.is_available():
      return ""
    hits = store.query(query, top_k=config.RAG_TOP_K)
  except Exception:
    return ""

  if not hits:
    return ""

  lines = [f"## Semantic search results for: {query}", ""]
  for h in hits:
    src = h.get("source_id", "")
    lines.append(f"### [{h.get('kind')}] {src} (score {h.get('score')})")
    if h.get("retracted"):
      lines.append(f"(retracted: {h.get('retracted_reason') or 'no reason given'})")
    lines.append(h.get("text", "").strip())
    lines.append("")
  return "\n".join(lines)
