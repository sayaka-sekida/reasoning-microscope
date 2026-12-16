"""
Paper search client.

Gets bibliographic data by keyword search from the Elsevier APIs (ScienceDirect, Scopus) and the local Zotero.
Nothing is saved; the results are returned to the agent.

Transient communication failures (timeouts, 5xx) are normalised to errors.PaperFetchError and
retried automatically with exponential backoff. If it still fails in the end, the error is raised to the caller.
"""

import logging
import re
import time
from dataclasses import asdict, dataclass, field

import httpx

from .. import config
from ..infra import node_id
from ..errors import PaperFetchError

logger = logging.getLogger(__name__)

_RETRY_BACKOFF_BASE: float = 1.0


@dataclass
class Paper:
  """Metadata of one paper. source is "sciencedirect" | "scopus" | "zotero", or the name of a source added by the user."""

  id: str
  title: str
  authors: list[str] = field(default_factory=list)
  abstract: str = ""
  source: str = ""
  url: str = ""
  pdf_url: str | None = None
  published: str = ""
  cited_in: list[str] = field(default_factory=list)
  doi: str = ""
  affiliations: dict[str, list[str]] = field(default_factory=dict)

  def __post_init__(self) -> None:
    """Fold the id into the canonical form and move the raw DOI into doi (normalisation at the entry point).

    If the notation differs between ledgers, the thread breaks (e.g. if the RAG source_id is 10.9999_x
    while papers.jsonl keeps 10.9999/x, they cannot be linked as the same paper).
    Ids coming from outside are folded here, exactly once.
    """
    raw = str(self.id or "")
    if not self.doi and node_id.looks_like_doi(raw):
      self.doi = raw
    self.id = node_id.to_node_id(raw)

  def to_dict(self) -> dict:
    return asdict(self)


def _get(url: str, params: dict | None = None, headers: dict | None = None) -> httpx.Response:
  """Shared helper that sends a GET request and retries transient failures.

  Connection errors, timeouts and 5xx are retried, up to max_retries times
  with exponential backoff. 4xx is converted at once to PaperFetchError and raised
  (retrying would not help). headers is used for authentication (Elsevier's API key) etc.
  """
  max_retries = PaperFetchError().max_retries
  last_error: Exception | None = None
  for attempt in range(max_retries):
    try:
      resp = httpx.get(url, params=params, headers=headers, timeout=config.PAPER_FETCH_TIMEOUT)
      resp.raise_for_status()
      return resp
    except httpx.HTTPStatusError as e:
      status = e.response.status_code
      if status < 500:
        raise PaperFetchError(f"HTTP {status} from {url}", additional_info=str(e))
      last_error = e
    except (httpx.TimeoutException, httpx.TransportError) as e:
      last_error = e
    logger.warning("Paper fetch attempt %d/%d failed: %s", attempt + 1, max_retries, last_error)
    time.sleep(_RETRY_BACKOFF_BASE * (2 ** attempt))
  raise PaperFetchError(f"Failed to fetch {url} after {max_retries} attempts",
                        additional_info=str(last_error))


def _put_json(url: str, json_body: object, headers: dict | None = None) -> httpx.Response:
  """Shared helper that PUTs JSON and retries transient failures.

  Provided because ScienceDirect Search API V2 requires PUT with a JSON body (a GET version also exists, but
  the V2 response has authors, DOI and journal name structured and is easier to handle). 5xx is retried,
  4xx is converted at once to PaperFetchError.
  """
  max_retries = PaperFetchError().max_retries
  last_error: Exception | None = None
  for attempt in range(max_retries):
    try:
      resp = httpx.put(url, json=json_body, headers=headers,
                       timeout=config.PAPER_FETCH_TIMEOUT)
      if resp.status_code >= 500:
        last_error = httpx.HTTPStatusError(
          f"HTTP {resp.status_code}", request=resp.request, response=resp)
      elif resp.status_code >= 400:
        raise PaperFetchError(f"HTTP {resp.status_code} from {url}",
                              additional_info=resp.text[:200])
      else:
        return resp
    except (httpx.TimeoutException, httpx.TransportError) as e:
      last_error = e
    logger.warning("Paper put attempt %d/%d failed: %s", attempt + 1, max_retries, last_error)
    time.sleep(_RETRY_BACKOFF_BASE * (2 ** attempt))
  raise PaperFetchError(f"Failed to put {url} after {max_retries} attempts",
                        additional_info=str(last_error))


def _els_headers(accept: str = "application/json") -> dict[str, str]:
  """Authentication headers shared by the Elsevier APIs (Scopus / ScienceDirect).

  The key is ELSEVIER_API_KEY (SCOPUS_API_KEY is reused if unset). Off campus, an
  Institutional Token is added with X-ELS-Insttoken. accept switches the body format
  (ScienceDirect full text with "text/plain" returns already-extracted text).
  """
  h = {"X-ELS-APIKey": config.ELSEVIER_API_KEY, "Accept": accept}
  if config.SCOPUS_INSTTOKEN:
    h["X-ELS-Insttoken"] = config.SCOPUS_INSTTOKEN
  return h


def scopus_abstract(doi: str) -> str:
  """Return the abstract of a DOI via the Scopus Abstract Retrieval API (empty string if unavailable)."""
  if not config.SCOPUS_API_KEY or not doi:
    return ""
  try:
    r = _get(f"{config.SCOPUS_ABSTRACT_URL}/{doi}", params={"httpAccept": "application/json"},
             headers=_els_headers())
    cd = ((r.json() or {}).get("abstracts-retrieval-response") or {}).get("coredata") or {}
    return re.sub(r"\s+", " ", (cd.get("dc:description") or "")).strip()
  except PaperFetchError as e:
    logger.info("Scopus abstract failed (%s): %s", doi, e)
    return ""


def search_scopus(query: str, max_results: int = config.PAPER_FETCH_MAX_RESULTS,
                  with_abstract: bool = True) -> list[Paper]:
  """Search bibliographic data with the Scopus Search API (TITLE-ABS-KEY) and return Papers (for discovery; used when "scopus" is in sources).

  Wide coverage of metallic materials and reliably returns DOIs. The Search API does not return abstracts or full
  text, so with with_abstract=True the abstracts are filled in per DOI with the Abstract Retrieval API. Scopus does
  not provide PDFs, so pdf_url is None.
  """
  if not config.SCOPUS_API_KEY:
    return []
  params = {
    "query": f"TITLE-ABS-KEY({query})", "count": max_results,
    "field": "dc:title,dc:creator,prism:doi,prism:publicationName,prism:coverDate,openaccess",
  }
  resp = _get(config.SCOPUS_SEARCH_URL, params=params, headers=_els_headers())
  entries = ((resp.json() or {}).get("search-results") or {}).get("entry") or []
  papers: list[Paper] = []
  for e in entries:
    doi = (e.get("prism:doi") or "").strip()
    if not doi:
      continue
    papers.append(Paper(
      id=doi,
      title=(e.get("dc:title") or doi).strip(),
      authors=[e["dc:creator"]] if e.get("dc:creator") else [],
      abstract=scopus_abstract(doi) if with_abstract else "",
      source="scopus",
      url=f"https://doi.org/{doi}",
      pdf_url=None,
      published=(e.get("prism:coverDate") or "")[:4],
    ))
  return papers


def sciencedirect_abstract(pii: str) -> str:
  """Return the abstract of a PII via the ScienceDirect Article Retrieval API (empty string if unavailable).

  The Search API V2 response contains no abstract, so it is fetched per PII only for the papers that need it.
  """
  if not config.ELSEVIER_API_KEY or not pii:
    return ""
  try:
    resp = _get(f"{config.SCIENCEDIRECT_ARTICLE_URL}/{pii}", headers=_els_headers())
    core = ((resp.json() or {}).get("full-text-retrieval-response") or {}).get("coredata") or {}
    return re.sub(r"\s+", " ", (core.get("dc:description") or "")).strip()
  except PaperFetchError as e:
    logger.info("ScienceDirect abstract failed (%s): %s", pii, e)
    return ""


def search_sciencedirect(query: str, max_results: int = config.PAPER_FETCH_MAX_RESULTS,
                         with_abstract: bool = True) -> list[Paper]:
  """Search Elsevier journals with the ScienceDirect Search API V2 and return Papers (the default source).

  Covers Elsevier journals. The Article Retrieval API URL of each article is put in `pdf_url` (it is not a PDF;
  the full text can be fetched from it by PII within an institutional subscription, but the tools of this
  repository do not fetch it).

  Only articles with a DOI are returned (to align the deduplication id with the DOI).
  """
  if not config.ELSEVIER_API_KEY:
    return []
  resp = _put_json(
    config.SCIENCEDIRECT_SEARCH_URL,
    {"qs": query, "display": {"show": max_results, "offset": 0}},
    headers={**_els_headers(), "Content-Type": "application/json"},
  )
  papers: list[Paper] = []
  for e in (resp.json() or {}).get("results") or []:
    doi = (e.get("doi") or "").strip()
    pii = (e.get("pii") or "").strip()
    if not doi:
      continue
    authors = [a.get("name", "") for a in (e.get("authors") or []) if a.get("name")]
    papers.append(Paper(
      id=doi,
      title=(e.get("title") or doi).strip(),
      authors=authors,
      abstract=sciencedirect_abstract(pii) if (with_abstract and pii) else "",
      source="sciencedirect",
      url=f"https://doi.org/{doi}",
      pdf_url=f"{config.SCIENCEDIRECT_ARTICLE_URL}/{pii}" if pii else None,
      published=(e.get("publicationDate") or "")[:4],
    ))
  return papers


_ARXIV_ID_RE = re.compile(r"^(?:[a-z-]+(?:\.[a-z-]+)?[/_])?\d{4}[.\d]*?(v\d+)$", re.IGNORECASE)


def normalize_paper_id(raw: str) -> str:
  """Normalise a paper id so that the same paper from different sources can be matched.

  An arXiv paper appears as a bare arXiv id (e.g. 2401.99999v2) in Zotero's archiveID and in DOI form
  (10.48550/arXiv.2401.99999, without version) in the DOI field, so a naive comparison cannot
  detect duplicates. DOI-form arXiv ids are folded into the bare arXiv id, and the version suffix (vN)
  of arXiv ids is dropped. DOIs are case-insensitive by convention, so they are lowercased.

  **Separator variants in DOIs (/ and _) are also folded.** This lets the same paper be recognised even when
  the ledger keeps the raw DOI and RAG keeps a form usable as a file name.
  """
  pid = (raw or "").strip()
  low = pid.lower()
  doi_low = node_id.to_node_id(low) if low.startswith("10.") else low
  prefix = "10.48550_arxiv."
  if doi_low.startswith(prefix):
    pid = doi_low[len(prefix):]
  elif low.startswith("10."):
    return doi_low
  m = _ARXIV_ID_RE.match(pid)
  if m:
    pid = pid[: -len(m.group(1))]
  return node_id.to_node_id(pid)


def zotero_item_to_paper(item: dict) -> Paper | None:
  """Convert a Zotero API item (one JSON record) into a Paper.

  Excluded itemTypes (config.ZOTERO_EXCLUDED_ITEM_TYPES) and items without a title return
  None. The id is chosen in this order: DOI (arXiv DOIs normalised to the bare arXiv id) -> the arXiv id in
  archiveID -> zotero:<key> (stored as zotero_<key>, the canonical form of node_id).
  """
  data = item.get("data") or {}
  item_type = data.get("itemType", "")
  if item_type in config.ZOTERO_EXCLUDED_ITEM_TYPES:
    return None
  title = (data.get("title") or "").strip()
  if not title:
    return None
  authors = [
    " ".join(p for p in (c.get("firstName"), c.get("lastName")) if p).strip()
    or c.get("name", "")
    for c in data.get("creators", [])
    if c.get("creatorType") == "author"
  ]
  doi = (data.get("DOI") or "").strip()
  archive_id = (data.get("archiveID") or "").strip()
  url = (data.get("url") or "").strip()
  if doi:
    paper_id = normalize_paper_id(doi)
  elif archive_id.lower().startswith("arxiv:"):
    paper_id = archive_id.split(":", 1)[1]
  else:
    paper_id = f"zotero:{item.get('key', '')}"
  return Paper(
    id=paper_id,
    title=title,
    authors=[a for a in authors if a],
    abstract=(data.get("abstractNote") or "").strip(),
    source="zotero",
    url=url or (f"https://doi.org/{doi}" if doi else ""),
    pdf_url=None,
    published=str(data.get("date") or ""),
    doi=doi,
  )


def search_zotero(
  query: str, max_results: int = config.PAPER_FETCH_MAX_RESULTS
) -> list[Paper]:
  """Full-text search of the library through the Zotero local API (localhost:23119, no authentication).

  The desktop app must be running. Notes, annotations and attachments
  (config.ZOTERO_EXCLUDED_ITEM_TYPES) are excluded, because they may contain the user's own
  experimental analysis, which should not enter a literature search.
  Local PDF attachments cannot be fetched by URL, so pdf_url=None.
  """
  params = {
    "q": query,
    "qmode": "everything",
    "limit": max_results,
    "format": "json",
    "itemType": "-attachment",
  }
  resp = _get(config.ZOTERO_LOCAL_API_URL, params=params)
  items = resp.json()
  papers: list[Paper] = []
  for item in items:
    paper = zotero_item_to_paper(item)
    if paper is not None:
      papers.append(paper)
  return papers

