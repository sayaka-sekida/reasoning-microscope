"""
lab-automation MCP server (release version).

Exposes, as FastMCP tools, the tools that look up the knowledge base (literature, papers, practical knowledge notes, experiment insights, and the knowledge graph that connects them),
the experiment database and the closed-loop experiment ledger.
**The tools only read a database that already exists**: the code that builds the knowledge base (importing
documents and measurements, extracting figures and features, linking specimens, indexing) and the tools that
analyse measurement files or write to the knowledge base are not part of this release. examples/ holds a small
database built from synthetic data, for trying the tools.

The tool descriptions (docstrings) keep what was given to the agent in the paper's runs, translated into English
(only sentences touching on the development history or on numbers from the local data were removed).
The 2 tools for the closed-loop experiment ledger read the ledger Excel file directly, as in the paper's runs (ledger_reader.py).

To start: python -m reasoning_microscope.core.mcp_server (starts HTTP on 127.0.0.1:8000)
"""

from __future__ import annotations

import json
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from .. import config
from . import ledger_reader
from ..infra import license_tier
from ..infra.domain_knowledge import get_domain_knowledge, list_topics
from ..infra.experiment_insights import ExperimentInsights
from ..research import literature_sources, measure_search

KNOWN_KINDS = ("paper", "report", "topic", "insight", "figure", "measurement")
# The server answers only this PC, so every disclosure tier is returned (see infra/license_tier.py)
LOCAL_ROLE = "full"


def _list_collected(limit: int) -> list[dict[str, Any]]:
  """Return up to limit paper records of the knowledge base (papers.jsonl), last written first."""
  if not config.PAPERS_META_FILE.exists():
    return [{"error": f"document list not found: {config.PAPERS_META_FILE} (see the README for the database layout)"}]
  rows: list[dict] = []
  skipped: list[int] = []
  with config.PAPERS_META_FILE.open(encoding="utf-8") as f:
    for number, line in enumerate(f, 1):
      line = line.strip()
      if line:
        try:
          rec = json.loads(line)
        except json.JSONDecodeError:
          rec = None
        if isinstance(rec, dict):
          rows.append(rec)
        else:
          skipped.append(number)
  out = rows[-limit:][::-1] if limit > 0 else []
  if skipped:
    out.append({"degraded": [{"source": "papers.jsonl", "relations": "",
                              "reason": f"skipped lines that are not JSON objects: {skipped} (the other lines were read)"}]})
  return out


def build_mcp_app():
  """Return a FastMCP ASGI app with the tools that look up the knowledge base, the experiment database and the closed-loop experiment ledger."""
  mcp = FastMCP(
    "lab-automation",
    host=config.MCP_HOST,
    port=config.LAB_MCP_PORT,
    stateless_http=True,
    transport_security=TransportSecuritySettings(
      enable_dns_rebinding_protection=True,
      allowed_hosts=config.MCP_ALLOWED_HOSTS,
      allowed_origins=config.MCP_ALLOWED_ORIGINS,
    ),
  )


  @mcp.tool()
  def get_experiment_results(exp_id: str) -> dict[str, Any]:
    """Return the measurement results of a single experiment in structured form.

    Args:
      exp_id: ExpID in the experiment ledger (obtained with query_experiments()).

    Returns:
      A dict containing ExperimentID, ExpDate, SampleName, SampleID and the property values under Results
      (NotchDepth, Temperature-1, time-1, AbsorptionEnergy, BendingStrength, RetainedAusteniteFraction, FWHM,
      ResidualStress). {"error": ...} if the ExpID is not in the ledger.
    """
    return ledger_reader.get_experiment_results(exp_id)


  @mcp.tool()
  def query_experiments(filters: dict | None = None) -> list[dict[str, Any]]:
    """Query across the experiments of the ledger and return a list of conditions x results.

    Args:
      filters: machine-readable filter dict (optional). Supported keys:
        - exp_ids                           : list of ExpIDs, e.g. [1, 2, 3]
        - exp_id_min / exp_id_max           : range of ExpID
        - temperature_min / temperature_max : range of Temperature-1(degC)
        - time_min / time_max               : range of time-1(s)
        - sample_name                       : exact match of the specimen name
        - sort_by                           : name of the column to sort by
        - descending                        : True for descending order (default False)
        - limit                             : upper limit of the number returned
        An unknown key is an error, so that a mistyped filter is not silently ignored.

    Returns:
      A list of dicts, one per experiment, with the ledger columns: ExpID, ExpDate, SampleDate, SampleNo,
      SampleName, NotchDepth(um), Temperature-1(degC), time-1(s), AbsorptionEnergy(J/cm^2), BendingStrength(MPa),
      RetainedAusteniteFraction(percent), FWHM(degree), ResidualStress(MPa).

    Usage:
      For trend analysis, e.g. sort by AbsorptionEnergy(J/cm^2) in descending order and look at the top.
    """
    return ledger_reader.query_experiments(filters)


  @mcp.tool()
  def search_papers(
    query: str,
    sources: str = "sciencedirect",
    max_results: int = 20,
  ) -> dict[str, Any]:
    """Search papers by keyword and return a list of metadata (nothing is saved).

    An immediate search for checking candidates interactively. It does not add them to the knowledge base.

    When to use: after the organization's own assets (semantic_search_knowledge, list_collected_papers)
      are exhausted, to fetch external prior work, counterexamples and DOIs.

    Args:
      query: search keywords. Write in English (e.g. "retained austenite toughness").
      sources: comma-separated sources. Default "sciencedirect".
        "sciencedirect" (Elsevier journals; bibliography and abstracts; API key required) /
        "scopus" (broad discovery across metals; bibliography only, no full text; API key required) /
        "zotero" (local library; only while the app is running).
        Literature services added by the user (environment variable LITERATURE_SOURCES) can also be given by name.
        If an unknown name is passed, errors returns the list of usable names.
      max_results: maximum number to fetch from each source.

    Returns:
      count: number fetched, papers: list of metadata (title/authors/abstract/url, etc.).
    """
    src_list = [s.strip() for s in sources.split(",") if s.strip()]
    papers: list[dict] = []
    errors: list[str] = []
    registry = literature_sources.sources(errors)
    for src in src_list:
      source = registry.get(src)
      if source is None:
        errors.append(f"unknown source: {src} (available: {', '.join(sorted(registry))})")
        continue
      try:
        papers.extend(p.to_dict() for p in source.search(query, max_results))
      except Exception as e:
        errors.append(f"{src}: {e}")
    return {"count": len(papers), "papers": papers, "errors": errors}

  @mcp.tool()
  def list_collected_papers(limit: int = 50) -> list[dict[str, Any]]:
    """Return the list of metadata of papers already collected in the knowledge base (the last lines of papers.jsonl first).

    When to use: before going to an external search, to check "do we already have literature on this subject".
    Next step: if you find what you are looking for, go down to the full text with semantic_search_knowledge(doc_id=...) /
      if not, go outside with search_papers.

    Args:
      limit: maximum number to return.
    """
    return _list_collected(limit)

  @mcp.tool()
  def search_measurements(
    technique: str | None = None,
    instrument: str | None = None,
    member_folder: str | None = None,
    element: str | None = None,
    session_key: str | None = None,
    limit: int = 20,
    with_features: bool = True,
    poolable_only: bool = False,
  ) -> dict[str, Any]:
    """Look up the feature ledger of measured data, filtered by attributes.

    To search in natural language, use semantic_search_knowledge(kinds=["measurement"]). This tool is for
    mechanical filtering such as "only EPMA maps containing Mn on instrument iHP200F", and returns as values the
    acquisition conditions (accelerating voltage, probe current, pixel size, field of view) and features of the matching measurements.
    If preview_path is present, open the image with Read to check it visually.

    Each feature carries poolable (safe / caution / unsafe). **Mixing data whose measurement conditions (pixel size, field of view)
    differ by orders of magnitude and discussing the distribution means looking at the measurement conditions, not the microstructure**, so
    when aggregating across conditions use only the safe ones.

    When to use: when the instrument, element and member are fixed and you need the measured values themselves.
      When starting from natural language, semantic_search_knowledge(kinds=["measurement"]) comes first.
    Next step: pass the hit's doc_id to semantic_search_knowledge(doc_id=...) to go down to the text and figures of the source paper /
      check whether the acquisition conditions are reasonable against the distribution of actual use with get_instrument_conditions.

    Args:
      technique: technique ("EPMA" / "EPMA_QNT" / "SEM" / "EDS" / "EBSD" / ...; get_instrument_conditions lists those in the ledger).
      instrument: instrument identifier ("7001F" / "iHP200F" / "EPMA-B"; as written in the measurement ledger; "SEM-X" in the example data).
      member_folder: member folder, given in full (`groupX/member_y`) or by its last part (`member_y`, the key of a `person:` node).
      element: element symbol ("Mn", etc.). Restricts to measurements whose elements list contains it.
      session_key: a measurement session (the source_id of a measurement hit of semantic_search_knowledge).
      limit: upper limit of the number of measurements returned.
      with_features: True to fold the features (name, channel, value, unit, caveat) into each measurement.
      poolable_only: True to return only features usable across conditions (poolable is safe).
        Use when aggregating measurements from different instruments or fields of view together.

    Returns:
      count / measurements (ledger rows + features, poolable on each feature) / note.
    """
    try:
      return measure_search.search(
        technique=technique, instrument=instrument, member_folder=member_folder,
        element=element, session_key=session_key, limit=limit, with_features=with_features,
        poolable_only=poolable_only)
    except Exception as e:
      return {"error": str(e)}

  @mcp.tool()
  def get_instrument_conditions(
    instrument: str | None = None,
    technique: str | None = None,
    top: int = 8,
  ) -> dict[str, Any]:
    """Aggregate from the ledger, per instrument, "the measurement conditions actually used" and return them.

    **When deciding measurement conditions, first look up the values actually used with this tool, not nominal specs or memory.**
    Then cross-check them with the experimental-method chapters of the papers (semantic_search_knowledge(kinds=["paper"])).
    Instrument-specific practical constraints are in the domain-knowledge topics (list_knowledge_topics).

    When to use: when deciding measurement conditions (accelerating voltage, current, magnification, dwell) or checking whether they are reasonable.
    Next step: to see where a value comes from, look up the measurements with search_measurements / confirm instrument-specific
      practical constraints with the instrument topic of get_domain_knowledge_tool.

    Args:
      instrument: instrument identifier ("iHP200F" / "7001F", etc.). None for a count table of instrument x technique.
      technique: filter by technique ("EPMA" / "SEM" / "EDS", etc.).
      top: number of top values returned for each condition.

    Returns:
      With instrument given, the frequency distributions of accel_kv / probe_current_na / mag / dwell_s per technique
      (most frequent first). Without it, a count table of instrument x technique.
      When there are 0 matches, note adds that "not in the ledger does not mean not used".
    """
    try:
      return measure_search.instrument_conditions(
        instrument=instrument, technique=technique, top=top)
    except Exception as e:
      return {"error": str(e)}


  insights = ExperimentInsights()


  @mcp.tool()
  def get_domain_knowledge_tool(topic: str = "") -> str:
    """Return domain knowledge (literature-based Markdown + accumulated experiment insights).

    When to use: when you want to "check the source of truth", such as the practical constraints of an instrument or the assumptions about a material system.
      Before work that touches the ledgers or instruments, list_knowledge_topics -> reading the related topics in full is the default procedure.
    Next step: if actual records contradict what a topic says, go to the primary data with search_measurements and
      semantic_search_knowledge(kinds=["paper"]), and report the contradiction (this server only reads the topics).

    Args:
      topic: topic name (the list of topics if not given). A name that is not a topic is used as a
        semantic-search query, and the result says so.
    """
    return get_domain_knowledge(topic, insights=insights)

  @mcp.tool()
  def list_knowledge_topics() -> dict[str, Any]:
    """Return the list of available domain knowledge topics (the Markdown files in input/topics/).

    Returns:
      topics (names to pass to get_domain_knowledge_tool) / note (only when there are none).
    """
    topics = list_topics()
    out: dict[str, Any] = {"topics": topics}
    if not topics:
      out["note"] = (f"no topics: there are no Markdown files in {config.KNOWLEDGE_MD_DIR}"
                     if config.KNOWLEDGE_MD_DIR.exists() else f"no topics: folder not found: {config.KNOWLEDGE_MD_DIR}")
    return out

  @mcp.tool()
  def recall(
    query: str,
    mode: str = "confirm",
    kinds: list[str] | None = None,
    top_k: int | None = None,
    budget: int = 12,
    doc_id: str | None = None,
    session_id: str | None = None,
    seed_nodes: list[str] | None = None,
  ) -> dict[str, Any]:
    """Search, then also look up the neighbors of the hits (specimens, measurements, authors, cited references), and return everything in one call.

    When to use: when you start from a subject such as "Mn segregation EPMA" and want to see the related items
      together. With a single semantic search, you would go back and forth 5-6 times, from the returned passage to the specimen
      and from the specimen to the measurements, copying names by hand. This combines that into one call.
    Next step: pass frontier (threads not yet followed) to seed_nodes to keep pulling /
      go down to the content of individual nodes with describe_node, and to measured values with search_measurements.

    Set the depth by the task: confirm for a single check, design for planning, literature for a survey.
    **The mechanism does not decide how far to traverse.** It stops at budget and shows what lies beyond in frontier, so
    whether to continue is for the receiver to judge.

    Args:
      query: natural-language query.
      mode: "confirm" (one shot, no expansion) / "design" (expand the neighbors by 1 step) /
        "literature" (1-step expansion + exhaustion judgment).
      kinds: filter by RAG kind (paper / report / topic / insight / figure / measurement).
      top_k: maximum number of chunks returned.
      budget: maximum number of nodes to expand. Any beyond it go to frontier.
      doc_id: restrict the search to a source document.
      session_id: if given, remembers documents already seen, and from the 2nd call on returns only their names, not their text.
        This lowers the cost of running a literature survey "until exhausted".
      seed_nodes: the previous frontier. Expanded in addition to the search results.

    Returns:
      hits (already-seen ones with text=None and suppressed) / expanded (node -> neighbors) /
      frontier (not expanded) / new_documents (number of new ones this time) / saturated (0 new items 2 times in a row;
      can be true only for literature) / truncated / degraded.
    """
    unknown = sorted(set(kinds or []) - set(KNOWN_KINDS))
    if unknown:
      return {"error": f"unknown kinds: {unknown}", "supported": list(KNOWN_KINDS)}
    try:
      from ..infra import recall as recall_mod

      out = recall_mod.recall(
        query, mode=mode, kinds=kinds, top_k=top_k, budget=budget,
        doc_id=doc_id, session_id=session_id, seed_nodes=seed_nodes)
      if isinstance(out.get("hits"), list):
        out["hits"], counts = license_tier.filter_hits(
          out["hits"], LOCAL_ROLE)
        out["withheld_by_licence"] = counts["withheld"]
      return out
    except Exception as e:
      return {"error": str(e)}

  @mcp.tool()
  def search_specimens(
    composition: str | None = None,
    treatment_kind: str | None = None,
    temperature_c_range: list[float] | None = None,
    doc_id: str | None = None,
    name: str | None = None,
    status: str | None = None,
    limit: int = 20,
  ) -> dict[str, Any]:
    """Filter the organization's specimen ledger by composition and heat-treatment conditions.

    When to use: when you want to start from the way a materials scientist frames a question, such as "have there been
      specimens of Fe-0.2C-3Mn annealed at 725 °C". It is the entry point for finding, in the ledger rather than from memory,
      the past specimens closest to the conditions being designed now.
    Next step: pass the specimen_id you found to get_related to widen out to measurements, source papers and authors /
      go down to the heat-treatment sequence and the section numbers of the source with describe_node.

    Args:
      composition: substring contained in the composition string (e.g. "3Mn"). Case-insensitive.
      treatment_kind: substring contained in the heat-treatment kind (e.g. "anneal", "homogeni", "isothermal"), matched against the text written in the specimen ledger, ignoring case.
      temperature_c_range: [lower, upper] (°C). Returns specimens with any heat-treatment step within this range.
      doc_id: filter by source paper (with or without the "paper:" prefix).
      name: substring contained in the specimen name.
      status: confirmation state in the ledger ("suggested" = as extracted / "confirmed" = checked by a person /
        "rejected" = rejected by a person).
      limit: maximum number to return.

    Returns:
      count (total after filtering) / specimens (limit items, including the heat-treatment sequence) / degraded.
      **status is always returned.** Most of the ledger is automatic extraction from papers (suggested) and
      has not been checked by a person, so do not cite it as confirmed values.
    """
    try:
      from ..infra import knowledge_links

      return knowledge_links.search_specimens(
        composition=composition, treatment_kind=treatment_kind,
        temperature_c_range=temperature_c_range, doc_id=doc_id, name=name,
        status=status, limit=limit)
    except Exception as e:
      return {"error": str(e)}

  @mcp.tool()
  def get_related(node_id: str, relations: list[str] | None = None,
                  limit: int = 20) -> dict[str, Any]:
    """Return a list of the neighbors (where the threads lead) of a knowledge node, across the existing ledgers.

    When to use: when you want to go from one known item to related items, such as "what are the specimens, measurements,
      figures and cited references of this paper" or "who measured this specimen and when".
    Next step: open the content of returned specimens and experiments with describe_node / go down to measured values with search_measurements,
      and to the text of a paper with semantic_search_knowledge(doc_id=...).

    Node ID formats (no prefix means a paper):
      2020_ExampleJ_Yamada / 10.9999_x          document / paper
      specimen:2020_ExampleJ_Yamada#0.6C_steel specimen
      person:Hanako Example                   person (within the laboratory; a name as written in a document's
                                              authors, or a member folder of the measurement ledger)
      author:A. B. Example                    author (external; writer of a cited reference)
      institution:Example University          research institution (external)
      exp:<ExperimentUUID> / exp:31           experiment
      measurement:<measurement_id>            measurement (the prefix may be omitted)
      insight:<id>                            experiment insight
      topic:<topic name>                      domain knowledge topic

    Args:
      node_id: node ID of the starting point. Notation with a colon (paper:2008_X) is also accepted.
      relations: restrict the relation names returned (e.g. ["specimen", "measurement"]). None for all.
      limit: maximum number returned per relation.

    Returns:
      node / kind / related (relation name -> neighboring nodes) / degraded. The "figure" relation lists figure IDs,
      which are not nodes: read the figures with semantic_search_knowledge(kinds=["figure"], doc_id=<the paper>).
      Most relations list node IDs. These list records instead: "measurement" of a paper, specimen or person (each record has
      "node", the measurement node), "measured" of a person (member folder and count), "similar_theme" (node, kind,
      score), and "decision", "tc_calc", "measurement" and "result" of an experiment (ledger and HDF5 rows).
      The "session" of a measurement is its measurement session (a measurement node that holds several measurements).
      **If degraded is not empty, those ledgers could not be read, so do not read it as "there is no relation".**
    """
    try:
      from ..infra import knowledge_links

      return knowledge_links.get_related(node_id, relations=relations, limit=limit)
    except Exception as e:
      return {"error": str(e)}

  @mcp.tool()
  def describe_node(node_id: str) -> dict[str, Any]:
    """Return the content (attributes) of a knowledge node itself. Neighbors are returned by get_related.

    When to use: when you want to open the content of a node found with get_related — the composition and heat-treatment sequence of a specimen,
      the conditions of an experiment and the reasoning behind the decision, the evidence of an insight.
    Next step: pass a specimen's doc_id to get_related to go back to the source paper / for an experiment,
      go down to the primary data with query_experiments.

    Args:
      node_id: a node ID in the get_related format, or a measurement_id from the ledger
        (with or without the "measurement:" prefix).

    Returns:
      node / kind / attributes and additional information per kind (treatments for a specimen,
      the decision-log reasoning rationale for an experiment, cited_in_count (the number of documents citing it) for a paper,
      cited_by_document_count for an institution, the ledger row for a measurement (kind "measurement")) / degraded.

      Names of authors and institutions are returned as **raw spellings without name merging** ("A. B. Example" and
      "A.B. Example" become separate nodes). Read with the assumption that the same person or institution may appear more than once.
    """
    try:
      from ..infra import knowledge_links

      return knowledge_links.describe_node(node_id)
    except Exception as e:
      return {"error": str(e)}


  @mcp.tool()
  def semantic_search_knowledge(
    query: str,
    top_k: int = 10,
    kinds: list[str] | None = None,
    doc_id: str | None = None,
    rerank: bool | None = None,
    extra_queries: list[str] | None = None,
  ) -> list[dict[str, Any]]:
    """Semantic search of the knowledge base in natural language with the local RAG (ChromaDB).

    Returns semantically close chunks across full document texts, domain-knowledge topics, experiment insights,
    figure captions and measurements.

    When to use: when asking about phenomena or mechanisms in natural language ("under what conditions does Mn segregation affect toughness").
      The entry point to try first for the organization's own assets (papers, reports, insights, figures, measurements).
    Next step: pass the hit's metadata["doc_id"] to this tool's doc_id to restrict to that document /
      open metadata["image_path"] or ["preview_path"] with Read / for measurements, go down to the values with
      search_measurements / pass the ExpIDs behind an insight to query_experiments.

    Args:
      query: natural-language query (e.g. "relation between tempering temperature and retained austenite").
      top_k: maximum number of chunks returned (default 10; with extra_queries, the number per rephrasing).
      kinds: restrict the kind with "paper" / "report" / "topic" / "insight" / "figure" / "measurement"
        (None for all kinds).
        "topic" is the domain knowledge topics (the source of truth for practical instrument constraints, etc.); the relevant
        section is returned for natural language even without knowing the topic name. Only the body is indexed, not the frontmatter.
        "figure" is the caption index of figures cropped from PDFs; open the PNG in the hit's
        metadata["image_path"] as an image to compare it side by side with measured data.
        "measurement" is the index of the organization's measured data (EPMA/SEM/EDS) folded per measurement
        session; open the PNG in metadata["preview_path"] to check it, and filter by values with
        search_measurements. Do not confuse it with the experiment-insight type "measurement" (insight_kind);
        they are different things.
      doc_id: restrict by the source_id of the source document (e.g. "2009_ExampleJ_Yamada"). In addition to the
        text chunks of that document, the figure and measurement indexes hold a reference to the source document
        in their metadata, so semantic search can target only "the text of this paper, the figures in it and
        the measurement sessions linked to it". A kind prefix such as "paper:2009_ExampleJ_Yamada"
        is also accepted.
      rerank: whether to re-score with the multilingual CrossEncoder (None follows config.RAG_RERANK. The first use
        downloads BAAI/bge-reranker-v2-m3, about 2 GB. Takes 20-30 s per call, so use it only for questions that help
        discriminate hypotheses).
      extra_queries: rephrasings of the same question (English translations, etc.). Each question is run under the same conditions and the results merged,
        and the overlap of sources between rephrasings is attached in a note at the end. A small overlap means one of the
        questions is missing hits. Most prior reports are in English, so when asking in Japanese, add English.

    Returns:
      a list of {text, kind, source_id, score, metadata}. An insight hit whose record was retracted also has
      retracted=True and retracted_reason. When RAG is not installed, returns one message with a hint.
    """
    unknown = sorted(set(kinds or []) - set(KNOWN_KINDS))
    if unknown:
      return [{"error": f"unknown kinds: {unknown}", "supported": list(KNOWN_KINDS)}]
    try:
      from ..infra.rag_store import RagStore, doc_filter, insight_degraded, reset_insight_skips

      store = RagStore.instance()
      reason = store.unavailable_reason()
      if reason:
        return [{"error": "semantic search unavailable", "reason": reason}]

      where_extra = doc_filter(doc_id) if doc_id else None
      reset_insight_skips()

      qs = [query] + [q for q in (extra_queries or []) if q and q.strip() and q != query]
      kw: dict[str, Any] = {"top_k": top_k, "kinds": kinds, "where_extra": where_extra}
      if rerank is not None:
        kw["rerank"] = rerank
      per_query_sources: list[set[str]] = []
      if len(qs) == 1:
        results = store.query(query, **kw)
      else:
        merged: dict[tuple[Any, str], dict[str, Any]] = {}
        for q in qs:
          srcs: set[str] = set()
          for h in store.query(q, **kw):
            if not isinstance(h, dict) or "error" in h:
              continue
            srcs.add(str(h.get("source_id")))
            key = (h.get("source_id"), str(h.get("text") or "")[:200])
            if key not in merged or (h.get("score") or 0) > (merged[key].get("score") or 0):
              merged[key] = h
          per_query_sources.append(srcs)
        results = sorted(merged.values(), key=lambda h: -(h.get("score") or 0))
      results, counts = license_tier.filter_hits(results, LOCAL_ROLE)
      if counts["withheld"]:
        results.append({"note": f"{counts['withheld']} items hidden because of their disclosure tier"})
      if per_query_sources:
        union = set().union(*per_query_sources)
        common = set.intersection(*per_query_sources)
        results.append({
          "note": "overlap of sources between rephrasings",
          "queries": qs,
          "sources_per_query": [sorted(x) for x in per_query_sources],
          "overlap": round(len(common) / len(union), 3) if union else None,
          "hint": "a small overlap means hits are being missed. Also count by term match with search_knowledge_text",
        })
      if not kinds:
        got_kinds = {h.get("kind") for h in results if isinstance(h, dict) and h.get("kind")}
        if got_kinds == {"measurement"}:
          results.append({
            "note": "no kinds were given, so the top hits are all measurement records",
            "hint": 'to look for papers, give kinds=["paper"] and add English rephrasings in extra_queries',
          })
      degraded = insight_degraded()
      if degraded:
        results.append({"degraded": degraded})
      return results
    except Exception as e:
      return [{"error": str(e)}]

  @mcp.tool()
  def search_knowledge_text(
    terms: list[str],
    kinds: list[str] | None = None,
    doc_id: str | None = None,
    max_sources: int = 20,
  ) -> dict[str, Any]:
    """Exhaustive search of the text of the organization's knowledge index (RAG) by term match. No vectors are used.

    Semantic search (semantic_search_knowledge) returns only the neighbors of the question's vector, so if the neighborhood is filled
    by another kind (measurement records, etc.), it does not reach knowledge that is in the index. This tool counts passages that contain
    the terms verbatim, so it can confirm whether something is there or not.

    When to use: when checking "is this knowledge in the index" (e.g. list a phenomenon or method name
      in English and in Japanese: how many passages and how many sources contain each). Use it as the check before writing "not in the index"
      about a concept semantic search did not find, and to measure how much semantic search misses.
    Next step: pass a source_id with many passages to the doc_id of semantic_search_knowledge to run a semantic search
      within that document / pass the English and Japanese spellings side by side to see the bias due to spelling.

    Args:
      terms: list of terms to search. Each term is counted separately. Latin letters are case-insensitive.
        The index is looked up in 3-character units, so terms of 2 characters or fewer may be missed.
      kinds: filter by kind (same values as semantic_search_knowledge). None for all kinds.
      doc_id: filter by the source_id of the source document (a kind prefix such as "paper:" is also accepted).
      max_sources: upper limit of sources returned per term (in descending order of passage count).

    Returns:
      {"results": [{term, n_chunks, n_sources, by_kind, sources, samples}]}. sources are
      {source_id, n_chunks, title}; samples are one passage each from the top sources (filtered by disclosure tier).
      When RAG is not installed, error and hint.
    """
    unknown = sorted(set(kinds or []) - set(KNOWN_KINDS))
    if unknown:
      return {"error": f"unknown kinds: {unknown}", "supported": list(KNOWN_KINDS)}
    try:
      from ..infra.rag_store import RagStore, doc_filter, insight_degraded, reset_insight_skips

      store = RagStore.instance()
      reason = store.unavailable_reason()
      if reason:
        return {"error": "text search unavailable", "reason": reason}
      where_extra = doc_filter(doc_id) if doc_id else None
      role = LOCAL_ROLE
      reset_insight_skips()
      rows = store.text_search(list(terms), kinds=kinds, where_extra=where_extra,
                               max_sources=max_sources)
      for row in rows:
        row["sources"] = [
          {k: v for k, v in src.items() if k != "license_tier"}
          for src in row.get("sources", [])
          if license_tier.visibility(src.get("license_tier"), role) != "deny"
        ]
        row["samples"], _ = license_tier.filter_hits(row.get("samples", []), role)
      out: dict[str, Any] = {"results": rows}
      degraded = insight_degraded()
      if degraded:
        out["degraded"] = degraded
      return out
    except Exception as e:
      return {"error": str(e)}

  app = mcp.streamable_http_app()
  app.state.fastmcp = mcp

  return app


if __name__ == "__main__":
  import uvicorn

  from reasoning_microscope.config import LAB_MCP_PORT, MCP_HOST

  from reasoning_microscope.instruments.server import ensure_port_free

  ensure_port_free(LAB_MCP_PORT, "MCP_PORT")
  app = build_mcp_app()
  print(f"Starting MCP server on http://{MCP_HOST}:{LAB_MCP_PORT}/mcp (local access only)", flush=True)
  uvicorn.run(app, host=MCP_HOST, port=LAB_MCP_PORT)
