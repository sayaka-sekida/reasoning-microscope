# Reasoning microscope: 公開コード

[English](README.md)

このリポジトリには、論文 *An autonomous reasoning microscope with two decades of steel research knowledge examines metallurgical mechanisms* で述べたシステムのコードを収めています。このシステムでは、AI エージェント(Claude Code。Anthropic のコーディング用エージェント)が、電界放出形電子プローブマイクロアナライザ(FE-EPMA)で試料の観察と課題に応じた考察を行います。エージェントは論文・測定データから作った知識ベースを検索して推論の根拠にします。

リポジトリは次の 2 つからなります。

- MCP(Model Context Protocol) サーバー 3 つ。知識ベースの検索、FE-EPMA の操作、熱力学計算の MCP ツールをエージェントに渡します。熱力学計算の MCP ツールは、論文で使った実装(TC-Python を通して Thermo-Calc で計算する)も含みます。装置の MCP ツールは名前・引数・説明文までを実装し、装置制御の処理は利用者の実験環境に応じて利用者が書きます。
- エージェントに渡した観察手順書と装置の操作手順書。

## 含まれるもの

| フォルダ | 内容 |
|---|---|
| `src/reasoning_microscope/core/` | MCP サーバー(`mcp_server.py`)と 14 本の検索の MCP ツール。 |
| `src/reasoning_microscope/research/` | 外部の文献サービスの検索(`search_papers`)と測定台帳の検索。 |
| `src/reasoning_microscope/measure/` | 測定台帳の読み取り。`store.py` に台帳の構成(`SCHEMA`)を、`specimen.py` に試料台帳の書式を記しています。 |
| `src/reasoning_microscope/infra/` | 検索索引(意味検索のための Chroma ベクトルデータベース)、実務知識ノート、実験知見の検索と、知識グラフ(`knowledge_links.py`)。 |
| `src/reasoning_microscope/instruments/` | FE-EPMA の操作(`epma/`)と熱力学計算(`thermo/`)の MCP ツールの型。論文でエージェントが使った MCP ツールの名前・引数・説明文を決めたクラスです。利用者がこのクラスを継承して、手元の装置や計算ソフトを呼ぶ処理を書くと、MCP ツールとしてエージェントから使えます。`thermo/tcpython.py` は、論文で使った熱力学計算の MCP ツールの実装(TC-Python を通して Thermo-Calc で計算する)です。装置の実装は含みません。 |
| `agent/` | エージェントに渡した観察の手順書と装置の操作手順書。 |
| `examples/` | 合成データで作ったデータベースのサンプル(架空の文書 2 件とそれが引く架空の文献 1 件、合成の EBSD 測定 1 件、試料 1 件、トピック 1 件、実験知見 1 件)。 |
| `condition_list/exp_list.xlsx` | 論文で調べた焼戻し SCM435 鋼 3 試料の熱処理条件と測定した特性。列は `ExpID`、`ExpDate`、`SampleDate`、`SampleNo`、`SampleName`、`NotchDepth(um)`、`Temperature-1(degC)`、`time-1(s)` と、測定した特性(括弧内は単位)です。`query_experiments`、`get_experiment_results` と、ノード `exp:<ExpID>` が読みます。 |

## 含まないもの

- **EBSD の解析。** 別のライブラリ [`ebsdkit`](https://github.com/sayaka-sekida/ebsdkit) として公開します。旧オーステナイトの方位の再構築は含みません。
- **SEM/EPMA の制御。** FE-EPMA を操作するコードは、機密保持契約の対象であるメーカーの外部制御インターフェースを使います。このコードは含みません。代わりに、エージェントが使う MCP ツールの名前・引数・説明文を決めた型(`src/reasoning_microscope/instruments/epma/`)を含みます。装置を動かす処理は利用者が実装して差し込んでください。
- **論文でエージェントが呼ばなかった熱力学計算の MCP ツール。** 研究室のサーバーには DICTRA の拡散計算を含めて 42 本あります。含むのは、エージェントが呼んだ 11 本だけです(`src/reasoning_microscope/instruments/thermo/tcpython.py`)。動かすには、Thermo-Calc と、TC-Python、データベース(論文では TCFE12 と MOBFE7)、`precipitation_isothermal` には TC-PRISMA のライセンスが要ります。
- **データベース。**
  - 測定データとそれらをまとめたデータベースは、相応の理由があれば責任著者から提供します。

## 動作環境

- Windows 11 と Python 3.13。コードの一部のパスは Windows の書き方を前提にしています。
- エージェントとして動く Claude Code、またはほかの MCP クライアント。
- 長いパスを扱えること。Windows の既定では 260 文字を超えるパスを扱えず、`pip install` が仮想環境への依存パッケージの展開で失敗することがあります。管理者の PowerShell で次を実行するか、仮想環境を `C:\rm\.venv` のような短いパスに作ってください。それでも `pip install -e` が wheel の作成で `[WinError 3]` で失敗するときは、そのコマンドの間だけ `TMP` と `TEMP` を短いフォルダ(例 `C:\rm\tmp`)にしてください。pip は一時フォルダの中でパッケージを作ります。

```powershell
New-ItemProperty -Path "HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem" -Name LongPathsEnabled -Value 1 -PropertyType DWORD -Force
```

検索索引のオプション(`rag`)を付けてこのパッケージを入れます。

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[rag]"
```

上のとおり `-e`(編集可能な形)で入れてください。そうすると、サーバーはこのフォルダの `.env` と実験台帳 `condition_list/exp_list.xlsx` を見つけます。`-e` を付けずに入れたときは、サーバーを起動するフォルダに `.env` を置き、`RM_EXP_LIST` に `exp_list.xlsx` の場所を設定します。

仮想環境は約 2 GB になります(大半は PyTorch です)。検索結果の並べ替え(`semantic_search_knowledge` の `rerank=True`。使うときだけ)は、初めて使うときに別のモデル(`BAAI/bge-reranker-v2-m3`、約 2 GB)をダウンロードします。初めて検索するとき、埋め込みモデル(文章を数値のベクトルに変えるモデル。`intfloat/multilingual-e5-small`、約 470 MB)を Hugging Face から自動でダウンロードします。

## 設定

環境変数 `RM_HOME` に、データベースを置くフォルダを 1 つ設定します。設定しなければホームフォルダを使います。例を試すときは、`examples/` を手元のフォルダに写し、`RM_HOME` をその写しに向けます。

```powershell
Copy-Item -Recurse examples C:\rm_example
$env:RM_HOME = "C:\rm_example"
```

`RM_HOME` の下には 2 つのフォルダがあります。MCP ツールはこれらを読むだけで、項目を足したり直したり消したりしません(`store/chroma/` には、Chroma 自身が開くたびにロックの記録を書き、ベクトルのファイルを保存します。例では、最初に開いたときにベクトルのファイルを作ります。中身の項目は変わりません)。

| 場所 | 内容 |
|---|---|
| `input/specimens.json` | 試料台帳。試料ごとの組成、熱処理、試料作製、測定条件 → [`input/specimens.json`](#inputspecimensjson) |
| `input/topics/` | 分野の実務知識ノートを Markdown ファイルで。1 トピック 1 ファイル(`get_domain_knowledge_tool`) |
| `input/compositions.xlsx` | 任意。熱力学計算の MCP ツールが試料のロット番号(`sample_lot_no`)から組成を引く表。列は `SampleLotNo` と、元素ごとの `<元素>_Max`・`<元素>_Min`(wt%)。最大と最小の平均を組成とし、Fe は残部として表に置きません |
| `store/papers.jsonl` | 1 文書 1 行の JSON → [MCP ツールが読む項目](#mcp-ツールが読む項目) |
| `store/text/<id>.txt` | 各文書の本文(断片の元として置きます。MCP ツールが読むのは `store/chroma/` の断片です) |
| `store/figures/figures.jsonl` | 任意。1 図 1 行で、`figure_id` とその図の文書の `doc_id` を持つ |
| `store/measurement_ledger/measurements.sqlite` | 測定台帳。1 測定 1 行で、装置の条件、文書と試料への紐付け、データから計算した特徴量を持つ。表と列は `src/reasoning_microscope/measure/store.py` の `SCHEMA`。`elements` は元素記号のカンマ区切り(`Fe,Mn`。`,Fe,Mn,` のように前後にカンマを付けてもよい) |
| `store/experiment_insights.jsonl` | 任意。1 知見 1 行の JSON → [MCP ツールが読む項目](#mcp-ツールが読む項目) |
| `store/theme_links.json` | 任意。テーマの近い文書どうしの対応(`get_related` が使う) → [MCP ツールが読む項目](#mcp-ツールが読む項目) |
| `store/chroma/` | 検索索引 → [MCP ツールが読む項目](#mcp-ツールが読む項目) |

知識グラフの実験と人のノード(`exp:`、`person:`)は、公開していない研究室のシステムの台帳も読みます。実験台帳 `store/ledger.db`、実験ファイル `store/management/<uuid>.h5`、決定ログ `store/decision_log/`、人の台帳 `store/persons.json` です。これらが無いと、そのノードは無い台帳を `degraded` に示し、ほかのノードは働きます。

`search_papers` が検索する文献サービスは、Elsevier(ScienceDirect と Scopus)と、起動中の Zotero です。`.env.example` を `.env` に写し、使うサービスのキーを書き込んでください。同じ名前の環境変数が設定されていると、`.env` の値よりそちらが使われます。

ほかの文献サービスは、利用者が足せます。`src/reasoning_microscope/research/literature_sources.py` の `LiteratureSource` を継承したクラスに、名前(`name`)と検索(`search`)を書きます。環境変数 `LITERATURE_SOURCES` にクラスを `パッケージ.モジュール:クラス` の形で指定すると、`search_papers` の `sources` にその名前を渡せるようになります。複数を足すときはカンマで区切ります。モジュールは、リポジトリの一番上のフォルダか、`PYTHONPATH` の通った場所に置きます。

```python
# my_sources.py(リポジトリの一番上のフォルダに置く)
from reasoning_microscope.research.literature_sources import LiteratureSource
from reasoning_microscope.research.paper_search import Paper


class MyIndex(LiteratureSource):
  name = "myindex"

  def search(self, query, max_results):
    hits = my_index_api(query, max_results)  # 手元の文献サービスを呼ぶ部分は利用者が書く
    return [Paper(id=h["doi"], title=h["title"], authors=h["authors"], abstract="", source=self.name,
                  url=h["url"], pdf_url=h.get("pdf_url"), published=h["year"]) for h in hits]
```

```powershell
$env:LITERATURE_SOURCES = "my_sources:MyIndex"
```

## MCP ツールが読む項目

例は `examples/` にあります。下の見本は、そこから抜き出して短くしたものです。

### `input/specimens.json`

1 試料 1 項目の JSON のリストです。`specimen_id` は `<doc_id>#<試料の呼称>` とし、測定台帳の試料の ID と同じ書き方にします。すべての項目の説明は `src/reasoning_microscope/measure/specimen.py` にあります。例にある `folder_patterns` と `naming_rule` は測定と試料の紐付けに使ったもので、MCP ツールは読みません。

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

1 行に 1 文書です。`id` は文書の ID で、測定台帳と `theme_links.json` でも同じ書き方にします(DOI の `/` などは `_` に置き換えます。規則は `src/reasoning_microscope/infra/node_id.py` の `to_node_id`)。`source` が `"document"` の文書は手元の文書で、著者は `person:` ノードになります。それ以外(`"crossref"` など)は引用された文献で、著者は `author:` ノードになります。`url` と `pdf_url` は返すだけで、MCP ツールは開きません。

```json
{"id": "2019_ExampleJB_Suzuki", "title": "Synthetic example document: ...", "authors": ["Jiro Sample"],
 "abstract": "", "source": "document", "url": "", "pdf_url": null, "published": "2019",
 "doi": "", "cited_in": [], "affiliations": {}}
```

### `store/experiment_insights.jsonl`(任意)

1 行に 1 知見です。`source_exp_ids` は裏付けの実験の ExpID です。撤回は `kind` を `"retraction"` にした別の行で書き、撤回した知見はつながりから外れ、検索の結果では `retracted` と `retracted_reason` が付きます。JSON として読めない行は飛ばし、その行番号を `degraded` で知らせます。

```json
{"id": "027495e1...", "kind": "finding", "finding": "In the synthetic example, KAM ... decreased ...",
 "tags": ["KAM", "tempering"], "source_exp_ids": ["25", "35"], "timestamp": "2026-12-15T17:55:47",
 "evidence": {"source": "synthetic example"}, "confidence": 0.5}
{"id": "r1", "kind": "retraction", "target_id": "027495e1...", "reason": "...", "timestamp": "..."}
```

### `store/theme_links.json`(任意)

テーマの近い文書どうしの対応です。片方向に書けば、両方向に読みます。項目のほかの欄は、そのまま返します。

```json
{"links": {"2019_ExampleJB_Suzuki": [{"node": "2021_ExampleJA_Yamada", "kind": "centroid", "score": 0.91}]}}
```

### `input/topics/*.md`

1 トピック 1 ファイルの Markdown です。先頭の YAML の見出しは任意で、`get_related` のつながりになります(逆向きは `related_by` と `superseded_by`)。項目は文字列で書き、`: ` を含む ID は一重引用符(`'...'`)で囲みます(二重引用符の中では `\` がエスケープの始まりになります)。読めない見出し、文字列でない項目、存在しないトピックの名前は無視して `degraded` で知らせます。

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

`domain_knowledge` という名前の Chroma のコレクションで、距離は cosine です。本文の先頭に `passage: ` を付けて `intfloat/multilingual-e5-small` で埋め込みます(保存する本文には付けません)。断片のメタデータの例です。

```json
{"kind": "paper", "source_id": "2019_ExampleJB_Suzuki", "title": "Synthetic example document: ...",
 "license_tier": "internal"}
```

- `kind`: `paper`、`report`、`topic`、`insight`、`figure`、`measurement` のいずれか。
- `source_id`: 文書 ID、トピック名、知見の ID、図の ID、測定台帳の `session_key` のいずれか。
- 当てはまるときだけ: `doc_id`、`member_folder`(測定のフォルダ。`person:<最後の要素>` としても読む)、`image_path` か `preview_path`。
- `license_tier`: `open`(誰に渡してもよい)、`publisher`(購読契約による全文)、`internal`(組織内のみ)、`restricted`(契約で制限されるもの)のいずれか。
- ほかの欄(例の `chunk`、`source_kind` など)は、そのまま返すだけで読みません。

### `store/measurement_ledger/measurements.sqlite`

表と列は `src/reasoning_microscope/measure/store.py` の `SCHEMA` にあります。`search_measurements(member_folder=...)` は、親フォルダ付き(`groupX/member_y`)ならそのフォルダだけに、名前だけ(`member_y`)ならフォルダの最後の要素にも一致します。ノード `person:` も同じ規則です。人のノードが文書と測定をつなぐのは、著者名が測定のフォルダの最後の要素と一致するときだけです(研究室では公開していない人の台帳でつないでいました。例では一致しません)。`source_path` は元のファイルを指し、MCP ツールは開きません(例には含めていません)。特徴量を測定条件をまたいで比べてよいかは、`src/reasoning_microscope/research/measure_search.py` の `POOLABILITY` が決めます。

## サーバーを起動する

MCP サーバーを起動します。

```powershell
python -m reasoning_microscope.core.mcp_server
```

サーバーは `http://127.0.0.1:8000/mcp` で待ち受け、同じコンピューターからの接続だけを受け付けます。Claude Code をつなぐには、Claude Code を起動するフォルダに `.mcp.json.example` を `.mcp.json` として写してください。ポートがほかのアプリに使われているときは、環境変数 `MCP_PORT`(`epma-local` は `EPMA_MCP_PORT`、`tc-local` は `THERMO_MCP_PORT`)でポートを変え、`.mcp.json` の URL も合わせて直します。

FE-EPMA の操作と熱力学計算のサーバーは別に起動します(`epma-local` は 8002、`tc-local` は 8001 で待ち受けます)。

```powershell
python -m reasoning_microscope.instruments.epma.server
python -m reasoning_microscope.instruments.thermo.server
```

中身は、`EpmaBackend` または `ThermoBackend`(各フォルダの `interface.py`)を継承したクラスに、使う MCP ツールのメソッドを実装し、環境変数 `EPMA_BACKEND` / `THERMO_BACKEND` に `パッケージ.モジュール:クラス` の形で指定します。指定しなければ、サーバーはダミーで起動し、装置は動かしません。実装していない MCP ツールは「実装されていない」と返します。熱力学計算の MCP ツールは、組成を与えないときは `sample_lot_no` で `input/compositions.xlsx` から組成を引きます。表が無いとき、またはロットが表に無いときは、警告を出して論文の試料 SCM435 の近似組成を使います。

例として、照射電流の設定と試料室の状態の読み取りだけを実装するときは、次のように書きます(`MyInstrumentClient` は手元の装置を操作する部品で、利用者が用意します)。

```python
# my_epma.py(リポジトリの一番上のフォルダに置く)
from reasoning_microscope.instruments.epma.interface import EpmaBackend

from my_instrument import MyInstrumentClient


class MyEpma(EpmaBackend):
  def __init__(self):
    self.client = MyInstrumentClient()

  def get_chamber_status(self):
    return {"vacuum_state": self.client.vacuum_state(), "observation_on": self.client.beam_on()}

  def set_probe_current(self, target_a, wait=True):
    # 説明文が「装置へ送る前に拒否する」とする条件は、実装の側で弾く
    if not 1e-12 <= target_a <= 1e-5:
      return {"error": f"target_a {target_a} is out of range [1e-12, 1e-5] (unit: A)"}
    self.client.set_probe_current(target_a)
    return {"target_a": target_a, "probe_current_a": self.client.probe_current()}
```

メソッドの名前と引数は `interface.py` と同じにし、返り値は dict にします。失敗は例外でなく `{"error": "..."}` で返すと、エージェントが読んで次の手を決められます。書いたクラスを指定して起動します。

```powershell
$env:EPMA_BACKEND = "my_epma:MyEpma"
python -m reasoning_microscope.instruments.epma.server
```

熱力学計算も同じで、`ThermoBackend` を継承したクラスを `THERMO_BACKEND` に指定します。論文の Thermo-Calc の実装を使うときは、サーバーの Python 環境に TC-Python を入れて、次のように指定します。

```powershell
$env:THERMO_BACKEND = "reasoning_microscope.instruments.thermo.tcpython:TcPythonBackend"
python -m reasoning_microscope.instruments.thermo.server
```

## 引用

`CITATION.cff` を参照してください。

## ライセンス

MIT License です(`LICENSE` を参照)。ライブラリ [`ebsdkit`](https://github.com/sayaka-sekida/ebsdkit) も MIT License です。
