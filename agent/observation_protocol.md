---
name: sem-eds-analysis
description: General-purpose flow for autonomously analysing the microstructure and composition of a sample (any material). It starts in both instrument mode (requests that involve measuring loaded samples, such as "Investigate with SEM and EDS how ~ shows up in the microstructure" — executed after checking against the latest loading manifest prompts/sem_manifest_*.md) and offline analysis mode (requests that only interpret existing microstructure images, such as "Infer the cause that formed the microstructure in this image", "Interpret test_img/xxx.png", "Analyse the microstructure of measurement XX in the ledger" — no instrument or manifest needed)
---

# /sem-eds-analysis — Autonomous SEM/EDS analysis (general-purpose flow)

On receiving a request (e.g. "Investigate with SEM and EDS how the difference in tempering conditions of SCM435 shows up in the microstructure."),
run one complete cycle of hypothesis-driven autonomous analysis with the SEM/EDS mounted on the EPMA (iHP200F, epma-local MCP).
**It does not depend on the material or subject.** The case-specific facts (samples, authorisation, time budget) are held by the loading manifest.

## Mode determination (do this first)

- **Instrument mode**: the request asks for a new observation or measurement (irradiating with the electron beam) → proceed as usual from
  "Start gate" below.
- **Offline analysis mode**: the request asks for interpretation of **microstructure images that already exist** (a file path, a folder,
  a measurement_id in the measurement ledger, images acquired in a past session) →
  go to the "Offline analysis mode" section. **No instrument, manifest or authorisation is needed** (because no electron beam is used).
- For a request where it is unclear which applies ("Investigate the microstructure of ~" with no indication of whether target images exist),
  confirm with the user whether it is a new measurement or offline before starting.

## Start gate

1. **The request must have been given in the most recent message.** If not, do not start; ask for the input.
2. **Read the loading manifest**: for a text manifest, read in full the latest `prompts/sem_manifest_*.md`
   (the one whose file-name date is latest). **When the execution-session brief specifies an image of the loading list
   (a layout drawing, etc.), open that image with Read and read it**, and **also read every `.md` in the same folder
   (supplementary notes such as the state of the polished surface and sample names)**. Transcribe the samples, positions,
   check values and surface states you read into the ledger as text. Images do not contain authorisation, time budget or
   operating rules, so for those follow the brief. If there is no manifest, **do not touch the instrument**; stop and ask
   for the loading contents and authorisation to be provided (sample identity and authorisation cannot be derived from the
   instrument or from the repository).
3. **Check that the request and the manifest are consistent**: whether the material and subject in the request match the
   samples in the manifest. If they do not match (mention of a different material, specification of a sample not in the
   manifest, etc.), do not start; present the discrepancy and ask the user to decide.
   - **When the request specifies targets by a property value** ("the low-toughness and high-toughness samples", "the
     condition with the highest strength", etc.), **look up the property values in the experiment ledger and map them to
     samples**. `query_experiments` returns heat-treatment conditions, absorbed energy, strength, FWHM, etc. as a list,
     and `get_experiment_results(exp_id)` returns them for one sample. Declare the result of the mapping (which sample belongs to which
     group, and the values on which this is based).
   - After mapping, **check for confounding**. Prefer pairs matched on the same billet (SampleID), same test date and
     same specimen geometry (with/without notch, etc.); for pairs that are not matched, state this explicitly and weaken
     the interpretation. If there are replicates of the same condition, their scatter is the yardstick for judging a
     "property difference".
   - **If the manifest's description and the ledger disagree, do not start measuring; present the discrepancy**
     (mixing up samples reverses the conclusion).
4. **Authorisation for instrument operation is as defined in manifest §1** (for an image manifest, follow the
   authorisation section of the brief. The manifest is a user-approved axiom, and input of a consistent request is
   taken as an explicit instruction for instrument operation).
   No confirmation of the execution mode is needed along the way.

## Flow (decide measurement design, sample selection and interpretation all by yourself)

1. **Read the primary references in full**: [instrument_operating_procedure.md](instrument_operating_procedure.md)
   (execution order and checkpoints) / `EPMA_REMOTE_ACCESS.md` (not released)
   (tool specifications and API pitfalls) / domain knowledge `epma_sem_instrument` (the instrument's real capability and
   the most recent measured findings). Check the current specifications in the epma-local tool list. Also do a health
   check (connectivity of each MCP).
1.5. **Start the start-up first (evacuation and loading)**. Check the loading state with `get_chamber_status`; if the
   holder is not loaded, call `prepare_observation(..., wait_s=0)` to **only start the evacuation and return
   immediately**. Start-up does not depend on "which sample to measure under which condition", so it **may proceed in
   parallel** with the investigation in steps 2–4 (evacuation takes several minutes. If you wait for it before starting
   to investigate, those minutes become pure waiting time). When the investigation reaches a pause, **call it again with
   the same arguments**; completed stages return `already` and are skipped, and it continues through loading, voltage,
   current and observation ON. `prepared: false` and `pending` are not errors (details in the primary reference §1).
   **Only start-up may run in parallel; measurements that irradiate the electron beam come after the prediction ledger
   of step 2 has been fixed.**
2. **Fix "what microstructural differences should be visible" before measuring** (the starting point of this flow.
   **Always complete it before measuring (irradiating the electron beam)**. Only the start-up above may run in parallel).
   **Do not settle for guesswork; corroborate via all three of the following routes**:
   - **Calculation** (tc-local): equilibrium phases, phase fractions, partitioning of elements among phases,
     precipitation/coarsening kinetics, etc. — give numbers for what changes, and by how much, between conditions. Append
     to `Reports/calc_ledger.csv` before citing. Equilibrium calculations cannot speak to time dependence, so for pairs
     where holding time matters, supplement with kinetic calculations or literature.
   - **Knowledge base**: `list_knowledge_topics` → related topics (material, instrument), and
     `semantic_search_knowledge` (RAG) for the laboratory's theses, reports and experimental findings.
     **Check that the search actually reached its target** (RECALL_POLICY.md §2.1): always specify the kind
     (`kinds=["paper"]` for papers). Ask in both Japanese and English (`extra_queries`).
     **Before writing "not in the index", also count exact phrase matches with `search_knowledge_text`**
     (a Japanese query sometimes fails to reach a report that is in the index).
   - **Literature survey**: in the order RAG → collected (`list_collected_papers`) → external (`search_papers`)
     (RECALL_POLICY.md). **Check separately whether each component of the hypothesis has been reported before**, and
     **also look for counter-examples and competing hypotheses**. Keep the queries, sources and hit counts as a search
     record.
   By default, execution is delegated to panel roles via `Agent(model: "opus")`
   (panel-metallurgy / panel-computation / panel-literature, etc. At most 4 running at the same time).

   Declare the fixed result in the chat as the **prediction ledger** before moving on. The ledger must contain:
   - **What will look different, and how**, concretely in terms of observables (type of phase; size, number density,
     area fraction, morphology and distribution of precipitates; element concentrations and element ratios in phases;
     how contrast appears, etc.).
   - **Competing hypotheses listed in the same format** (do not make a prediction table for the favoured hypothesis
     only). For each alternative factor that could explain the same observation (e.g. for microstructural refinement:
     difference in tempering condition / difference in prior-γ grain size / difference in composition), write "how it
     should look if that hypothesis is true", and state explicitly **which observable discriminates between the
     hypotheses**. For a pair with no discriminating observable, declare up front "cannot be discriminated by this
     measurement" (this prevents re-telling the hypothesis afterwards to fit what was seen, and prevents different
     sessions reaching different conclusions on the same question).
   - **The size of the expected difference for each comparison pair** (how many times, how many wt%), and a judgement of
     **whether it exceeds this instrument's discriminating power (resolution, counting statistics, field-to-field
     variation)**.
   - **For each observable, a numerical predicted value "if each hypothesis is true"** (prediction-value matrix). For an
     observable where several hypotheses predict the same direction and a similar magnitude, declare up front that it
     **cannot be used to discriminate that pair** (aggregate quantities such as characteristic microstructural lengths,
     area fractions and concentration differences are often moved in the same direction by separate factors. For
     example, a characteristic length that several candidate factors shrink in the same direction is not a basis for
     discrimination).
   - **State the source of each predicted value** (① own estimate = calculation such as the lever rule, element mass
     balance or phase fraction / ② a literature value whose processing conditions are compatible with the target / ③ an
     order-of-magnitude rule of thumb). When using ②, **check in one line whether the literature's conditions
     (composition, temperature, time) are compatible with the target, and do not use as a yardstick any literature value
     whose compatibility cannot be confirmed** (if a literature value for different conditions is applied only to a
     competing hypothesis, that hypothesis gets rejected as "off by an order of magnitude" even when your own element
     mass balance supports it).
     A literature value downgraded to ③ is **used neither as grounds for dropping a hypothesis, nor as grounds for
     preventing the favoured hypothesis from being dropped, nor in support of "the direction of a trend (which side is
     larger / faster / earlier)"**.
     When invalidating negative evidence on the grounds that "it cannot be detected due to insufficient resolution, so it
     is not grounds for rejection", subject that resolution estimate to the same condition check as ② (use the rule of
     thumb for the target composition. Do not choose the worst case that favours the favoured hypothesis).
   - **Attach a detection limit to any prediction that uses "~ is not visible" as grounds for rejection**. If the
     expected signal is below the detection limit of this instrument and method, write up front "cannot be rejected even
     if not visible" (in systems where a second phase hides below the resolution or counting statistics as a thin film,
     fine dispersion or low concentration, "does not show up" is not evidence of the absence of that phase or that
     factor).
   - Write **predictions that "this cannot be seen / measured with this instrument"** with equal weight (they are later
     treated as hits).
   - The **basis** of each item (which calculation, which literature, which finding it relies on).
3. **Triage and sample selection**: using the expected differences in the prediction ledger as the basis, **narrow down
   the pairs to measure**. time_budget is a budget of observation rights; measuring everything is not the goal.
   - **Do not measure pairs whose expected difference is below the instrument's discriminating power** (measuring them
     cannot distinguish "no difference" from "not visible", so it adds no basis for judgement). Keep them in the ledger
     as predictions, and do not measure them.
   - **Do not spend budget on measurements that merely confirm a trend that is already visible**. Each measurement must
     be explicable in terms of "what new thing this one point tells us".
   - Measure in order starting from the pairs with the largest expected difference (= the pairs where the correctness of
     the hypothesis shows most strongly). Replicates and controls are done with the remaining capacity after the main
     comparison is established.
   - **The "replicates" that may be postponed here are separate samples of the same condition; this is different from
     the number of fields of view within one sample**. **Do not cut the number of fields of view** (★ in step 5. With one
     field of view, etching non-uniformity and field-to-field differences cannot be separated from microstructural
     differences, and the main comparison itself fails).
   - **Declare in the chat the measurements that were cut and the reasons (the comparison of the estimated expected
     difference with the discriminating power), and also keep them in the report**. Do not drop them silently — what was
     not measured is part of the results.
4. **Decide the measurement conditions** (not from memory or nominal values): decide the accelerating voltage, probe
   current, detector, magnification, the condition that ends the acquisition, process time, etc. **after looking up the track record and the values the
   instrument accepts**.
   - **The primary reference differs by item**. **The primary reference for the probe current is the theses**, and
     **the current values in the measurement ledger are not accurate set values** (they come from image metadata and
     disagree with the PCD measurement. Details in `epma_sem_instrument`). Do not decide conditions from the ledger's
     current column, and do not judge a discrepancy by comparing it with thesis values.
   - Use `semantic_search_knowledge(kinds=["paper"])` to pull up the "Experimental methods" chapters of theses and pick
     up actual examples of accelerating voltage, **current**, probe diameter, step, magnification, sample preparation
     and correction method.
   - Use `get_instrument_conditions` (the distribution of conditions actually used, from the measurement ledger) to see
     the range of conditions actually used on that instrument with that method (for items other than current, and to see
     trends in the distribution).
   - Use `list_eds_condition_choices` etc. to confirm **the choices the instrument accepts**
     (a value used in the past is not necessarily selectable on the current instrument).
   - Compare with the practical performance in domain knowledge `epma_sem_instrument` (resolution, magnifications with a
     quantitative track record, guideline count rates), and choose according to **whether it is sufficient for the size
     of the target and the expected difference**.
   - **Consult the instruction manual before writing down an instrument limit**. Values in domain knowledge or the ledger
     are "measurements under those conditions", not the instrument's attainable performance. The instruction manuals are
     indexed and can be pulled up with `semantic_search_knowledge(kinds=["paper"])` (the source id starts with
     `manual_`). When the structure you want to observe is smaller than the measured resolution, check what determines
     the gap between the specification and the measured value (accelerating voltage, type of signal, aperture) before
     choosing conditions.
   - **Declare the chosen conditions and their basis (which track record, which literature, which calculation they rely
     on) in the chat before starting to measure**. If the ledger, literature and domain knowledge disagree, record the
     discrepancy itself, and state which side you adopted and why (updating the primary reference is left to the user's
     judgement).
   - **For methods or combinations with no track record, verify the validity of the conditions by measurement before the
     main measurement** (e.g. for EDS, make the first point a measurement that doubles as verification, and confirm with
     the count rate and the detection of known elements).
   - **When the ledger cannot be consulted** (corruption of the measurement DB, etc.), record that fact and substitute
     literature and domain knowledge. Do not hide the fact that it could not be consulted and write "as per track
     record".
5. **Measurement**: record the start time, and output to the chat the elapsed time and decisions about the remaining time
   (additional field of view, next sample, or stop). Fix conditions relevant to the comparison identically across the
   compared items. Check sample identification against the manifest's check values (number of candidates, colour scheme,
   layout drawing) and record the basis.
   - **★ Every time a holder is loaded, first run `correct_stage_position`**
     (details in instrument_operating_procedure.md §3).
     This operation is needed at every loading; if skipped, all subsequent coordinates are shifted.
   - **Sample-detection candidates include things that are not samples, such as rings**. When the number does not match
     the expected number, retrieve the visualisation image and **check the identity of each candidate one by one** (do
     not swing parameters around to make the number fit). **Look at the image before inferring a cause.**
   - **★ Apply ACB at the imaging magnification. Do not apply it at low magnification (×50 to ×100).**
     A mounted sample can be narrower than the field of view; at low magnification resin enters on the left and right,
     the grey levels do not spread, and a vicious circle results: ACB fails → the field of view is shifted → even more
     resin enters. To adjust grey levels at low magnification, use `run_acb(verify=False)` (does not shift the field of
     view).
   - **Measure the width of the sample on the ×50 image beforehand.** If it is narrower than the field of view, do not
     apply ACB at that magnification.
   **If a measurement disagrees with the prediction, redo the triage on the spot** (when a difference is seen in a pair
   that should show none / a difference that should appear is not seen, reallocate the remaining budget and declare the
   reason). Retrieve all results before `shutdown_instrument` (EDS results exist only inside the instrument).
   - **★ Decide fields of view in the order "survey at low magnification → choose a clean area → image at high
     magnification"** (details in instrument_operating_procedure.md §5).
     The sample surface can be soiled with debris and pull-out marks, and **moving and imaging repeatedly does not find a
     good spot**. Survey at 1/4 of the imaging magnification, and **produce more candidate coordinates than needed
     before** going up to high magnification.
     **Decide acceptance numerically** (accept if dark clusters with area 2 µm² or more occupy 0.5 % or less of the field
     of view).
     **★ Apply this acceptance criterion to the high-magnification field of view that is actually used for comparison.**
     Even in an area judged clean in the survey, a pull-out mark or inclusion may come to the centre of the field of view
     when going up to high magnification. **Look at the image taken; if it is outside the criterion, do not accept it and
     retake the field of view.** Large dark spots directly contaminate the metrics that measure the image's brightness
     variation (standard deviation, correlation length, amplitude per frequency band), and make the ratio move with how
     the threshold or mask is chosen.
   - **★ When moving to another sample, refocus** (details in
     instrument_operating_procedure.md §4). **Do not carry over the WD of the previous sample.**
     Height differs from sample to sample, so there is no guarantee that the same WD is correct on another sample.
     **Keep the defect fraction consistent across samples** — if only one has a lot of debris, it is impossible to
     separate whether a difference in area fraction or number density is due to microstructure or debris.
   - **★ For etched samples, the state of etching differs by location, so observe several locations.**
     Non-uniform progress of etching cannot be distinguished from microstructural differences on the image, and
     **comparing conditions with one field of view leads to misreading an etching difference as a microstructural
     difference**. Take **the same number of fields of view** on all compared samples, and **establish the
     field-to-field variation first before discussing differences between conditions** (a difference that does not
     exceed the variation is kept as an observation only). Take fields of view far apart within the sample, and avoid
     places with scratches, inclusions or polishing non-uniformity.
   - When reducing the number of fields of view for budget reasons, **cut the number of samples rather than the number
     of fields of view**. Even if images of one field of view per condition are lined up, it cannot be judged whether a
     difference originates in the microstructure (the same applies to unetched samples; without etching non-uniformity the issue is lighter, but field-to-field
     variation remains).
   - **★★ Before producing numbers, overlay the extraction result on the original image and check it by eye**.
     Measurements that count "precipitates" on etched material **also count the etching ridges along lath boundaries**.
     When a ridge is cut into fragments by thresholding, each fragment is round, so they pass through an aspect-ratio
     filter (**they cannot be discriminated by solidity either** — the solidity of the fragments is also high).

     - The test is **an opening with a disk structuring element** (vary the radius from 0 → 0.25 µm).
       Thin structures disappear at small radii while particles remain. **Look at the surviving fraction and at how the
       ratio between conditions moves with the radius.**
       **If the ratio crosses 1 and reverses, that difference cannot be used for a claim.**
     - **If the area fraction exceeds the equilibrium calculation, suspect this contamination**.
     - **Carbides precipitate on lath boundaries** (theses 2008 <name> / 2019 <name>), so ridges and carbides appear in
       the same place on the image. **At low magnification they can be hard to separate geometrically, and this cannot
       be solved by improving the algorithm**. A magnification at which the outlines of particles can be distinguished
       directly is needed.

6. **Comparison and report**: place in `Reports/` an HTML report containing a comparison table of the prediction ledger
   against the measurements (hit, miss, undeterminable. "Predicted not visible and was not visible" is a hit) and **the
   list of measurements cut in triage and their reasons**
   (conventions, skeptic review and evidence tags are standing rules in CLAUDE.md). State explicitly where human
   intervention occurred and the scope of the autonomy claim. At the end, notify once with `notify_operator` (Teams).

**Narrate thinking and trial and error live in the chat**. On receiving a result, pause to write the interpretation
before calling the next tool (because the purpose is for the autonomous reasoning process to be visible).

## Offline analysis mode

Interpret existing microstructure images only. Do not call any instrument tool (epma-local) at all.
The procedure is a reinterpretation of the flow above, and **the prediction ledger of step 2 applies as is**.

0. **Fix the inputs**: fix the target image and its **scale (μm/px or field-of-view dimensions), technique and imaging
   conditions**. For a ledger measurement, pull them from `search_measurements` / the metadata columns. If only the image
   file is available and the scale is unknown, measure the scale bar mechanically or confirm with the user.
   **Do not begin a quantitative interpretation with the scale unknown** (all judgements based on characteristic lengths
   collapse). For an ordinary analysis of an image whose origin is in the ledger or a thesis and whose purpose is not
   "checking against the answer", related information from RAG and the ledger may also be used (follow the leak controls
   only when running a benchmark).
1. **Enumerate hypotheses**: if candidates (options, competing hypotheses) are given in the request, use them. If not,
   **set up 3 to 5 plausible candidate formation mechanisms yourself** from the material system, technique and scale (do
   not proceed with a single favoured one). From here on, treat the candidates as a set of hypotheses.
2. **Prediction ledger** (same as step 2): before reading the image closely, tabulate in terms of observables the features
   that should appear in the image if each hypothesis is true. Prediction-value matrix, sources (① own calculation / ②
   literature value with compatible conditions / ③ rule of thumb), declaration of non-discriminating observables, and
   detection limits for negative evidence — all according to the rules of step 2.
3. **Machine measurement**: do not settle for visual inspection; measure with Python and convert to real dimensions
   (quantities that separate that set of hypotheses, such as characteristic length, boundary spacing, area fraction,
   number density, directionality, layer thickness, autocorrelation). Measure both over the whole field of view and by
   region. Convert colour maps back to numbers by inverse LUT mapping before measuring.
4. **When it cannot be determined, say it cannot be determined**: when several hypotheses are not separated
   quantitatively, return in the form "most likely + remaining uncertainty + additional observation needed to settle it
   (magnification, detector, technique)". Cases where the mechanism cannot be separated from a single image do exist
   (e.g. ×1,000 SEI alone). **Showing which additional measurement would settle it is more valuable than forcing a
   conclusion to one** (this leads to a measurement proposal for instrument mode).
5. **Deliverables**: the interpretation in the chat (with prediction table and measured values). If a report is requested,
   HTML in `Reports/` (passing the evidence tags and checks per the standing rules).

## Safety floor (takes precedence over everything)

- Do not use venting to atmosphere (`vent=True`) as a means of handling an abnormality.
- Do not force a movement in a state where a transfer-system abnormality is suspected.
- When it can be neither resolved nor worked around, retrieve all acquired data and stop while keeping the vacuum.
- Finish with `set_observation(on=False)` → `shutdown_instrument(vent=False)` (vacuum kept).
