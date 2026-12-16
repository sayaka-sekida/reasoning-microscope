# EPMA measurement session procedure (tool sequence for the agent)

Defines the **execution order and checkpoints** for running a measurement session with the `epma-local` MCP. Only
sample-independent instrument practice is placed here; sample-specific design (what to measure and what to claim, number
of fields of view, acceptance criteria) is placed in the plan.

- The instrument's real capability and its basis → domain knowledge `epma_sem_instrument` (`get_domain_knowledge_tool`)
- Tool specifications and API pitfalls → `EPMA_REMOTE_ACCESS.md` (not released)
- This document → **the order to follow, and what to check at each step before it is OK to go on**

**Legend**: 🤖 executed by the agent / 🧑 requires a person at the instrument (at present)

---

## 0. Connectivity and current state (do not move the instrument)

```
🤖 get_chamber_status     → vacuum_state / exchange_state / observation_on / exchange_allowed
🤖 list_holder_names      → confirm that the holder name to be used is in the list
```

If `exchange_allowed` is empty, loading is not possible. Look at `exchange_blocked_reason`; if the exchange chamber is
at atmosphere, this is resolved by EVAC in the next stage.

## 1. Start-up — **start it before the investigation**

Evacuation takes several minutes, but **start-up does not depend on "which sample to measure under which condition"**.
Start it first, and in the background proceed with the preparation for step 2 onwards (calculations, literature survey,
strategy). If you wait before starting to investigate, those minutes become pure waiting time.

```
🤖 prepare_observation(holder_name=<holder name>, sample_height_mm=<measured value>,
                       accelerating_voltage_kv=15, probe_current_a=1e-8,
                       measure_probe=True, wait_s=0)   # ← starts and returns immediately
   … meanwhile, build the prediction ledger (tc-local calculations, literature, knowledge base) …
🤖 prepare_observation(<same arguments>)                # ← loading onwards continues
```

- **`wait_s=0` only starts and returns.** Evacuation proceeds on the instrument side. When the investigation reaches a
  pause, **call again with the same arguments**; completed stages return `already` and are skipped, and it continues
  from where it left off.
- **`prepared: false` is not an error.** `pending` (`"evacuate"` / `"insert"`) shows which stage it is waiting at. Check
  progress with `get_chamber_status` before calling again.
- **Waiting has an upper limit** (`wait_s`, default 25 s). If it waits synchronously for a long time, the server keeps
  holding the instrument's control lock even after the call is cut off, and even reads such as `get_chamber_status`
  become unable to respond.
- **Always declare the sample height.** The instrument takes the height into account. Omitting it leads to
  misunderstanding Z.
- **Pass `probe_current_a` in A** (`1e-8` for 10 nA). If omitted, the current is not touched.
- **A lock-contention error immediately after loading completes is not a failure.** If `get_chamber_status` shows
  `exchange_state="in"`, loading has succeeded, and calling again with the same arguments continues from the remaining
  stages (voltage, current, PCD retraction, observation ON, scan mode).

**Before loading, 🧑 visual check of clearance** (the mechanism does not detect interference in the loading path).

## 2. Probe current

```
🤖 set_probe_current(target_a=1e-8)   → sets automatically to the target. Check with deviation_ratio
🤖 measure_probe_current              → PCD IN → wait to stabilise → read → OUT (tens of seconds)
```

- **The unit is A** (`1e-8` for 10 nA). Passing `10` thinking in nA is rejected before being sent to the instrument.
- **`set_probe_current` not only returns acceptance but also reads back.** When `deviation_ratio` is large, the target
  has not been reached (confirm it is close to `0` before going on).
- **`get_probe_current` returns an invalid value when the PCD is out**. To know the probe current, use
  `measure_probe_current` (the instrument side also inserts and retracts the PCD).
- **While the PCD is inserted, the electron beam is blocked, and neither images nor EDS can be acquired.**
- `shutdown_instrument` inserts the PCD at the end, so **it may be in at the start of a session**.
- For measurements involving comparison, **fix the same current for all samples**. If changing it, do so before starting
  on the first sample.
- **After changing the accelerating voltage, readjust the current** (`prepare_observation` adjusts the current after the
  voltage).

## 3. Sample positioning

```
🤖 correct_stage_position()                   # ★ every time after loading, first of all
🤖 capture_holder_view(source="sns")          # sns is the high-resolution channel. topview is coarse
🤖 detect_sample_position(holder_no=<n>, source="sns", visualize=True, expected_count=<number of samples in the slot>)
```

- **★ Every time the holder is loaded, first run `correct_stage_position`**
  (user instruction). It corrects the stage position by dragging 3 reference markers to target positions, and **is
  needed at every loading**. If skipped, all subsequent coordinates are shifted. Confirm that `residuals_px` in the
  return value is within a few px (if the movement of one marker is excessive, the tool aborts). It requires calibration
  values from `calibrate_stage_reference` beforehand, but **calibration is done only once, while aligned**, so it must
  not be called in an unaligned state (it breaks the reference).
- **Do not call `move_to_sample` until the number of candidates matches the expectation** (it moves to an unintended
  position).
- **Candidates include things that are not samples, such as the holder's ring** (user remark). When the number falls
  short of or exceeds the expectation, retrieve the visualisation image and **check the identity of each candidate one
  by one**. Do not swing parameters around to make the number fit.
- The visualisation image is written **under the data root**. The shared folder is not directly visible from local, so
  retrieve it with `list_measurement_files(subdir="_holder_view")` → `fetch_measurement_file(mode="base64")`, decode it
  and inspect by eye.
- **When the number of candidates falls short of the expectation, first read `tuning.fixed_filters`**. The threshold
  (`diff_k`) and closing (`close_ksize`) are varied automatically, but **fixed filters outside the search grid** may be
  rejecting candidates, in which case the count plateaus short of the expected value whatever is varied. When adoption
  fails, the result of removing fixed filters one at a time and recounting appears as the culprit in
  `fixed_filters.culprits` (e.g. a mounted sample at slot radius ratio 0.51 is rejected by
  `SAMPLE_CENTER_INNER_RATIO=0.5` under any setting).
- When detection is insufficient, you may analyse dark clusters yourself and produce coordinates (small-area samples drop
  out at the threshold). **Resin packs can be placed at any rotation angle**, so for an asymmetric arrangement the
  rotation is uniquely determined from the coordinates, but a mirror reflection is not. The first time, confirm the
  correspondence by human eye.

```
🤖 move_to_sample(holder_no=<n>, source="sns", window_x=<x>, window_y=<y>)
🤖 check_stage_z            → confirm within_range=true
🤖 get_instrument_status    → check the movement by the change in stage coordinates
```

**Conversion between window coordinates and stage**

$$\Delta X_{\text{stage}} = -0.488\,\Delta w_x,\qquad \Delta Y_{\text{stage}} = +0.488\,\Delta w_y \quad [\text{mm}]$$

- 1 px = **0.48814 mm** (X has inverted sign, Y the same sign). `move_to_sample` reproduces the position by **absolute
  position specification**.
- **The minimum step is quantised to 0.488 mm**, so it is only for coarse positioning at low magnification. It cannot be
  used for selecting fields of view at high magnification.
- `find_sample_area` is **SED only**. If called while still on BED-C, it hangs without moving, holds the instrument's
  control lock and makes subsequent movement operations time out. If using it, first call
  `set_detector(detector="SED")`.

## 4. Focusing — **in the order SEM → OM**

### Correct procedure (user instruction)

```
① SEM focus
② Move Z so that WD becomes 11 mm        ← back-calculate and bring it close first
③ OM Focus (narrow range)
④ JOG
⑤ OM Focus (even narrower range)
⑥ JOG
⑦ OM Focus
⑧ SEM focus again
```

**Do not skip ② and use brute force with the sweep width.** The difference between the focused WD and 11 mm is exactly
the required Z correction, so bringing it close first makes a narrow sweep sufficient (if ② is skipped, a ±40 µm sweep
cannot reach a Z offset of that size).

**Do not finish ③–⑦ in a single pass.** JOG moves X/Y/Z, so applying JOG immediately after focusing has already broken
the height. **Narrowing the range while repeating "focus → JOG" to close in** is the laboratory's procedure. Finally,
redo the electron-beam side at ⑧.

```
🤖 start_capture_sem_image(sample_id=<sample>, align_focus=True) → get_job     # ①
🤖 align_om_focus_by_cross                                   # ②–⑦ (decided by the overlap of the split mark)
🤖 start_capture_sem_image(sample_id=<sample>, align_focus=True) → get_job     # ⑧
```

- `align_om_focus` performs Z approach → [manufacturer API] → JOG → SEM refocus in one go, and returns success or failure
  (`focused` / `last_result`). The OM lamp is switched on automatically. For OM AF only, use `run_om_autofocus`; for JOG
  only, `run_jog`.
- **★ After performing OM focus and JOG, always refocus the SEM** (user instruction).
  **OM AF moves Z and JOG moves X/Y/Z, so by the time they finish the electron-beam focus is off.**
  `align_om_focus` includes this refocus, but **when calling them separately with the individual tools
  (`run_om_autofocus` / `run_jog`), refocus the SEM again yourself with `start_capture_sem_image(align_focus=True)`** (they may be called separately because the
  batch version fails with a single-stage sweep. See the workaround in §6-1). If the refocus is omitted, EDS/WDS is
  acquired with an out-of-focus beam = a thick beam, and spatial resolution drops. Acquiring out of focus weakens the
  separation between "the instrument cannot resolve it" and "there is no enrichment".
- **★ When moving to another sample, always refocus** (user instruction).
  **Do not use as is the WD focused on the previous sample.** The mounting height differs from sample to sample, so there
  is no guarantee that a WD that was correct on one sample is correct on another. After `move_to_sample`, apply
  focus with `start_capture_sem_image(align_focus=True)` before imaging, and check the success or failure of each stage
  and `best_wd_mm` in the focusing result that `get_job` returns.
  **It is normal for `best_wd_mm` to differ by more than 0.1 mm between samples**; that is the difference in sample
  height. Conversely, **if the WD is still the same as for the previous sample after moving, focusing has not been
  redone**. This oversight can be seen on the image (the microstructural pattern does not appear, and edges of dark
  spots are blurred), but numerically it "has been imaged", so a comparison meant to have matched conditions is broken.
- **The instrument-side AF and JOG move Z without passing through the Python guard**, so if `z_within_range` in the
  return value is `false`, check before going on.

- **Apply OM focus on a field of view inside the sample** (user instruction). On a field of view straddling the boundary
  with the resin or the edge of the sample, a height reference cannot be obtained and it does not focus. Immediately
  after `move_to_sample` the field of view may be at the edge, so **confirm on a low-magnification ×50 image that it is
  on the sample surface, and if necessary bring the field of view inward before** applying it.
- **OM focus may be applied only after SEM focusing has been done at ×1,000 or higher** (
  user instruction). **The WD at low magnification is not accurate**, so applying OM AF with it as the reference puts an
  incorrect sample height into Z. Using the WD at ×50 as the reference can be off by several hundred µm compared with
  applying it after closing in up to ×2,000 (the latter is correct).
  Starting the capture from ×50 to ×100 is itself unchanged. **Go on to OM after closing in.**
- **Focusing at ×1,000 or higher is done by the tool using captured images only.** `align_sem_focus`,
  `capture_sem_image` with focusing, and `start_autofocus_by_sharpness`, when the final magnification is ×1,000 or
  higher, ① take images across the band (10.5–11.5 mm) in 0.1 mm steps at ×500 and interpolate the peak, ② return to the
  imaging magnification and take images over ±0.075 mm around that WD in 0.025 mm steps to close in. This is because the
  sharpness of the live image at high magnification may not respond depending on the field of view and may drift out of
  focus. **This is the prescribed path, not a fallback for when something fails.**
  - The time needed is one captured image per point. At 15 kV and 10 nA it takes a few minutes, but **at 5 kV and 1 nA or
    less, one point takes 40–50 s and the whole takes 20–30 min**. Include this in the budget before changing
    conditions.
  - If the return value is `focused=false` (no peak), the image is dark, noisy, or the focus is outside the band. Do not
    use that image; restore the conditions and apply again.
  - **Specify `start_autofocus_by_sharpness(source="photo")` manually below ×1,000 only when explicitly instructed** (user
    instruction). Do not use it as a fallback when the live path shows no peak. At low magnification the image may not be
    in focus even when the sweep contrast rises.
- **The best WD differs from sample to sample. Do not move between samples with the WD fixed.** **When the microstructure
  does not show up in the image, suspect focus before etching, the sample or microstructural differences.** A value set
  with `set_working_distance` is carried over to the next field of view, so **after varying it, return to the best value
  before imaging.**
- **OM focus is not an operation for making the image look good; it is an operation for bringing the sample height to the
  focal position of X-ray analysis.** The OM autofocus moves the stage in Z until the OM image is in focus, and is
  part of the routine of EPMA analysis. **Do it before deciding the field of view and analysis area.**
- After focusing, **press jog several times**. If not pressed, the position shifts in EPMA measurement (laboratory
  procedure document). JOG = removal of stage backlash, executed from the control program (target axes X/Y/Z).
  `align_om_focus` executes it 3 times by default. **JOG can shift the field of view**, so if `run_jog` is called on its
  own after deciding the analysis field of view, retake the field of view.
- **Capture the focus by sweeping at ×50 to ×100, and close in at high magnification by shrinking the range and step**
  (user instruction). When out of focus, the sharpness peak can only be captured at low magnification, where the depth of
  focus is deep. In the high-magnification stages, **centre on the WD obtained in the previous stage and shrink the sweep
  range in inverse proportion to the magnification** (2.0 mm at ×100, 0.1 mm at ×2000). The number of steps is kept, so
  as the range shrinks the step becomes finer in the same ratio. Implemented by `sem.focus_stages` /
  `sem.focus_sweep_span_mm`.
  - **Do not raise the magnification stepwise by factors of 2 from ×1000** (the starting point ×1000 is already high).
    Also do not focus at ×3000 and then drop to low magnification. The sweep may stick to the lower end of the search
    range and return `focused: true` while the image becomes structureless uniform noise.
- **Apply ACB once before entering the sweep, at the final stage = imaging magnification** (user instruction).
  If ACB fails verification, it **shifts the field of view by one field and applies again** (up to 2 times). This
  instrument's field of view is **128 / magnification [mm]**, so the shift distance changes by orders of magnitude with
  the magnification at which it is applied.

  | Magnification at which ACB is applied | Shift per attempt | Maximum over 2 attempts |
  |---|---|---|
  | ×100 (capture magnification) | 1.28 mm | about 2.9 mm |
  | ×2000 (imaging magnification) | 0.064 mm | about 0.14 mm |

  Samples are a few mm square, so applying it at the capture magnification **leaves the sample after a single retry**
  (at the capture magnification, one shift is 1.28 mm).
  In the implementation, `align_sem_focus` applies ACB at the final-stage magnification, outside the stage loop.
  The ACB step **actually sets** that magnification before applying (if it only recorded it, the shift distance would
  be determined by the magnification displayed at that time).
  - **ACB pass/fail is judged by the usage ratio of the brightness range, so the judgement itself pulls the field of view
    toward boundaries and resin** (fields with a larger brightness difference pass more easily). A uniform polished
    surface does not easily raise the usage ratio even when ACB works correctly. **If a retry occurs, check on a
    low-magnification image whether the subsequent field of view is on the sample.**
- **Measure sharpness after equalising brightness and removing the background** (user instruction). Laplacian variance
  scales with the square of image brightness, so take it after equalising the images in the sweep to a reference
  brightness (otherwise the brighter side looks sharper and the best point shifts). Further, subtract the offset due to
  pixel noise (noise variance × sum of squares of the kernel coefficients) (if left in, the peak height is buried in the
  offset, and even when a peak exists it is misjudged as "no peak"). Implemented by `sem._sharpness`.
  - **On the live-image path (`source="live"`), these two are done by `command_server` on the instrument-PC side.** On an
    instrument PC that has not been updated, it falls back to the brightness-normalised value, and this is reported in
    `warnings` (🧑 updating the instrument PC is manual).
- The instrument's built-in autofocus lacks precision and is not used: both `align_sem_focus` and
  `start_autofocus_by_sharpness` focus by measuring the sharpness of the image.
  However, **this is a function that optimises the image; it does not look at X-ray yield**.
  - **Below ×1,000 the default is `source="live"`** (evaluates by rapidly capturing the live image on screen. Per point,
    the several to over ten seconds of imaging becomes less than 1 s). **At ×1,000 or higher, close in with captured
    images as above.** It is reliable to first call `get_live_sharpness` and confirm `blank=false`,
    `roi_source=detected` and `frame_ms` (the position of the live-image panel changes between SEM/EDS modes, so it is
    auto-detected every time).
  - **Observation ON is done automatically by the focusing tools** (`ensure_observation`). If searching without an
    electron beam, it focuses to a meaningless WD and finishes normally, so at the entry of `align_sem_focus` /
    `autofocus_by_sharpness` / `capture_sem_image` it is mechanically turned ON and Freeze is released. There is no need
    to call `set_observation(on=True)` separately as a step (calling it is idempotent).
    With `final_photo=True` (default), one image is taken at the best position to record the result.
    When `focused=false`, `warnings` contains the reason (image is blank, insufficient settling, peak out of range).
- **Do not compare the absolute WD with past values without taking sample height into account.** If the sample is higher
  than the reference plane, WD comes out smaller by that amount (sample +1.5 mm → WD 11 − 1.5 = 9.5 mm is normal).
  Conversely, **the sample height can be back-calculated from the measured WD**, and the declared `sample_height_mm` can
  be checked.

## 5. Field-of-view selection and imaging

### ★ Decide fields of view in the order "survey at low magnification → choose a clean area → image at high magnification" (standard procedure)

**Standardised by user instruction.** The sample surface can be soiled with debris and pull-out marks, and **moving the
field of view haphazardly does not find a good spot**. When a low-magnification field of view is divided into
high-magnification areas, the defect fraction per area can scatter widely. With the move-and-image method, you keep
drawing near the median and tend to image at a rejection level.

```
🤖 start_capture_sem_image(sample_id=<sample>, magnification=500, align_focus=False)   # ① survey at low magnification
🧮 choose candidate coordinates (scan in 1/4-field steps; look at both particles and shadows)
🤖 center_on_image_point(x_px=…, y_px=…, image_width=<width of ①>, image_height=<height of ①>)  # ② move
🤖 start_capture_sem_image(sample_id=<sample>, magnification=2000, align_focus=False)  # ③ image at high magnification
🧮 test the captured image; if rejected, go back to ①                # ④ accept/reject
```

**★ Always cycle ①–④ in this order. Do not go back directly from ③ to ②.**
After ③ the magnification is high, so **passing low-magnification coordinates to ② as they are makes the movement 1/4**
(0.024 mm where 0.096 mm is needed). **When moving to the next candidate, also start from ①** (retake at low
magnification). Retaking a low-magnification image takes 15 s, cheaper than imaging the wrong position.

- **Survey at about 1/4 of the imaging magnification** (×500 for ×2000). One image covers 16 high-magnification fields of
  view.
- **★ Before calling `center_on_image_point` with low-magnification coordinates, return the magnification to low.**
  The movement is calculated from **the field of view at the magnification at the time of the call**, so passing
  low-magnification pixel coordinates while still at ×2000 **makes the movement 1/4** (it moves only 0.024 mm where
  0.096 mm is needed). Moreover, a single movement is limited to one field of view, so at high magnification it cannot
  reach from one end of the low-magnification image to the other. **Keep to the order: return magnification → move →
  image at high magnification.**
- **Produce more candidates than the required number of fields of view** (4–5 points for 3 fields of view). Even if one is
  rejected after imaging at high magnification, you can move to the next candidate.
- **★ Do not divide candidates by a grid; search by scanning in 1/4-field steps** (user remark).
  If the low-magnification image is divided into a grid of high-magnification fields of view (4×4) and areas are chosen
  per cell, **when there is debris at a grid seam, that cell always contains debris at its edge**. Debris is not
  distributed according to the grid, so there is no reason to be bound to it. Scanning with a high-magnification window
  shifted by 1/4 field at a time increases the candidates from 16 to about 170, making it easier to secure a good
  position.
- **If the numbers are close, take the candidate without large debris around it**. If there is a large cluster at the
  edge of the field of view, a small positional shift brings it into view. **Choose by looking at the surroundings in
  the visualisation**, not just the values in the ranking table.
- **Decide acceptance numerically** (do not judge by eye that it "looks clean"). **There are two kinds of soiling, judged
  separately** (user remark):
  - **(A) Particulate debris** (holes, pull-out marks, deposits) … the fraction of the field of view occupied by dark
    connected clusters with area 2 µm² or more. **Accept if 0.5 % or less.**
  - **(B) Dark shadows** (regions that darken gradually) … **the brightness difference between the band of the outer
    10 % and the band immediately inside it**. **Accept if 4 % or less.**
- **Shadows cannot be judged by "magnitude of gradient"**. Sample tilt changes gradually over the whole area but does not
  hinder observation, whereas **a shadow drops sharply only at the edge**. **Judging by the dip of the minimum value
  falsely detects microstructural non-uniformity.**
- **A judgement that looks only at local deviation cannot pick up shadows**, because they are absorbed into the
  background side of the background subtraction and disappear. Always use (B) above in addition.
- **Do not rank the selection by area fraction alone. Look independently at "the largest cluster within the window"**.
  Area fraction cannot distinguish the case where "small particles are scattered" from the case where "there is one large
  cluster", so a position whose particulate fraction looked small at low magnification can be at a rejection level at
  high magnification because of one large cluster. **Make the three quantities — particulate fraction, shadow and largest
  cluster — dimensionless and rank by the worst value** (use 8 µm² as a guideline for the allowance for the largest
  cluster = 1/4 of the rejection level).
- **Do not apply high-magnification measured values to the low-magnification survey** (×500 is 0.10 µm/px and ×2000 is
  0.05 µm/px, a factor-of-2 difference in resolution). The survey is for producing **relative rankings within the same
  image**, and cannot be used to predict absolute values. **Always decide acceptance from the high-magnification
  measurement.**
- **ACB is applied per sample, so image contrast is not consistent between samples**. When comparing area fractions etc.
  between samples, **test that the metric does not depend on gain before** making a claim.
  How to test: apply an artificial gain to the same image (keeping mean brightness), and see whether the metric moves.
  **Vary it up to the point where the std equals that of the other sample, and show that the difference still cannot be
  explained.**
  - A metric whose threshold is "proportional to the image's own std" (top-hat image std × 1.5, etc.) **should not depend
    on gain within a range where saturation does not occur** (confirm by the test). If the metric hardly moves even when
    raised to the same contrast as the other sample, it can be separated whether the between-sample difference originates
    in contrast.
  - **Amplifying an image that uses up its grey-level range breaks it** (amplification saturates bright structures to
    white and the metric breaks down). On the side of raising the gain in the test, limit to samples with headroom in the
    grey-level range.
  - **Absolute values depend on the implementation** (absolute values change with whether defects are excluded). Report
    comparisons between samples **as ratios, and when comparing absolute values with external predictions such as
    equilibrium calculations, state the implementation**.
- **Keep the defect fraction consistent across samples**. If only one has a lot of debris when comparing, it is
  impossible to separate whether a difference in area fraction or number density is due to microstructure or debris.

```
🤖 set_detector(detector="BED-C")     # when viewing compositional contrast
🤖 capture_sem_image(sample_id=<id>, magnification=<magnification>,
                     search_area=False, align_focus=False)
```

- **The lower magnification limit is ×50. ×40 is rejected by the instrument with an argument error.**
- When the purpose is to confirm position, use `search_area=False` (searching moves it on its own, so it would not be a
  confirmation).
- After changing the detector, **apply ACB again** (switching to BED-C while still at the brightness for SED saturates).
- The image and a metadata `.txt` are saved as a pair. **The metadata contains the actual current, WD, magnification,
  field of view and stage coordinates**, so retrieve at least one as a record of conditions.

## 6. EDS

### 6-0. Before measuring, check that the EDS aperture is open — **do not skip**

**If it remains closed, X-rays do not reach the detector element, and only the counts drop by orders of magnitude.** The
characteristic X-rays reach the detector element through the EDS aperture, so the aperture must be open before an EDS
measurement.

```
🤖 get_eds_aperture_state   → confirm that state is open
🤖 open_eds_aperture        → operate only when close (does nothing if already open)
```

(`prepare_eds_measurement` does this internally, so call it on its own only when you want to check.)

- **It cannot be operated from the control program**, so it is done by screen operation on the instrument PC (via
  `command_server`). `start_eds_sequence` by default confirms that it is open before starting, and **does not start** if it cannot
  confirm it.
- **A `state` of `unknown` means "could not be read", not closed.** Look at the returned capture and recalibrate with
  `calibrate_eds_aperture` / `save_eds_aperture_template`.
- In an environment where calibration has not been done, the tools above stop with a note on "what should be measured".
  The procedure is in `EPMA_REMOTE_ACCESS.md` (not released) §6-5b. Until then, 🧑 check at the instrument and
  proceed with `start_eds_sequence(ensure_aperture_open=False)`.
- The state can be seen in real time on the instrument screen in "DT/CPS 表示" (DT/CPS display) and
  "EDS アパーチャーモニター" (EDS aperture monitor).
- **The most reliable is the "インスタント" (Instant) button**. Pressing it sets in one go:
  EDS aperture open, observation ON, OM lamp ON, the second-shortest EDS process time, probe scan ON, PCD OUT, probe
  diameter 0 (Focus).
- **If this check is neglected, the image is acquired normally and the EDS reservation also becomes `completed`, but only
  the counts are insufficient** — a failure that is hard to notice (the counts can be about 1/300 of the expectation).
- The guideline count rate is **30,000 cps** (PHA setting).

### 6-1. Preparation — **finish before the reservation**

```
🤖 prepare_eds_measurement(probe_current_a=1e-8)
      # ① OM focus → JOG ② aperture open ③ probe current
```

- **Always call it before `reserve_eds_analysis`.** OM AF moves Z and JOG moves X/Y/Z, so if executed after the
  reservation, **the analysis position on the field-of-view image and the actual analysis position diverge**. If the
  stage moves or the observation conditions change after analysis positions are registered, **reacquire the
  field-of-view image and register the analysis positions again**.
- If uncompleted reservations remain, it **refuses to execute** (so as not to invalidate them silently). If you intend to
  re-register positions, use `allow_existing_reservations=True`.
- Even if it fails partway, `steps` records how far it got.
- For the same reason, **do not call operations that move the stage (`run_jog` / `move_to_sample` /
  `find_sample_area`) after the reservation is made**. If called, retake the field-of-view image and analysis positions.
- **★ The SEM refocus with `realign_sem=True` runs as a single stage at the current magnification with a wide range, so it
  fails at high magnification**. The OM focusing stops with
  `SemError: cannot align the sample height: the SEM focus did not converge`
  (`sharpness varied by only 2%`, `sweep span 2.011 mm`), and **even with `realign_sem=False` it cannot be avoided,
  because the height check before OM AF runs in the same form**.
  The workaround is as follows; **do not omit the final SEM refocus** (see ★ in step 4):

  ```
  🤖 set_probe_current(target_a=1e-8)          # ① set the current for EDS (the focus shifts)
  🤖 start_capture_sem_image(sample_id=<sample>, align_focus=True) # ② focus with the ladder (omit the magnification argument)
  🤖 run_om_autofocus(wait=True)               # ③ adjust the sample height (Z)
  🤖 run_jog(repeat=1)                         # ④ backlash removal
  🤖 start_capture_sem_image(sample_id=<sample>, align_focus=True) # ⑤ ★ Z moved in ③④, so refocus
  ```

### 6-2. Condition setting, reservation and execution (**acquire composition by map**)

```
🤖 list_eds_condition_choices  → the names the instrument accepts for the stop condition, process time and resolution
🤖 set_eds_condition(kind="map", preset_kind=<the stop condition "number of sweeps">, preset_value=<number of sweeps>,
                     process_time=<the second-shortest process time>, resolution=<512 × 384 pixels>,
                     dwell_time_ms=0.05)
🤖 reserve_eds_analysis(kind="map", view_width=1280, view_height=960,
                        points=[[x1,y1],[x2,y2]])          # do not pass name
🤖 list_eds_reservations      → check the reservation contents
🤖 start_eds_sequence         → fire. Returns immediately
🤖 get_eds_count_rate         → ★ read "after" start
🤖 get_eds_status             → poll (state of each reservation: reserved → measuring → completed)
🤖 get_eds_result(guid=<guid>, kind="map", max_items=64, label="<sample name>")
      → judge success by summary.whole_spectrum_counts (total counts of the integrated spectrum within the rectangle).
        The numerical body is written to CSV/PNG under eds/, so read it with fetch_measurement_file
```

**Default measurement conditions** (the instrument is returned to these before the start of each run):
**accelerating voltage 15 kV / probe current 10 nA / EDS aperture Large / detector SED / ×50 / WD 11 mm**.
**Whether to change the conditions is up to your judgement as the person in charge of this run** (if changed, record the
basis and the measured values).

- **Area analysis (`kind="area"`) and point analysis (`kind="point"`) cannot be used** (the tool returns an error).
  Area analysis keeps the reservation in "measuring" without progressing; stopping it makes it completed, but the
  spectrum is 0 in all channels. Point analysis inserts the PCD right after acquisition starts, blocking the electron
  beam. **Acquire the composition within a rectangle from the whole spectrum of a map** (making the rectangle narrow
  also allows measuring a region close to a point).
- **Per-element counts (summary.elements, element maps) cannot be compared between samples.** If the set of elements
  found by the instrument's automatic qualitative analysis changes from sample to sample, the apportioning of overlaps
  and background changes. **When comparing compositions, recount the whole spectrum with the same windows using
  `analyze_eds_spectrum`** (pass the relpath of `..._spectrum.csv` included in `files` of `get_eds_result`, or the guid
  of the reservation. It returns background-subtracted net counts and ratios to Fe with errors; the spectrum itself is
  not included in the return value. Windows can be specified in keV; if omitted, Si, Cr, Mn, Fe).
  **The returned error is counting statistics only**, and does not include differences between fields of view. When
  claiming a difference between samples, measure another field of view on the same sample and use that difference as
  the yardstick.
- **Judge success by `summary.whole_spectrum_counts`.** Even if the reservation is completed, the content may be empty.
  If it does not reach 10,000 counts, `summary.warning` is attached. For a steel sample at 15 kV, 10 nA, Large, ×1000,
  512 × 384 pixels, 0.05 ms, one sweep gives about 1.65 million counts (takes 103 s, count rate 32 kcps, DT 10 %).
- **The aperture can be changed with `set_eds_aperture`** (Large / Medium / Small / Close. List with
  `list_eds_apertures`).
  With Medium the count rate is 1/6 (5.3 kcps), and one sweep extends to about 6 min.
  **Widening the aperture does not change the beam diameter, so the spatial resolution of images and analysis does not
  drop.**
- **The manual's guideline is DT (dead time) 20–30 %.** At Large and 10 nA it is 10 %; meeting this requires raising the
  current to about 30 nA (DT 26 %). However, **raising the current thickens the electron beam and lowers spatial
  resolution**. Raising DT does not increase total counts (it only halves the time needed).
- **Lowering the accelerating voltage raises the spatial resolution of analysis.** The range from which X-rays are
  emitted is about 0.7 µm at 15 kV and about 0.2 µm at 10 kV (Fe Kα). **It does not change with magnification.** The
  cost is counts: at 10 kV, Fe Kα drops to 1/3.3 and Cr and Mn to 1/1.7 (measured). **Ratios cannot be compared across
  voltages**, so if changing it, make it the same for all samples.
- **The time needed is longer than estimated.** One sweep at 512 × 384 pixels and 0.05 ms takes 103 s (not the roughly 10 s of
  number of pixels × dwell time). Decide the number of sweeps based on this.
- **After measurement, the instrument software remains in the EDS display.** Before live-image focusing or OM focus,
  return it with `set_sem_layout(mode="normal")`.
- **When an instrument dialog appears, all subsequent clicks become ineffective.** Sample movement and layout switching
  return "success" while doing nothing. Find the window of the instrument software's dialog with `list_device_windows`,
  read its content with `capture_window`, then close it with `click_device_window`.
  `move_to_sample` and `set_probe_current` detect the dialog and return an error.
- **After moving the sample, take one image at ×50 or ×1000 and confirm that you are on the steel.** If a map is
  acquired while the magnification is still low, resin enters the field of view, and the spectrum is mostly C, O, Si and
  Cu.
- **Passing `name` gives `RuntimeError`.** Omit it; the instrument then gives the reservation a default name.
- **The field-of-view size is the live image's 1280×960.** Passing the pixel count of the captured image gives an
  argument error.
- To stop, use `stop_eds_sequence(immediate=False)`. It runs to the end of the frame before stopping, so some
  reservations complete after the stop instruction. **Stop ≠ immediate abort.**
- When automatic qualitative analysis returns "main component only, 100 wt%", this may be not a pure substance but **a
  false negative due to insufficient counts**.

## 7. Retrieval and shutdown

```
🤖 list_measurement_files(subdir=<sample_id>)
🤖 fetch_measurement_file(relpath=<path>, mode="base64" | "text")
🤖 cleanup_sem_scratch(keep_latest=20)
🤖 set_observation(on=False)          # run first if shutdown is rejected because of unloading
🤖 shutdown_instrument()              # by default does not unload, keeps vacuum
```

- **By default it does not unload.** **Unloading makes the holder overview (`capture_holder_view`) a black image, and the
  sample positions can no longer be identified.** This happens even with unloading alone without venting to atmosphere.
  Recovery means redoing evacuation → loading, which takes several minutes, so even after observation has finished,
  **keep the holder loaded until the user instructs its removal**. Pass `extract=True` only when removing it.
- Venting to atmosphere requires `vent=True` and `confirm_vent=True` in addition to `extract=True` (an attempt to vent
  without unloading is refused). **If the next measurement is soon, keep the vacuum.**
- `fetch_measurement_file` is **only under the data root**. `..` is refused.
- Files over 20 MB cannot be retrieved. Reduce huge raw maps on the instrument side before retrieving.

---

## 8. Iron rules throughout

- **A timeout is not a failure.** Long-running operations (evacuation, focus search, EDS) outlast the synchronous call.
  **Check the actual state** with read tools before deciding the next step. **Do not blindly resend the same
  operation.**
- **Do not issue the next operation until the previous long-running process has finished.** If the instrument's control
  lock is still held, subsequent operations give lock-contention errors or time out. A hung process **may not have moved
  the stage** (this can be seen by checking the position with a read).
- **"The instrument accepted it" and "the intended measurement was made" are different.** Even if a reservation becomes
  `completed`, the counts may be insufficient. **Always verify the outcome by its content (counts, image).**
- **When using a function with no track record, start by confirming that the instrument works normally on a known
  sample.**
