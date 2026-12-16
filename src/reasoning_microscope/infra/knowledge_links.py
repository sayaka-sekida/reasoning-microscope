"""Read-only view that computes the neighbors of knowledge nodes from the existing ledgers and returns them.

It mechanizes what a researcher does when pulling a thread: "this paper, I think there were measurements too". Every edge
can be derived from the existing sources of truth, so no graph database is built. Adding another source of truth would make it
impossible to tell a sync gap from "there is no relation".

Sources of truth read, and the edges derived from them:

  papers.jsonl        cited_in (paper <-> cited reference), authors
  specimens.json      doc_id (specimen -> source paper), composition, heat treatment
  measurements.sqlite doc_id (measurement -> source paper), specimen_id (measurement -> specimen)
  figures.jsonl       doc_id (figure -> source paper)
  experiment_insights.jsonl  source_exp_ids (insight -> supporting experiment)
  ledger.db           exp_uuid (experiment <-> decision <-> TC calculation)
  experiment HDF5     Equipment, Results (experiment -> measurement data and result values measured in that experiment)
  input/topics/*.md   frontmatter related (topic <-> topic), references (topic <-> paper)

**Do not stay silent when a store is missing.** Ledgers that could not be read are named in degraded, and what could be read is returned.
Failing everything with an exception would take the other threads down too, and silently omitting it would be indistinguishable from "0 items".

Node ID formats:

  2026_ExampleJ_Yamada            paper (no prefix; the canonical form of node_id)
  specimen:2008_ExampleJ_Yamada#0.6C_steel
  person:Hanako Example         a person within the organization (as written in a document's authors, or a member folder)
  author:A. B. Smith            an external author (writer of a cited reference)
  institution:Example University  an external research institution
  exp:<ExperimentUUID> / exp:31  an experiment (ledger.db, or a row of exp_list.xlsx by ExpID)
  insight:<id>
  topic:<topic name>
  measurement:<measurement_id>  a measurement in the measurement ledger (a bare measurement_id also works)

Inside and outside the organization are separate kinds because they are traversed differently. People inside can be derived from paper IDs and
the measurement ledger; external authors can be derived from the bibliographies of cited references. **There are no edges between institutions** —
co-authorship and shared affiliation can be derived through the authors, so having them would put the same fact in two places.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from .. import config
from ..measure.store import member_folder_clause, member_folder_name
from . import node_id as node_id_mod

KINDS = ("paper", "specimen", "person", "author", "institution", "exp", "insight", "topic", "measurement")

_DOCUMENT_SOURCES = frozenset({config.DOCUMENT_SOURCE})

_NOT_FOUND = ("not found: no paper and no measurement has this ID. IDs of other kinds need their prefix "
              "(specimen:, person:, author:, institution:, exp:, insight:, topic:, measurement:). "
              "Figures are not nodes: use the doc_id of the document the figure belongs to")


_UUID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")


# stores that a database may lack; their absence only removes the relations named with them
_OPTIONAL_SOURCES = {
  "figures.jsonl": "figures cropped from documents",
  "persons.json": "the person ledger of the laboratory's system",
  "ledger.db": "the experiment ledger of the laboratory's system",
  "decision_log": "the decision log of the laboratory's system",
  "experiment_insights.jsonl": "experiment insights",
  "experiment HDF5": "the per-experiment data files of the laboratory's system",
}


def parse_node(node_id: str) -> tuple[str, str]:
  """Split a node ID into (kind, key). Without a prefix it is treated as a paper."""
  text = str(node_id or "").strip()
  if not text:
    return ("paper", "")
  for kind in KINDS:
    prefix = kind + ":"
    if text[:len(prefix)].lower() == prefix:
      key = text[len(prefix):].strip()
      if kind == "specimen" and key[:6].lower() == "paper:":
        key = key[6:].strip()
      elif kind == "paper":
        key = _strip_doi(key)
      # person:<folder with parents> stays as written and matches only that folder
      return (kind, key)
  return ("paper", _strip_doi(text))


def _strip_doi(text: str) -> str:
  """Accept a DOI also as doi:<DOI> or as a doi.org URL."""
  return re.sub(r"^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)", "", text, flags=re.I).strip()


def format_node(kind: str, key: str) -> str:
  """Turn (kind, key) back into a node ID. Papers get no prefix."""
  return key if kind == "paper" else f"{kind}:{key}"


class KnowledgeLinks:
  """Reads across the ledgers read-only and computes neighboring nodes.

  Each ledger is read on first access; on failure it is recorded in degraded and treated as empty from then on
  (so that trouble with one ledger does not drop the other threads).
  """

  def __init__(self, *, papers_path: Path | None = None,
               specimens_path: Path | None = None,
               measurements_path: Path | None = None,
               figures_path: Path | None = None,
               insights_path: Path | None = None,
               ledger_path: Path | None = None,
               topics_dir: Path | None = None,
               persons_path: Path | None = None,
               theme_links_path: Path | None = None,
               management_dir: Path | None = None,
               exp_list_path: Path | None = None) -> None:
    self.papers_path = Path(papers_path or config.PAPERS_META_FILE)
    self.specimens_path = Path(specimens_path or config.SPECIMEN_LEDGER_FILE)
    self.measurements_path = Path(measurements_path or config.MEASUREMENTS_DB_FILE)
    self.figures_path = Path(figures_path or config.FIGURES_MANIFEST_FILE)
    self.insights_path = Path(insights_path or config.INSIGHTS_FILE)
    self.ledger_path = Path(ledger_path or config.LEDGER_DB)
    self.topics_dir = Path(topics_dir or config.KNOWLEDGE_MD_DIR)
    self.persons_path = Path(persons_path or (config.STORE_DIR / "persons.json"))
    self.theme_links_path = Path(
      theme_links_path or (config.STORE_DIR / "theme_links.json"))
    self.management_dir = Path(management_dir or config.MANAGEMENT_DIR)
    self.exp_list_path = Path(exp_list_path or config.DEFAULT_EXP_LIST_FILE)
    self._cache: dict[str, Any] = {}
    self._degraded: list[dict[str, str]] = []
    # failures found when a store was first read, replayed into degraded whenever its cached value is used
    self._failed: dict[str, list[dict[str, str]]] = {}


  def _fail(self, source: str, relations: list[str], reason: str) -> None:
    if source in _OPTIONAL_SOURCES and reason.startswith("file not found"):
      reason += f" (optional: {_OPTIONAL_SOURCES[source]})"
    for d in self._degraded:
      if d["source"] == source:
        # several problems in one source are reported together
        if reason not in d["reason"].split("; "):
          d["reason"] += "; " + reason
        for r in relations:
          if r not in d["relations"].split(","):
            d["relations"] += "," + r
        return
    self._degraded.append({"source": source, "relations": ",".join(relations), "reason": reason})

  def _store(self, key: str, value: Any, source: str) -> Any:
    """Cache what was read, with any failure recorded for that source."""
    entries = [d for d in self._degraded if d["source"] == source]
    if entries:
      self._failed[key] = entries
    self._cache[key] = value
    return value

  def _cached(self, key: str) -> Any:
    """Return a cached value and report again the failure found when it was read."""
    for d in self._failed.get(key, []):
      if not any(x["source"] == d["source"] for x in self._degraded):
        self._degraded.append(dict(d))
    return self._cache[key]

  def _jsonl(self, path: Path, source: str, relations: list[str]) -> list[dict]:
    key = f"jsonl:{path}"
    if key in self._cache:
      return self._cached(key)
    rows: list[dict] = []
    if not path.exists():
      self._fail(source, relations, f"file not found: {path}")
    else:
      skipped: list[int] = []
      try:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
          line = line.strip()
          if not line:
            continue
          try:
            rec = json.loads(line)
          except ValueError:
            skipped.append(number)
            continue
          if isinstance(rec, dict):
            rows.append(rec)
          else:
            skipped.append(number)
      except OSError as e:
        rows = []
        self._fail(source, relations, str(e))
      if skipped:
        self._fail(source, relations,
                   f"skipped lines that are not JSON objects: {skipped} (the other lines were read)")
    return self._store(key, rows, source)

  def papers(self) -> list[dict]:
    return self._jsonl(self.papers_path, "papers.jsonl", ["cited_in", "cites", "person"])

  def figures(self) -> list[dict]:
    return self._jsonl(self.figures_path, "figures.jsonl", ["figure"])

  def _insight_records(self) -> list[dict]:
    return self._jsonl(self.insights_path, "experiment_insights.jsonl", ["insight"])

  def _retracted(self) -> dict[str, str]:
    """insight ID -> reason, for the insights withdrawn by a retraction record."""
    return {str(r["target_id"]): str(r.get("reason") or "") for r in self._insight_records()
            if r.get("kind") == "retraction" and r.get("target_id")}

  def insights(self) -> list[dict]:
    """The insights in force (retraction records and the insights they withdraw are left out)."""
    retracted = self._retracted()
    return [r for r in self._insight_records()
            if r.get("kind") != "retraction" and str(r.get("id") or "") not in retracted]

  def specimens(self) -> list[dict]:
    if "specimens" in self._cache:
      return self._cached("specimens")
    rows: list[dict] = []
    if not self.specimens_path.exists():
      self._fail("specimens.json", ["specimen"], f"file not found: {self.specimens_path}")
    else:
      try:
        data = json.loads(self.specimens_path.read_text(encoding="utf-8"))
        rows = data if isinstance(data, list) else []
      except (OSError, ValueError) as e:
        self._fail("specimens.json", ["specimen"], str(e))
    return self._store("specimens", rows, "specimens.json")

  def persons(self) -> dict[str, dict]:
    """person_id -> row of the person ledger (persons.json). Empty if missing (falls back to mechanical derivation)."""
    if "persons" in self._cache:
      return self._cached("persons")
    out: dict[str, dict] = {}
    if not self.persons_path.exists():
      self._fail("persons.json", ["same_as", "full_name"], f"file not found: {self.persons_path}")
    else:
      try:
        rows = json.loads(self.persons_path.read_text(encoding="utf-8"))
        out = {str(r["person_id"]): r for r in rows if r.get("person_id")}
      except (OSError, ValueError, TypeError) as e:
        self._fail("persons.json", ["same_as", "full_name"], str(e))
    return self._store("persons", out, "persons.json")

  def theme_links(self) -> dict[str, list[dict]]:
    """paper ID -> papers with a close theme (a derived index; empty if missing)."""
    if "theme_links" in self._cache:
      return self._cached("theme_links")
    out: dict[str, list[dict]] = {}
    if not self.theme_links_path.exists():
      self._fail("theme_links.json", ["similar_theme"],
                 f"file not found: {self.theme_links_path} (optional; see the store/ table in the README)")
    else:
      try:
        data = json.loads(self.theme_links_path.read_text(encoding="utf-8"))
        links = data.get("links") if isinstance(data, dict) else None
        out = {str(k): [dict(e) for e in v if isinstance(e, dict)]
               for k, v in (links if isinstance(links, dict) else {}).items() if isinstance(v, list)}
        # a link written in one direction is read in both
        for src, entries in list(out.items()):
          for e in entries:
            dst = str(e.get("node") or "")
            back = out.setdefault(dst, []) if dst else None
            if back is not None and not any(str(b.get("node") or "") == src for b in back):
              back.append({**e, "node": src})
      except (OSError, ValueError) as e:
        self._fail("theme_links.json", ["similar_theme"], str(e))
    return self._store("theme_links", out, "theme_links.json")

  def _sqlite(self, path: Path, source: str, relations: list[str],
              sql: str, params: tuple = ()) -> list[dict]:
    """Open read-only and run one query. If it cannot be opened, add it to degraded."""
    if not path.exists():
      self._fail(source, relations, f"file not found: {path}")
      return []
    try:
      con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
      try:
        con.row_factory = sqlite3.Row
        return [dict(r) for r in con.execute(sql, params)]
      finally:
        con.close()
    except sqlite3.Error as e:
      self._fail(source, relations, str(e))
      return []

  def topics(self) -> dict[str, dict]:
    """topic name -> {related, supersedes, references}. Empty lists if there is no frontmatter.

    references are the paper IDs of the cited references (papers.jsonl id, paper ID, DOI form).
    """
    if "topics" in self._cache:
      return self._cached("topics")
    from . import domain_knowledge as dk

    out: dict[str, dict] = {}
    if not self.topics_dir.exists():
      self._fail("topics (input/topics/*.md)", ["topic"], f"folder not found: {self.topics_dir}")
    else:
      for path in sorted(self.topics_dir.glob("*.md")):
        links = {"related": [], "supersedes": [], "references": []}
        try:
          text = path.read_text(encoding="utf-8")
          meta, _ = dk.split_frontmatter(text)
          error = dk.frontmatter_error(text)
        except OSError as e:
          meta, error = {}, str(e)
        if error:
          self._fail(f"topic {path.name}", ["topic", "related", "supersedes", "references"],
                     f"its header was ignored: {error}")
        for key in links:
          value = meta.get(key)
          if value is None:
            continue
          if isinstance(value, str):
            value = [value]
          if not isinstance(value, list):
            self._fail(f"topic {path.name}", ["topic", key],
                       f"{key} is not a list and was ignored: {value!r}")
            continue
          for v in value:
            if isinstance(v, str) and v.strip():
              links[key].append(v.strip())
            else:
              self._fail(f"topic {path.name}", ["topic", key],
                         f"an entry of {key} is not a text and was ignored: {v!r} "
                         "(put an ID that contains ': ' in quotes)")
        out[path.stem] = links
      for name, links in out.items():
        for key in ("related", "supersedes"):
          unknown = [v for v in links[key] if v not in out]
          if unknown:
            links[key] = [v for v in links[key] if v in out]
            self._fail(f"topic {name}.md", ["topic", key],
                       f"{key} names topics that do not exist and were ignored: {unknown}")
    self._failed["topics"] = [d for d in self._degraded if d["source"].startswith("topic")]
    self._cache["topics"] = out
    return out


  @staticmethod
  def _match_key(value: str) -> str:
    """Matching key that identifies the same paper even when the ledgers and RAG write it differently.

    RAG source_id uses a file-name-safe form (10.9999_j.example...), while some papers.jsonl entries
    remain raw DOIs (10.9999/J.EXAMPLE...). DOIs are case-insensitive by convention,
    so they are matched with a key in which the separators are folded and the text is lowercased.
    """
    return node_id_mod.to_node_id(str(value or "")).lower()

  def _paper_index(self) -> dict[str, dict]:
    """matching key -> papers.jsonl row."""
    if "paper_index" in self._cache:
      return self._cached("paper_index")
    index = {self._match_key(row.get("id")): row for row in self.papers()
             if row.get("id")}
    return self._store("paper_index", index, "papers.jsonl")

  def _paper_row(self, key: str) -> dict | None:
    return self._paper_index().get(self._match_key(key))


  @staticmethod
  def _is_document(row: dict) -> bool:
    return row.get("source") in _DOCUMENT_SOURCES

  def _author_index(self) -> dict[str, list[dict]]:
    """external author name -> that author's paper rows. **No name merging** (the raw spelling is the key).

    Writers of documents are persons within the organization, so they are not included here.
    """
    if "author_index" in self._cache:
      return self._cached("author_index")
    index: dict[str, list[dict]] = {}
    for row in self.papers():
      if self._is_document(row):
        continue
      for name in row.get("authors") or []:
        name = str(name).strip()
        if name:
          index.setdefault(name, []).append(row)
    return self._store("author_index", index, "papers.jsonl")

  def _institution_index(self) -> dict[str, dict[str, list]]:
    """institution name -> {authors, papers}. Derived only from affiliations in papers.jsonl.

    Empty if no row has an affiliation. **Do not read empty as "no affiliation"** —
    often the bibliographic source simply does not list affiliations.
    """
    if "institution_index" in self._cache:
      return self._cached("institution_index")
    index: dict[str, dict[str, list]] = {}
    for row in self.papers():
      if self._is_document(row):
        continue
      affiliations = row.get("affiliations")
      if not isinstance(affiliations, dict):
        continue
      for author, names in affiliations.items():
        for name in names or []:
          name = str(name).strip()
          if not name:
            continue
          slot = index.setdefault(name, {"authors": [], "papers": []})
          if author not in slot["authors"]:
            slot["authors"].append(author)
          if row.get("id") not in slot["papers"]:
            slot["papers"].append(row.get("id"))
    return self._store("institution_index", index, "papers.jsonl")

  def _author_affiliations(self, name: str) -> list[str]:
    """Names of the institutions attached to that author (in order of appearance, no duplicates)."""
    out: list[str] = []
    for row in self._author_index().get(name, []):
      affiliations = row.get("affiliations")
      if not isinstance(affiliations, dict):
        continue
      for label in affiliations.get(name) or []:
        label = str(label).strip()
        if label and label not in out:
          out.append(label)
    return out

  def _related_author(self, key: str, limit: int) -> dict[str, list]:
    out: dict[str, list] = {}
    rows = self._author_index().get(key, [])
    if rows:
      out["wrote"] = [format_node("paper", str(r.get("id"))) for r in rows][:limit]
    affiliations = self._author_affiliations(key)
    if affiliations:
      out["affiliated"] = [format_node("institution", a) for a in affiliations][:limit]
    citers: list[str] = []
    for row in rows:
      for citer in row.get("cited_in") or []:
        if citer not in citers:
          citers.append(str(citer))
    if citers:
      out["cited_in"] = [format_node("paper", c) for c in citers][:limit]
    return out

  def _related_institution(self, key: str, limit: int) -> dict[str, list]:
    out: dict[str, list] = {}
    slot = self._institution_index().get(key)
    if not slot:
      return out
    out["author"] = [format_node("author", a) for a in slot["authors"]][:limit]
    out["paper"] = [format_node("paper", str(p)) for p in slot["papers"]][:limit]
    citers: list[str] = []
    for pid in slot["papers"]:
      row = self._paper_row(str(pid))
      for citer in (row or {}).get("cited_in") or []:
        if citer not in citers:
          citers.append(str(citer))
    if citers:
      out["cited_in"] = [format_node("paper", c) for c in citers][:limit]
    return out

  def _related_paper(self, key: str, limit: int) -> dict[str, list]:
    match = self._match_key(key)
    out: dict[str, list] = {}
    row = self._paper_row(key)

    if row and row.get("cited_in"):
      out["cited_in"] = [self._canonical("paper", str(c)) for c in row["cited_in"]][:limit]
    if row and row.get("authors"):
      kind = "person" if self._is_document(row) else "author"
      out[kind] = [format_node(kind, a) for a in row["authors"]][:limit]
    if row and isinstance(row.get("affiliations"), dict):
      institutions: list[str] = []
      for names in row["affiliations"].values():
        for name in names or []:
          name = str(name).strip()
          if name and name not in institutions:
            institutions.append(name)
      if institutions:
        out["institution"] = [format_node("institution", i) for i in institutions][:limit]

    if row is None or row.get("source") in _DOCUMENT_SOURCES:
      cites = [str(p.get("id")) for p in self.papers()
               if match in {self._match_key(c) for c in (p.get("cited_in") or [])}]
      if cites:
        out["cites"] = cites[:limit]

    specimens = [self._specimen_node_key(s["specimen_id"]) for s in self.specimens()
                 if self._match_key(s.get("doc_id")) == match]
    if specimens:
      out["specimen"] = [format_node("specimen", s) for s in specimens][:limit]

    figures = [f["figure_id"] for f in self.figures()
               if self._match_key(f.get("doc_id")) == match]
    if figures:
      out["figure"] = figures[:limit]

    forms = sorted({f.lower() for f in (key, node_id_mod.to_node_id(key),
                                         str((row or {}).get("id") or ""),
                                         node_id_mod.to_node_id(str((row or {}).get("id") or "")))} - {""})
    rows = self._sqlite(
      self.measurements_path, "measurements.sqlite", ["measurement"],
      "select measurement_id, technique, instrument, member_folder from measurements "
      f"where lower(doc_id) in ({','.join('?' * len(forms))}) limit ?", (*forms, limit))
    if rows:
      out["measurement"] = [{"node": format_node("measurement", r["measurement_id"]), **r} for r in rows]

    topics = [format_node("topic", name) for name, l in self.topics().items()
              if match in {self._match_key(r) for r in l["references"]}]
    if topics:
      out["topic"] = topics[:limit]

    similar = next((v for k, v in self.theme_links().items() if self._match_key(k) == match), None)
    if similar:
      out["similar_theme"] = similar[:limit]
    return out

  def _specimen_match(self, specimen_id: str) -> str:
    """Matching key of a specimen ID: its document part folded like a paper ID, its name as written."""
    doc, sep, name = str(specimen_id or "").rpartition("#")
    return f"{self._match_key(doc)}#{name}" if sep else str(specimen_id or "")

  def _specimen_row(self, key: str) -> dict | None:
    match = self._specimen_match(key)
    return next((s for s in self.specimens() if self._specimen_match(s.get("specimen_id")) == match), None)

  def _specimen_node_key(self, specimen_id: str) -> str:
    """The specimen ID with its document part written as the paper's canonical ID."""
    doc, sep, name = str(specimen_id or "").rpartition("#")
    return f"{self._canonical('paper', doc)}#{name}" if sep and doc else str(specimen_id or "")

  def _related_specimen(self, key: str, limit: int) -> dict[str, list]:
    out: dict[str, list] = {}
    row = self._specimen_row(key)
    if row and row.get("doc_id"):
      out["paper"] = [self._canonical("paper", str(row["doc_id"]))]
    ids = sorted({key, str((row or {}).get("specimen_id") or key)})
    rows = self._sqlite(
      self.measurements_path, "measurements.sqlite", ["measurement"],
      "select measurement_id, technique, instrument, acquired_at from measurements "
      f"where specimen_id in ({','.join('?' * len(ids))}) limit ?", (*ids, limit))
    if rows:
      out["measurement"] = [{"node": format_node("measurement", r["measurement_id"]), **r} for r in rows]
    return out

  def _measurement_rows(self, key: str) -> list[dict]:
    """Ledger rows of a measurement_id, or of a measurement session (session_key: the source_id of the
    measurement passages of the search index; one session can hold several measurements)."""
    return self._sqlite(
      self.measurements_path, "measurements.sqlite", ["measurement"],
      "select * from measurements where measurement_id = ? or session_key = ? "
      "order by measurement_id = ? desc, measurement_id", (key, key, key))

  def _measurement_row(self, key: str) -> dict | None:
    rows = self._measurement_rows(key)
    return rows[0] if rows else None

  def _related_measurement(self, key: str, limit: int) -> dict[str, list]:
    rows = self._measurement_rows(key)
    row = rows[0] if rows else {}
    out: dict[str, list] = {}
    if len(rows) > 1 or (row and row.get("measurement_id") != key):
      out["measurement"] = [format_node("measurement", r["measurement_id"]) for r in rows[:limit]]
    elif row.get("session_key") and row["session_key"] != key:
      out["session"] = [format_node("measurement", row["session_key"])]
    if row.get("member_folder"):
      out["person"] = [format_node("person", member_folder_name(row["member_folder"]))]
    if row.get("doc_id"):
      out["paper"] = [self._canonical("paper", str(row["doc_id"]))]
    if row.get("specimen_id"):
      out["specimen"] = [format_node("specimen", self._specimen_node_key(row["specimen_id"]))]
    return out

  def _canonical(self, kind: str, key: str) -> str:
    """The node ID in its canonical form (a paper found in papers.jsonl is written as its id there)."""
    if kind == "paper" and key:
      row = self._paper_row(key)
      if row and row.get("id"):
        return str(row["id"])
    if kind == "specimen" and key:
      return format_node(kind, self._specimen_node_key(key))
    return format_node(kind, key)

  def _resolve_kind(self, kind: str, key: str) -> str:
    """A bare ID that is not a paper but is a measurement_id in the ledger is taken as a measurement."""
    if kind == "paper" and key and self._paper_row(key) is None and self._measurement_row(key):
      return "measurement"
    return kind

  def _related_person(self, key: str, limit: int) -> dict[str, list]:
    out: dict[str, list] = {}
    person = self.persons().get(key)
    # the documents whose authors list this person (the person ledger, when it exists, gives them instead)
    authored = list(person.get("doc_ids") or []) if person else [
      str(p.get("id")) for p in self.papers()
      if p.get("source") in _DOCUMENT_SOURCES
      and key in [str(a).strip() for a in p.get("authors") or []]]
    if authored:
      out["authored"] = authored[:limit]
    if person and person.get("same_as"):
      out["same_as"] = [format_node("person", p) for p in person["same_as"]][:limit]
    similar: list[dict] = []
    own = {self._match_key(t) for t in authored}
    for tid in authored:
      similar.extend(e for e in self.theme_links().get(tid, [])
                     if self._match_key(str(e.get("node") or "")) not in own)
    if similar:
      out["similar_theme"] = similar[:limit]
    clause, args = member_folder_clause(key)
    rows = self._sqlite(
      self.measurements_path, "measurements.sqlite", ["measured", "measurement"],
      f"select member_folder, count(*) as n from measurements where {clause} group by member_folder limit ?",
      (*args, limit))
    if rows:
      out["measured"] = rows
      found = self._sqlite(
        self.measurements_path, "measurements.sqlite", ["measured", "measurement"],
        f"select measurement_id, technique, instrument, acquired_at from measurements where {clause} "
        "order by acquired_at desc, measurement_id limit ?", (*args, limit))
      out["measurement"] = [{"node": format_node("measurement", r["measurement_id"]), **r} for r in found]
    return out

  def _related_exp(self, key: str, limit: int) -> dict[str, list]:
    out: dict[str, list] = {}
    decisions = self._sqlite(
      self.ledger_path, "ledger.db", ["decision", "tc_calc"],
      "select campaign_id, cycle, proposer, decision_path from decisions "
      "where exp_uuid = ? limit ?", (key, limit))
    if decisions:
      out["decision"] = decisions
    tc = self._sqlite(
      self.ledger_path, "ledger.db", ["decision", "tc_calc"],
      "select tool, kind, created_at from tc_evidence where exp_uuid = ? limit ?",
      (key, limit))
    if tc:
      out["tc_calc"] = tc

    found = [format_node("insight", str(r.get("id") or ""))
             for r in self.insights()
             if key in [str(x) for x in (r.get("source_exp_ids") or [])]]
    if found:
      out["insight"] = found[:limit]

    measured, results = self._exp_measurements(key)
    if measured:
      out["measurement"] = measured[:limit]
    if results:
      out["result"] = results[:limit]
    return out

  def _exp_list_rows(self) -> list[dict]:
    """The rows of the experiment list exp_list.xlsx (degraded if it cannot be read)."""
    if "exp_list" not in self._cache:
      rows: list[dict] = []
      if not self.exp_list_path.exists():
        self._fail("exp_list.xlsx", ["exp", "measurement", "result"],
                   f"experiment ledger not found: {self.exp_list_path} ({config.exp_list_hint()}; see the README)")
      else:
        try:
          import pandas as pd

          df = pd.read_excel(self.exp_list_path)
          rows = json.loads(df.to_json(orient="records", date_format="iso", force_ascii=False))
        except Exception as e:
          self._fail("exp_list.xlsx", ["exp", "measurement", "result"], str(e))
      self._store("exp_list", rows, "exp_list.xlsx")
    return self._cached("exp_list")

  @staticmethod
  def _exp_id_text(value: Any) -> str:
    return str(value).removesuffix(".0") if value is not None else ""

  def _exp_list_row(self, key: str) -> dict | None:
    """The row of exp_list.xlsx whose ExpID or ExperimentUUID is the key."""
    for row in self._exp_list_rows():
      if key in (self._exp_id_text(row.get("ExpID")), str(row.get("ExperimentUUID") or "")):
        return row
    return None

  def _exp_uuid_from_exp_list(self, exp_id: str) -> str | None:
    """Look up ExpID -> ExperimentUUID in exp_list.xlsx."""
    row = self._exp_list_row(str(exp_id))
    if row is None:
      return None
    uuid = row.get("ExperimentUUID")
    if isinstance(uuid, str) and "-" in uuid:
      return uuid
    return None  # the released list has no ExperimentUUID column, so no experiment file is linked

  def _exp_hdf5_path(self, key: str) -> Path | None:
    """Determine the HDF5 path from the key of an experiment node (UUID or ExpID)."""
    rows = self._sqlite(
      self.ledger_path, "ledger.db", ["exp"],
      "select exp_uuid, hdf5_path from experiments where exp_uuid = ? or exp_id = ? limit 1",
      (key, key))
    if rows and rows[0].get("hdf5_path"):
      return Path(rows[0]["hdf5_path"])
    uuid = rows[0].get("exp_uuid") if rows else None
    if not uuid:
      uuid = key if _UUID.fullmatch(key) else self._exp_uuid_from_exp_list(key)
    # the file name comes from the caller or a ledger: accept only a UUID, so it stays in management_dir
    return self.management_dir / f"{uuid}.h5" if uuid and _UUID.fullmatch(str(uuid)) else None

  def _exp_measurements(self, key: str) -> tuple[list[dict], list[dict]]:
    """Return the list of measurement data per instrument and the result values from the experiment's HDF5.

    Returns the instrument groups under Equipment (HeatTreatment, XRDUpper, ImpactTesting, Scale, etc.)
    one row each, and the scalar values under Results (FWHM, AbsorptionEnergy, etc.) as names and values.
    """
    path = self._exp_hdf5_path(key)
    if path is None:
      return ([], [])
    if not path.exists():
      self._fail("experiment HDF5", ["measurement", "result"], f"file not found: {path}")
      return ([], [])
    try:
      import h5py

      measured: list[dict] = []
      results: list[dict] = []
      with h5py.File(path, "r") as h:
        if "Equipment" in h:
          for name, grp in h["Equipment"].items():
            items = list(grp.keys()) if isinstance(grp, h5py.Group) else []
            measured.append({"equipment": name, "items": items, "hdf5_path": str(path)})
        if "Results" in h:
          for name, ds in h["Results"].items():
            if isinstance(ds, h5py.Dataset) and ds.shape == ():
              value = ds[()]
              if hasattr(value, "item"):
                value = value.item()
              if isinstance(value, bytes):
                value = value.decode("utf-8", "replace")
              results.append({"name": name, "value": value})
      return (measured, results)
    except Exception as e:
      self._fail("experiment HDF5", ["measurement", "result"], str(e))
      return ([], [])

  def _exists(self, kind: str, key: str) -> bool:
    """Whether a node with no neighbors exists at all (so that an unknown ID is reported as such)."""
    if kind == "specimen":
      return self._specimen_row(key) is not None
    if kind == "insight":
      return any(str(r.get("id") or "") == key and r.get("kind") != "retraction"
                 for r in self._insight_records())
    if kind == "author":
      return key in self._author_index()
    if kind == "institution":
      return key in self._institution_index()
    if kind == "person":
      return key in self.persons()
    if kind == "exp":
      return self._exp_list_row(key) is not None
    return True

  def _topic_name(self, key: str) -> str:
    """The topic name as written in topics/, matched without regard to case."""
    topics = self.topics()
    if key in topics:
      return key
    return next((name for name in topics if name.lower() == key.lower()), key)

  def _related_insight(self, key: str, limit: int) -> dict[str, list]:
    out: dict[str, list] = {}
    if key in self._retracted():
      out["retracted"] = [{"reason": self._retracted()[key]}]
      return out
    row = next((r for r in self.insights() if str(r.get("id") or "") == key), None)
    if row and row.get("source_exp_ids"):
      out["exp"] = [format_node("exp", str(x)) for x in row["source_exp_ids"]][:limit]
    return out

  def _related_topic(self, key: str, limit: int) -> dict[str, list]:
    out: dict[str, list] = {}
    topics = self.topics()
    links = topics.get(key)
    if links is None:
      return out
    if links["related"]:
      out["related"] = [format_node("topic", t) for t in links["related"]][:limit]
    if links["supersedes"]:
      out["supersedes"] = [format_node("topic", t) for t in links["supersedes"]][:limit]
    if links["references"]:
      out["references"] = [self._canonical("paper", r) for r in links["references"]][:limit]
    back = [format_node("topic", name) for name, l in topics.items()
            if key in l["related"] and name != key]
    if back:
      out["related_by"] = back[:limit]
    newer = [format_node("topic", name) for name, l in topics.items()
             if key in l["supersedes"] and name != key]
    if newer:
      out["superseded_by"] = newer[:limit]
    return out


  def search_specimens(self, *, composition: str | None = None,
                       treatment_kind: str | None = None,
                       temperature_c_range: list[float] | None = None,
                       doc_id: str | None = None,
                       name: str | None = None,
                       status: str | None = None,
                       limit: int = 20) -> dict[str, Any]:
    """Filter the specimen ledger by composition and heat-treatment conditions.

    Pulling a thread needs a starting point. Apart from the natural-language, instrument and experiment entry points,
    this is an entry point for the way a materials scientist frames a question: "specimens of Fe-0.2C-3Mn annealed at 725 °C".

    Args:
      composition: substring contained in the composition string (e.g. "3Mn"). Case-insensitive.
      treatment_kind: substring contained in the heat-treatment kind (e.g. "anneal"; case is ignored).
      temperature_c_range: [lower, upper]. Returns specimens with any heat-treatment step within this range.
      doc_id: filter by source paper (with or without the "paper:" prefix).
      name: substring contained in the specimen name.
      status: filter by the confirmation state in the ledger (suggested / confirmed / rejected).
      limit: maximum number to return.

    Returns:
      count (total after filtering) / specimens (limit items) / degraded.
      status is always returned, never hidden (to keep the principle: extraction only proposes, people confirm).
    """
    self._degraded = []
    lo = hi = None
    if temperature_c_range is not None:
      try:
        lo, hi = (float(v) for v in temperature_c_range)
      except (TypeError, ValueError):
        return {"error": f"temperature_c_range must be [lower, upper] in degC: {temperature_c_range!r}"}
      if lo > hi:
        return {"error": f"temperature_c_range has its lower bound above the upper bound: {temperature_c_range!r}"}
    from ..measure.specimen import STATUSES

    if status is not None and status not in STATUSES:
      return {"error": f"unknown status: {status!r}", "supported": list(STATUSES)}
    rows = self.specimens()

    def matches(row: dict) -> bool:
      if composition and composition.lower() not in str(row.get("composition") or "").lower():
        return False
      if name and name.lower() not in str(row.get("name") or "").lower():
        return False
      if status and str(row.get("status") or "") != status:
        return False
      if doc_id and node_id_mod.to_node_id(str(row.get("doc_id") or "")) != \
              node_id_mod.to_node_id(parse_node(doc_id)[1]):
        return False
      treatments = row.get("treatments") or []
      if treatment_kind and not any(
              treatment_kind.lower() in str(t.get("kind") or "").lower() for t in treatments):
        return False
      if lo is not None or hi is not None:
        temps = [t.get("temperature_c") for t in treatments if t.get("temperature_c") is not None]
        if not any((lo is None or t >= lo) and (hi is None or t <= hi) for t in temps):
          return False
      return True

    hits = [r for r in rows if matches(r)]
    out = []
    for row in hits[:limit]:
      out.append({
        "specimen_id": row.get("specimen_id"),
        "doc_id": row.get("doc_id"),
        "name": row.get("name"),
        "composition": row.get("composition"),
        "status": row.get("status"),
        "source_section": row.get("source_section"),
        "treatments": [
          {k: t.get(k) for k in ("seq", "kind", "temperature_c", "time_s", "cooling")}
          for t in (row.get("treatments") or [])
        ],
      })
    return {"count": len(hits), "specimens": out, "degraded": list(self._degraded)}


  def get_related(self, node_id: str, relations: list[str] | None = None,
                  limit: int = 20) -> dict[str, Any]:
    """Return the neighbors of a node, grouped by kind.

    Args:
      node_id: node ID (no prefix means a paper).
      relations: restrict the relation names returned (None for all).
      limit: maximum number returned per relation.

    Returns:
      node / kind / related / degraded. If degraded is not empty, those ledgers
      could not be read, so do not read it as "there is no relation".
    """
    self._degraded = []
    kind, key = parse_node(node_id)
    kind = self._resolve_kind(kind, key)
    if kind == "topic":
      key = self._topic_name(key)
    if not key:
      return {"node": node_id, "kind": kind, "related": {},
              "degraded": [], "error": "empty node id"}

    resolver = {
      "paper":       self._related_paper,
      "specimen":    self._related_specimen,
      "person":      self._related_person,
      "author":      self._related_author,
      "institution": self._related_institution,
      "exp":      self._related_exp,
      "insight":  self._related_insight,
      "topic":    self._related_topic,
      "measurement": self._related_measurement,
    }[kind]
    related = resolver(key, limit)
    error = None
    if not related and kind == "paper" and self._paper_row(key) is None:
      error = _NOT_FOUND
    elif kind == "measurement" and self._measurement_row(key) is None:
      error = "measurement not found in the measurement ledger"
    elif kind == "topic" and key not in self.topics():
      error = "topic not found"
    elif not related and not self._exists(kind, key):
      error = ("experiment not found in the ledger or the experiment list" if kind == "exp"
               else f"{kind} not found")
    if relations:
      related = {k: v for k, v in related.items() if k in relations}
    out = {"node": self._canonical(kind, key), "kind": kind, "related": related,
           "degraded": list(self._degraded)}
    if error:
      out["error"] = error
    return out

  def describe_node(self, node_id: str) -> dict[str, Any]:
    """Return the node's own attributes (its content, not its neighbors)."""
    self._degraded = []
    kind, key = parse_node(node_id)
    kind = self._resolve_kind(kind, key)
    if kind == "topic":
      key = self._topic_name(key)
    out: dict[str, Any] = {"node": self._canonical(kind, key), "kind": kind}
    if not key:
      out["error"] = "empty node id"
      out["degraded"] = []
      return out

    if kind == "paper":
      row = self._paper_row(key)
      if row:
        out["attributes"] = {k: v for k, v in row.items()
                             if k not in ("abstract", "cited_in")}
        out["cited_in_count"] = len(row.get("cited_in") or [])
      else:
        out["error"] = _NOT_FOUND
    elif kind == "measurement":
      rows = self._measurement_rows(key)
      if rows:
        out["attributes"] = rows[0]
        if len(rows) > 1 or rows[0].get("measurement_id") != key:
          out["session_measurements"] = [r["measurement_id"] for r in rows]
      else:
        out["error"] = "measurement not found in the measurement ledger"
    elif kind == "specimen":
      row = self._specimen_row(key)
      if row:
        out["attributes"] = {k: row.get(k) for k in
                             ("doc_id", "name", "composition", "form", "status",
                              "source_section", "note")}
        out["treatments"] = row.get("treatments") or []
      else:
        out["error"] = "specimen not found"
    elif kind == "insight":
      row = next((r for r in self._insight_records()
                  if str(r.get("id") or "") == key and r.get("kind") != "retraction"), None)
      if row:
        out["attributes"] = row
        if key in self._retracted():
          out["retracted_reason"] = self._retracted()[key]
      else:
        out["error"] = "insight not found"
    elif kind == "exp":
      self._insight_records()  # read the insights so that unreadable lines are reported here too
      rows = self._sqlite(
        self.ledger_path, "ledger.db", ["exp"],
        "select * from experiments where exp_uuid = ? or exp_id = ? limit 1", (key, key))
      listed = self._exp_list_row(key)
      if rows:
        out["attributes"] = rows[0]
      elif listed:
        out["attributes"] = listed
      elif self._related_exp(key, 1000):
        out["attributes"] = {"exp_id": key, "linked_from": sorted(self._related_exp(key, 1000))}
        out["note"] = ("linked from other records, but not in the experiment list or the ledger "
                       "(see degraded if either could not be read)")
      else:
        out["error"] = "experiment not found in the ledger or the experiment list"
      try:
        from ..core.decision_log import find_rationale_by_experiment_uuid

        rationale = find_rationale_by_experiment_uuid(key)
        if rationale:
          out["rationale"] = rationale
      except Exception as e:
        self._fail("decision_log", ["rationale"], str(e))
    elif kind == "topic":
      links = self.topics().get(key)
      if links is None:
        out["error"] = "topic not found"
      else:
        out["attributes"] = links
    elif kind == "author":
      rows = self._author_index().get(key, [])
      if rows:
        out["attributes"] = {
          "name": key,
          "paper_count": len(rows),
          "affiliations": self._author_affiliations(key),
          "cited_by_documents": sorted({str(c) for r in rows for c in (r.get("cited_in") or [])}),
        }
      else:
        out["error"] = "author not found in papers.jsonl"
    elif kind == "institution":
      slot = self._institution_index().get(key)
      if slot:
        cited = {str(c) for p in slot["papers"]
                 for c in (self._paper_row(str(p)) or {}).get("cited_in") or []}
        out["attributes"] = {
          "name": key,
          "author_count": len(slot["authors"]),
          "paper_count": len(slot["papers"]),
          "cited_by_document_count": len(cited),
          "cited_by_documents": sorted(cited),
        }
      else:
        out["error"] = "institution not found (affiliations may not be collected yet)"
    elif kind == "person":
      person = self.persons().get(key)
      if person:
        out["attributes"] = person
      else:
        # without an entry in the person ledger, a person is known from the documents and the measurement ledger
        related = self._related_person(key, 1000)
        out["attributes"] = {"person_id": key,
                             "authored_count": len(related.get("authored", [])),
                             "measurement_folders": related.get("measured", [])}
        if not related.get("authored") and not related.get("measured"):
          del out["attributes"]
          out["error"] = "person not found (not in persons.json, not an author of a document, no measurements)"

    out["degraded"] = list(self._degraded)
    return out


_default: KnowledgeLinks | None = None


_signature: tuple = ()


def _store_signature(links: KnowledgeLinks) -> tuple:
  """Size and modification time of every store file, so that an edited store is read again."""
  paths = [links.papers_path, links.specimens_path, links.measurements_path, links.figures_path,
           links.insights_path, links.ledger_path, links.persons_path, links.theme_links_path,
           links.exp_list_path]
  if links.topics_dir.exists():
    paths += sorted(links.topics_dir.glob("*.md"))
  out = []
  for p in paths:
    try:
      st = p.stat()
      out.append((str(p), st.st_size, st.st_mtime_ns))
    except OSError:
      out.append((str(p), None, None))
  return tuple(out)


def _instance() -> KnowledgeLinks:
  global _default, _signature
  if _default is None:
    _default = KnowledgeLinks()
  signature = _store_signature(_default)
  if signature != _signature:
    _default = KnowledgeLinks()
    _signature = signature
  return _default


def get_related(node_id: str, relations: list[str] | None = None,
                limit: int = 20) -> dict[str, Any]:
  """Return a node's neighbors using the default ledgers (the entry point used from MCP)."""
  return _instance().get_related(node_id, relations=relations, limit=limit)


def describe_node(node_id: str) -> dict[str, Any]:
  """Return a node's own attributes using the default ledgers (the entry point used from MCP)."""
  return _instance().describe_node(node_id)


def search_specimens(**kwargs: Any) -> dict[str, Any]:
  """Search specimens using the default ledgers (the entry point used from MCP)."""
  return _instance().search_specimens(**kwargs)
