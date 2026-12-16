# Documents given to the agent

These are the documents the agent worked from in the paper, translated into English. They are kept as they
were used, so they are written for the agent and for the laboratory's system rather than for a reader of this
release.

| File | What it is | How it was used |
|---|---|---|
| `observation_protocol.md` | the observation protocol: the steps of one hypothesis-driven SEM/EDS analysis | a Claude Code skill (hence `name: sem-eds-analysis` in its header) |
| `instrument_operating_procedure.md` | the order of the FE-EPMA tools in a measurement session and what to check at each step | read by the agent during a session (in the laboratory it was named `EPMA_MEASUREMENT_PROCEDURE.md`; references to it now point to this file) |
| `skeptic_subagent.md` | the skeptic sub-agent, which tries to refute the interpretation before the conclusion is written | a Claude Code sub-agent (hence `name: panel-skeptic`) |

**What is not in this release.** The documents refer to parts of the laboratory's system that are not
released. These include:
- other procedure documents: `EPMA_REMOTE_ACCESS.md` (tool specifications) and `RECALL_POLICY.md` (the order and depth of literature searches);
- `CLAUDE.md`, the standing rules of the laboratory's agent (conventions, skeptic review, evidence tags);
- the domain-knowledge topic `epma_sem_instrument`;
- the other panel sub-agents (`panel-metallurgy`, `panel-computation`, `panel-literature`);
- the operator notification (`notify_operator`);
- the loading manifests (`prompts/sem_manifest_*.md`), the execution-session briefs written for each run, and the folder of images to analyse (`test_img/`);
- the instrument manuals indexed in the laboratory's search index (their source IDs start with `manual_`);
- the leak controls followed when the analysis was run as a benchmark;
- the internal functions, settings and errors of the laboratory's instrument control (`sem.focus_stages`, `sem.focus_sweep_span_mm`, `sem._sharpness`, `SAMPLE_CENTER_INNER_RATIO`, `ensure_observation`, `SemError`);
- the `Reports/` folder where reports were written, and in it the calculation ledger (`Reports/calc_ledger.csv`), where thermodynamic calculations were recorded before they were cited;
- `command_server`, the program on the instrument PC that captured live images and relayed commands to the instrument;
- the manufacturer's external control interface, written `[manufacturer API]` where its function names were removed
  (it is covered by a non-disclosure agreement).

Focusing is never called synchronously in the released tools: where the documents name `align_sem_focus` or
`autofocus_by_sharpness` as a step inside the focusing procedure, run it with `start_capture_sem_image(align_focus=True)`
or `start_autofocus_by_sharpness` and read the result with `get_job`. Some return fields named in the documents
(`exchange_blocked_reason`, `residuals_px`, `tuning.fixed_filters`, `fixed_filters.culprits`, the detection parameters
`diff_k` and `close_ksize`, `summary.whole_spectrum_counts`, `summary.warning`) come from the laboratory's implementation; the
interface in `src/reasoning_microscope/instruments/epma/interface.py` does not require them.

"(user instruction)" and "(user remark)" in the documents mark rules and observations that came from the
laboratory's operators rather than from the agent's own runs.

To use the documents with your own instrument, write your own versions of these, or remove the references.
