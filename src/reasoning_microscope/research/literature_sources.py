"""The type of literature services (where search is delegated) and their registry.

The search_papers tool calls the literature services registered here by name.
Three services are bundled: sciencedirect, scopus and zotero. A user writes a class that inherits
LiteratureSource and lists "package.module:Class" entries, comma-separated, in the environment
variable LITERATURE_SOURCES; the tools can then call it by the class's name.

Example (my_sources.py, placed in the top folder of the repository):

  from reasoning_microscope.research.literature_sources import LiteratureSource
  from reasoning_microscope.research.paper_search import Paper

  class MyIndex(LiteratureSource):
    name = "myindex"

    def search(self, query, max_results):
      hits = ...  # call your own literature service
      return [Paper(id=h["doi"], title=h["title"], authors=h["authors"], abstract="",
                    source=self.name, url=h["url"], pdf_url=h.get("pdf"), published=h["year"])
              for h in hits]

  $env:LITERATURE_SOURCES = "my_sources:MyIndex"

Contract:
- search returns a list of Paper. Use the DOI as id when there is one (it is used to detect duplicates and to
  connect to the ids of the knowledge base). If a communication failure is raised as
  errors.PaperFetchError, the tool records only that service in errors and continues.
"""

from __future__ import annotations

import importlib

from .. import config
from ..errors import PaperFetchError
from . import paper_search
from .paper_search import Paper


class LiteratureSource:
  """The type of a literature service. name and search must always be defined."""

  name: str = ""

  def search(self, query: str, max_results: int) -> list[Paper]:
    """Search by keywords and return a list of bibliographic records (Paper)."""
    raise NotImplementedError


class ScienceDirect(LiteratureSource):
  """Elsevier journals. Full text is available within the institutional subscription (requires ELSEVIER_API_KEY, or SCOPUS_API_KEY)."""

  name = "sciencedirect"

  def search(self, query: str, max_results: int) -> list[Paper]:
    if not config.ELSEVIER_API_KEY:
      raise PaperFetchError("ELSEVIER_API_KEY (or SCOPUS_API_KEY) is not set (see .env.example)")
    return paper_search.search_sciencedirect(query, max_results)


class Scopus(LiteratureSource):
  """Scopus. Returns bibliographic data only, not full text (requires SCOPUS_API_KEY)."""

  name = "scopus"

  def search(self, query: str, max_results: int) -> list[Paper]:
    if not config.SCOPUS_API_KEY:
      raise PaperFetchError("SCOPUS_API_KEY is not set (see .env.example)")
    return paper_search.search_scopus(query, max_results)


class Zotero(LiteratureSource):
  """The local Zotero library (only while the Zotero app is running)."""

  name = "zotero"

  def search(self, query: str, max_results: int) -> list[Paper]:
    return paper_search.search_zotero(query, max_results)


BUILTIN = (ScienceDirect, Scopus, Zotero)


def _load(spec: str) -> LiteratureSource:
  module_name, _, cls_name = spec.strip().partition(":")
  if not module_name or not cls_name:
    raise ValueError(f"LITERATURE_SOURCES entry must be 'package.module:Class': {spec!r}")
  cls = getattr(importlib.import_module(module_name), cls_name)
  source = cls()
  if not isinstance(source, LiteratureSource) or not source.name:
    raise TypeError(f"{spec} must inherit LiteratureSource and set name")
  return source


def sources(errors: list[str] | None = None) -> dict[str, LiteratureSource]:
  """Name -> literature service. The 3 bundled ones plus those in LITERATURE_SOURCES (the same name overrides).

  An entry of LITERATURE_SOURCES that cannot be loaded is skipped and described in errors (when given);
  without errors the exception is raised.
  """
  out: dict[str, LiteratureSource] = {cls.name: cls() for cls in BUILTIN}
  for item in (s.strip() for s in config.LITERATURE_SOURCES.split(",") if s.strip()):
    try:
      source = _load(item)
    except Exception as e:
      if errors is None:
        raise
      errors.append(f"LITERATURE_SOURCES entry {item} could not be loaded: {e}")
      continue
    out[source.name] = source
  return out
