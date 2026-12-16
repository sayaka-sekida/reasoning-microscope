"""
Module that holds all configuration values in one place.

Every location is placed under the environment variable RM_HOME (default: the home folder).
  RM_HOME/input/  things people write (the specimen ledger, domain-knowledge topics, the composition table)
  RM_HOME/store/  the database that the tools search (the document list and texts, the measurement ledger,
                  the experiment insights, the search index). It is built outside this release; examples/ has a small one.
API keys for the literature services (search_papers) are given through environment variables (.env.example).
"""

import os
from pathlib import Path

# The top folder of the repository, when the package is installed with pip install -e (otherwise a folder inside
# the virtual environment, where no .env or condition_list exists)
_REPO = Path(__file__).resolve().parents[2]

try:
  from dotenv import load_dotenv

  # .env in the folder where the server is started, then .env in the repository
  load_dotenv(Path.cwd() / ".env", override=False)
  load_dotenv(_REPO / ".env", override=False)
except ImportError:
  pass

_HOME = Path(os.environ.get("RM_HOME") or Path.home()).as_posix()

INPUT_DIR = Path(f"{_HOME}/input")
STORE_DIR = Path(f"{_HOME}/store")

MANAGEMENT_DIR = STORE_DIR / "management"

# The experiment ledger of the paper; RM_EXP_LIST changes it
DEFAULT_EXP_LIST_FILE = Path(os.environ.get("RM_EXP_LIST") or _REPO / "condition_list" / "exp_list.xlsx")


def exp_list_hint() -> str:
  """What to do when the experiment list is missing (the same words for every tool)."""
  if os.environ.get("RM_EXP_LIST"):
    return "RM_EXP_LIST points here"
  if not (_REPO / "pyproject.toml").exists():
    return "the package is not installed from the repository with pip install -e, so set RM_EXP_LIST"
  return "set RM_EXP_LIST"

MCP_HOST = "127.0.0.1"
LAB_MCP_PORT = int(os.environ.get("MCP_PORT") or 8000)
MCP_ALLOWED_HOSTS = ["127.0.0.1:*", "[::1]:*", "localhost:*"]
MCP_ALLOWED_ORIGINS = [f"http://{h}" for h in MCP_ALLOWED_HOSTS]

EPMA_MCP_PORT = int(os.environ.get("EPMA_MCP_PORT") or 8002)
THERMO_MCP_PORT = int(os.environ.get("THERMO_MCP_PORT") or 8001)
EPMA_BACKEND = os.environ.get("EPMA_BACKEND", "")
THERMO_BACKEND = os.environ.get("THERMO_BACKEND", "")
COMPOSITIONS_FILE = INPUT_DIR / "compositions.xlsx"


PAPERS_META_FILE = STORE_DIR / "papers.jsonl"

PAPER_FETCH_TIMEOUT: float = 30.0
PAPER_FETCH_MAX_RESULTS: int = 50
LITERATURE_SOURCES: str = os.environ.get("LITERATURE_SOURCES", "")

ZOTERO_LOCAL_API_URL: str = "http://localhost:23119/api/users/0/items"

ZOTERO_EXCLUDED_ITEM_TYPES: frozenset[str] = frozenset(
  {"note", "annotation", "attachment"}
)

SCOPUS_SEARCH_URL: str = "https://api.elsevier.com/content/search/scopus"

SCOPUS_ABSTRACT_URL: str = "https://api.elsevier.com/content/abstract/doi"
SCOPUS_API_KEY: str = os.environ.get("SCOPUS_API_KEY", "")
SCOPUS_INSTTOKEN: str = os.environ.get("SCOPUS_INSTTOKEN", "")

SCIENCEDIRECT_SEARCH_URL: str = "https://api.elsevier.com/content/search/sciencedirect"
SCIENCEDIRECT_ARTICLE_URL: str = "https://api.elsevier.com/content/article/pii"
ELSEVIER_API_KEY: str = os.environ.get("ELSEVIER_API_KEY", "") or SCOPUS_API_KEY

DOCUMENT_SOURCE        = "document"

FIGURES_MANIFEST_FILE  = STORE_DIR / "figures" / "figures.jsonl"

MEASUREMENTS_DIR        = STORE_DIR / "measurement_ledger"
MEASUREMENTS_DB_FILE    = MEASUREMENTS_DIR / "measurements.sqlite"

SPECIMEN_LEDGER_FILE = INPUT_DIR / "specimens.json"

CHROMA_DIR      = STORE_DIR / "chroma"
EMBEDDING_MODEL = "intfloat/multilingual-e5-small"
RAG_TOP_K: int  = 5

RAG_RERANK: bool       = False
RERANK_MODEL           = "BAAI/bge-reranker-v2-m3"
RAG_RERANK_CANDIDATES: int = 30

DECISION_LOG_DIR = STORE_DIR / "decision_log"
LEDGER_DB        = STORE_DIR / "ledger.db"
KNOWLEDGE_MD_DIR = INPUT_DIR / "topics"
INSIGHTS_FILE    = STORE_DIR / "experiment_insights.jsonl"

