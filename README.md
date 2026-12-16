# Reasoning microscope: code release

[日本語](README.ja.md)

This repository holds the code of the system described in the paper *An autonomous reasoning microscope with two decades of steel research knowledge examines metallurgical mechanisms*. In the system, an AI agent (Claude Code, Anthropic's coding agent) observes steel specimens with a field-emission electron probe microanalyser (FE-EPMA) and explains the metallurgical mechanisms behind what it observes. The agent searches a knowledge base built from papers and measurement data, and uses what it finds as the grounds of its reasoning.

The repository contains two parts:

- three MCP (Model Context Protocol) servers, which give the agent its MCP tools for searching the knowledge base (fully implemented), for operating the FE-EPMA and for thermodynamic calculations. The thermodynamic MCP tools include the implementation used in the paper, which runs Thermo-Calc through TC-Python. The instrument MCP tools implement their names, arguments and descriptions; you write the code that operates the instrument. Without an implementation, a dummy answers, and the EPMA dummy also checks the order of the procedure;
- the observation protocol and the instrument operating procedure that were given to the agent.

## What is included

| Folder | Contents |
|---|---|
| `src/reasoning_microscope/core/` | The MCP server (`mcp_server.py`) and its 14 search MCP tools. |
| `src/reasoning_microscope/research/` | The search of external literature services (`search_papers`) and of the measurement ledger. |
| `src/reasoning_microscope/measure/` | Reading the measurement ledger. `store.py` records the layout of the ledger (`SCHEMA`), and `specimen.py` the format of the specimen ledger. |
| `src/reasoning_microscope/infra/` | Searching the retrieval index (a Chroma vector database for semantic search), the practical knowledge notes and the experiment insights, and the knowledge graph (`knowledge_links.py`). |
| `src/reasoning_microscope/instruments/` | Templates of the MCP tools for operating the FE-EPMA (`epma/`) and for thermodynamic calculations (`thermo/`). Each is a class that fixes the names, arguments and descriptions of the MCP tools the agent used in the paper. Inherit the class and write the code that calls your own instrument or calculation software, and the agent can use the MCP tools as in the paper. `thermo/tcpython.py` is the implementation of the thermodynamic MCP tools used in the paper (Thermo-Calc through TC-Python); there is no such implementation for the instrument. Without that code, the MCP tools run with a dummy: the EPMA dummy returns fixed values, and the thermodynamic dummy answers that no calculation was done. |
| `agent/` | The observation protocol and the instrument operating procedure. |
| `examples/` | A sample database made from synthetic data (two fictitious documents and a fictitious reference they cite, one synthetic EBSD measurement, one specimen, one topic and one experiment insight). |
| `condition_list/exp_list.xlsx` | The heat-treatment conditions and measured properties of the three tempered SCM435 steel specimens examined in the paper. The columns are `ExpID`, `ExpDate`, `SampleDate`, `SampleNo`, `SampleName`, `NotchDepth(um)`, `Temperature-1(degC)` and `time-1(s)`, followed by the measured properties (the unit in parentheses). `query_experiments`, `get_experiment_results` and the node `exp:<ExpID>` read it. |

## What is not included

- **The EBSD analysis.** It is released as a separate library, [`ebsdkit`](https://github.com/sayaka-sekida/ebsdkit). The prior-austenite orientation reconstruction is not included in it.
- **SEM/EPMA control.** The code that operates the FE-EPMA uses the manufacturer's external control interface, which is covered by a non-disclosure agreement. This code is not included. Instead, a template that fixes the names, arguments and descriptions of the MCP tools the agent uses (`src/reasoning_microscope/instruments/epma/`) is included; implement the code that operates your instrument and plug it in.
- **Thermodynamic MCP tools that the agent did not call in the paper.** The laboratory's server has 42 of them, including DICTRA diffusion simulations; only the 11 the agent called are included (`src/reasoning_microscope/instruments/thermo/tcpython.py`). They need Thermo-Calc with licences for TC-Python, the databases (the paper used TCFE12 and MOBFE7) and, for `precipitation_isothermal`, TC-PRISMA.
- **Data.**
  - Measurement data and the ledgers are available from the corresponding author on reasonable request (see Data availability in the paper).

## Requirements

- Windows 11 and Python 3.13. Some paths in the code assume Windows conventions.
- Claude Code, or another MCP client, to act as the agent.
- Long paths enabled. By default Windows cannot handle paths longer than 260 characters, and `pip install` can fail while unpacking a dependency into the virtual environment. Run the command below in PowerShell as administrator, or create the virtual environment at a short path such as `C:\rm\.venv`. If `pip install -e` still fails with `[WinError 3]` while building the wheel, set `TMP` and `TEMP` to a short folder (for example `C:\rm\tmp`) for that command: pip builds the package in the temporary folder.

```powershell
New-ItemProperty -Path "HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem" -Name LongPathsEnabled -Value 1 -PropertyType DWORD -Force
```

Install the package with the retrieval index option (`rag`):

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[rag]"
```

Install with `-e` (editable) as shown. The server then finds `.env` and the experiment ledger `condition_list/exp_list.xlsx` in this folder. Without `-e`, put `.env` in the folder where you start the server and set `RM_EXP_LIST` to the path of `exp_list.xlsx`.

The virtual environment takes about 2 GB, mostly PyTorch. The optional re-scoring of search results (`rerank=True` of `semantic_search_knowledge`) downloads a further model (`BAAI/bge-reranker-v2-m3`, about 2 GB) on first use. The first search downloads the embedding model (a model that turns text into numerical vectors; `intfloat/multilingual-e5-small`, about 470 MB) from Hugging Face.

## Configuration

Set one environment variable, `RM_HOME`, to the folder that holds the database. If `RM_HOME` is not set, your home folder is used. To try the example, copy `examples/` to a folder of your own and point `RM_HOME` at the copy:

```powershell
Copy-Item -Recurse examples C:\rm_example
$env:RM_HOME = "C:\rm_example"
```

`RM_HOME` has two folders. The MCP tools read them and add, change or delete nothing in them. (Chroma itself writes in `store/chroma/` whenever it opens it: lock records, and its vector files, which it builds on the first open of the example. The entries stay the same.)

| Location | Contents |
|---|---|
| `input/specimens.json` | The specimen ledger: the composition, heat treatment, preparation and measurement conditions of each specimen → [`input/specimens.json`](#inputspecimensjson) |
| `input/topics/` | Notes on your field as Markdown files, one file per topic (`get_domain_knowledge_tool`) |
| `input/compositions.xlsx` | Optional. The table from which the thermodynamic MCP tools look up a composition by lot number (`sample_lot_no`). Its columns are `SampleLotNo` and, for each element, `<El>_Max` and `<El>_Min` (wt%). The mean of the maximum and minimum is used; Fe is the balance and is not listed |
| `store/papers.jsonl` | One JSON record per document → [Fields the MCP tools read](#fields-the-mcp-tools-read) |
| `store/text/<id>.txt` | The full text of each document (kept as the source of the passages; the MCP tools read the passages in `store/chroma/`) |
| `store/figures/figures.jsonl` | Optional. One record per figure: `figure_id` and the `doc_id` of its document |
| `store/measurement_ledger/measurements.sqlite` | The measurement ledger: one row per measurement, with the instrument conditions, the links to a document and a specimen, and the features computed from the data. The tables and columns are given in `SCHEMA` in `src/reasoning_microscope/measure/store.py`; `elements` is written as comma-separated element symbols (`Fe,Mn`; a leading and a trailing comma, as in `,Fe,Mn,`, are also accepted) |
| `store/experiment_insights.jsonl` | Optional. One JSON record per experiment insight → [Fields the MCP tools read](#fields-the-mcp-tools-read) |
| `store/theme_links.json` | Optional. Documents that work on similar themes (used by `get_related`) → [Fields the MCP tools read](#fields-the-mcp-tools-read) |
| `store/chroma/` | The retrieval index → [Fields the MCP tools read](#fields-the-mcp-tools-read) |

The experiment and person nodes of the knowledge graph (`exp:`, `person:`) also read stores of the laboratory's system that are not released: the experiment ledger `store/ledger.db`, the experiment files `store/management/<uuid>.h5`, the decision logs `store/decision_log/` and the person ledger `store/persons.json`. Without them those nodes report the missing store in `degraded`, and the other nodes work.

The literature services that `search_papers` searches are Elsevier (ScienceDirect and Scopus) and a running Zotero. Copy `.env.example` to `.env` and fill in the keys of the services you use. An environment variable of the same name takes precedence over the value in `.env`.

You can add other literature services. Write a class that inherits `LiteratureSource` in `src/reasoning_microscope/research/literature_sources.py`, give it a name (`name`) and a search method (`search`). Name the class in the environment variable `LITERATURE_SOURCES` as `package.module:Class`, and its name can then be passed in `sources` of `search_papers`. Separate several classes with commas. Place the module in the top folder of the repository, or anywhere on `PYTHONPATH`.

```python
# my_sources.py (placed in the top folder of the repository)
from reasoning_microscope.research.literature_sources import LiteratureSource
from reasoning_microscope.research.paper_search import Paper


class MyIndex(LiteratureSource):
  name = "myindex"

  def search(self, query, max_results):
    hits = my_index_api(query, max_results)  # your code that calls the service
    return [Paper(id=h["doi"], title=h["title"], authors=h["authors"], abstract="", source=self.name,
                  url=h["url"], pdf_url=h.get("pdf_url"), published=h["year"]) for h in hits]
```

```powershell
$env:LITERATURE_SOURCES = "my_sources:MyIndex"
```

## Fields the MCP tools read

`examples/` holds a complete example; the samples below are shortened from it.

### `input/specimens.json`

A JSON list with one entry per specimen. Write `specimen_id` as `<doc_id>#<name of the specimen>`, the same way as the specimen IDs of the measurement ledger. All fields are described in `src/reasoning_microscope/measure/specimen.py`. `folder_patterns` and `naming_rule` in the example were used when the measurements were linked to specimens; the MCP tools do not read them.

```json
[{"specimen_id": "2021_ExampleJA_Yamada#synthetic_bcc", "doc_id": "2021_ExampleJA_Yamada",
  "name": "synthetic_bcc", "composition": "Fe-0.2C-1.5Mn", "form": "hot-rolled plate",
  "treatments": [{"seq": 1, "kind": "austenitising", "temperature_c": 900, "time_s": 600, "cooling": "water quench"},
                 {"seq": 2, "kind": "tempering", "temperature_c": 600, "time_s": 3600, "cooling": "water quench"}],
  "preparation": {"polishing": "colloidal silica", "surface": "TD plane"},
  "measurement_plans": [{"technique": "EBSD", "step_um": 0.5, "accel_kv": 20}],
  "status": "confirmed"}]
```

### `store/papers.jsonl`

One document per line. `id` is the document ID, written the same way in the measurement ledger and `theme_links.json` (a DOI's `/` and similar characters become `_`; the rule is `to_node_id` in `src/reasoning_microscope/infra/node_id.py`). A document whose `source` is `"document"` is your own, and its authors become `person:` nodes; any other value (such as `"crossref"`) marks a cited reference, whose authors become `author:` nodes. `url` and `pdf_url` are returned, never opened.

```json
{"id": "2019_ExampleJB_Suzuki", "title": "Synthetic example document: ...", "authors": ["Jiro Sample"],
 "abstract": "", "source": "document", "url": "", "pdf_url": null, "published": "2019",
 "doi": "", "cited_in": [], "affiliations": {}}
```

### `store/experiment_insights.jsonl` (optional)

One insight per line. `source_exp_ids` are the ExpIDs of the supporting experiments. A retraction is a separate line with `kind` `"retraction"`; the retracted insight is left out of the links, and search hits of it carry `retracted` and `retracted_reason`. Lines that are not valid JSON are skipped and named by line number in `degraded`.

```json
{"id": "027495e1...", "kind": "finding", "finding": "In the synthetic example, KAM ... decreased ...",
 "tags": ["KAM", "tempering"], "source_exp_ids": ["25", "35"], "timestamp": "2026-12-15T17:55:47",
 "evidence": {"source": "synthetic example"}, "confidence": 0.5}
{"id": "r1", "kind": "retraction", "target_id": "027495e1...", "reason": "...", "timestamp": "..."}
```

### `store/theme_links.json` (optional)

Documents that work on similar themes. A link written in one direction is read in both. Other fields of an entry are returned as they are.

```json
{"links": {"2019_ExampleJB_Suzuki": [{"node": "2021_ExampleJA_Yamada", "kind": "centroid", "score": 0.91}]}}
```

### `input/topics/*.md`

One Markdown file per topic. The YAML header is optional and becomes links of `get_related` (`related_by` and `superseded_by` in the other direction). Write each entry as text, and put an ID that contains `: ` in single quotes (`'...'`; in double quotes, `\` starts an escape). A header that cannot be read, entries that are not text and names of topics that do not exist are ignored and named in `degraded`.

```markdown
---
title: Example instrument notes
related: [other_topic]
supersedes: [old_topic]
references: [2021_ExampleJA_Yamada]
---
# Example instrument notes
...
```

### `store/chroma/`

A Chroma collection named `domain_knowledge` with cosine distance. Each text is embedded with `intfloat/multilingual-e5-small` after `passage: ` is put in front of it (the stored text has no prefix). The metadata of a chunk looks like this:

```json
{"kind": "paper", "source_id": "2019_ExampleJB_Suzuki", "title": "Synthetic example document: ...",
 "license_tier": "internal"}
```

- `kind`: `paper`, `report`, `topic`, `insight`, `figure` or `measurement`.
- `source_id`: a document ID, topic name, insight ID, figure ID or the `session_key` of the measurement ledger.
- Only where they apply: `doc_id`, `member_folder` (the measurement folder, also read as `person:<last part>`), and `image_path` or `preview_path`.
- `license_tier`: `open` (may be given to anyone), `publisher` (full text under a subscription), `internal` (within the organization) or `restricted` (restricted by contract).
- Other keys (such as `chunk` and `source_kind` in the example) are returned as they are and not read.

### `store/measurement_ledger/measurements.sqlite`

The tables and columns are in `SCHEMA` of `src/reasoning_microscope/measure/store.py`. `search_measurements(member_folder=...)` matches a folder written with its parents (`groupX/member_y`) exactly, and a bare name (`member_y`) also as the last part of a folder; the node `person:` follows the same rule. A person node joins documents and measurements only when an author's name equals the last part of a measurement folder (the laboratory's person ledger, which is not included, joined them otherwise; in the example they do not match). `source_path` points to the original file, which the MCP tools do not open (the example does not ship it). Whether a feature may be compared across measurement conditions is decided by `POOLABILITY` in `src/reasoning_microscope/research/measure_search.py`.

## Running the server

Start the MCP server:

```powershell
python -m reasoning_microscope.core.mcp_server
```

The server listens on `http://127.0.0.1:8000/mcp` and accepts connections from the same computer only. To connect Claude Code, copy `.mcp.json.example` to `.mcp.json` in the folder where you start Claude Code. If the port is used by another application, change it with the environment variable `MCP_PORT` (`EPMA_MCP_PORT` for `epma-local`, `THERMO_MCP_PORT` for `tc-local`) and change the URL in `.mcp.json` to match.

The servers for FE-EPMA operation and thermodynamic calculations are started separately (`epma-local` listens on port 8002 and `tc-local` on port 8001):

```powershell
python -m reasoning_microscope.instruments.epma.server
python -m reasoning_microscope.instruments.thermo.server
```

To supply the implementation, write a class that inherits `EpmaBackend` or `ThermoBackend` (in `interface.py` of each folder), implement the methods of the MCP tools you use, and name the class in the environment variable `EPMA_BACKEND` or `THERMO_BACKEND` as `package.module:Class`. Without one, the server starts with a dummy and the instrument is not operated. MCP tools that are not implemented answer that they are not implemented. When no composition is given, the thermodynamic MCP tools look up the composition of `sample_lot_no` in `input/compositions.xlsx`. If the table or the lot is missing, they warn and use an approximate composition of the SCM435 steel in the paper.

For example, to implement only the probe-current setting and the chamber status, write a class like the one below (`MyInstrumentClient` stands for your own code that operates the instrument):

```python
# my_epma.py (placed in the top folder of the repository)
from reasoning_microscope.instruments.epma.interface import EpmaBackend

from my_instrument import MyInstrumentClient


class MyEpma(EpmaBackend):
  def __init__(self):
    self.client = MyInstrumentClient()

  def get_chamber_status(self):
    return {"vacuum_state": self.client.vacuum_state(), "observation_on": self.client.beam_on()}

  def set_probe_current(self, target_a, wait=True):
    # Reject in the implementation what the description says is refused before reaching the instrument
    if not 1e-12 <= target_a <= 1e-5:
      return {"error": f"target_a {target_a} is out of range [1e-12, 1e-5] (unit: A)"}
    self.client.set_probe_current(target_a)
    return {"target_a": target_a, "probe_current_a": self.client.probe_current()}
```

Keep the method names and arguments as in `interface.py`, and return a dict. Report failures as `{"error": "..."}` rather than raising, so that the agent can read them and decide what to do next. Then start the server with your class:

```powershell
$env:EPMA_BACKEND = "my_epma:MyEpma"
python -m reasoning_microscope.instruments.epma.server
```

Thermodynamic calculations work the same way: name a class that inherits `ThermoBackend` in `THERMO_BACKEND`. To use the Thermo-Calc implementation of the paper, install TC-Python into the Python environment of the server and set

```powershell
$env:THERMO_BACKEND = "reasoning_microscope.instruments.thermo.tcpython:TcPythonBackend"
python -m reasoning_microscope.instruments.thermo.server
```

## Citation

See `CITATION.cff`.

## Licence

MIT License; see `LICENSE`. The library [`ebsdkit`](https://github.com/sayaka-sekida/ebsdkit) is also under the MIT License.
