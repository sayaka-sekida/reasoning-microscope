"""
Plug-in point for FE-EPMA control (the tools of the epma-local server).

In the paper, these tools were provided by a server that uses the instrument maker's
external control interface. That interface is covered by a non-disclosure agreement, so the
server's implementation is not included. Instead, the contract of the tool names, arguments
and return values shown to the agent is kept here. The user inherits EpmaBackend and
implements the methods with the means of controlling the instrument at hand.

Key points of the contract:
  - Return values are dicts. Failures are returned as {"error": "..."}, not as exceptions
    (the agent reads them and decides what to do next).
  - Processes that take minutes are started with start_*, which returns a job_id, and the
    result is received with get_job (waiting synchronously loses the result when the call
    is cut off).
  - Captured images and result files are saved under a data location decided by the
    implementation (the data root), and the path relative to it is returned. Read the
    contents with fetch_measurement_file.
  - Conditions described as "rejected before being sent to the instrument" (out-of-range
    values, missing steps) are blocked mechanically by the implementation. They are not left
    to the agent's judgement alone.

Among the defaults, the working distance (WD) band, the number of pixels in the field of
view, the number of holder slots, etc. are the values of the instrument used in the paper.
"""

from __future__ import annotations

from typing import Any

from ..plugin import tool


class EpmaBackend:
  """FE-EPMA control tools. Each method becomes one MCP tool."""


  @tool
  def epma_health_check(self) -> dict[str, Any]:
    """Return the health of the server, the connection to the instrument and the data root (**does not move anything**).

    Returns:
      control_available (whether the means of controlling the instrument is available) /
      control_connect_ok (result of actually connecting to check) / data_root /
      data_root_exists / server_time / running_jobs.
      While a capture or focusing job is using the instrument, it returns
      control_connect_ok=None and busy without waiting (then wait with get_job).
    """
    raise NotImplementedError

  @tool
  def get_instrument_status(self) -> dict[str, Any]:
    """Return the current state of the instrument (magnification, stage coordinates, WD) (**does not move anything**).

    Returns:
      magnification / stage (X, Y, Z, R, T, fine_z) / working_distance_mm.
      {"error": ...} if it cannot connect.
    """
    raise NotImplementedError

  @tool
  def get_epma_status(self) -> dict[str, Any]:
    """Read the EPMA-specific state at one point in time (**does not move anything**).

    Returns the observation conditions (magnification, accelerating voltage, detector, WD,
    probe number, stage), the analysis information (probe diameter, PCD, spot position,
    stigmation), the optical microscope (OM) lamp, the last result of the OM autofocus, the
    scan range and the holder. Use it when consistent values at one point in time are needed
    as a record of the conditions. Even if some items cannot be read, the whole is returned
    (error is put in their place).
    """
    raise NotImplementedError

  @tool
  def get_chamber_status(self) -> dict[str, Any]:
    """Return the current state of the vacuum, specimen exchange and observation together (**does not move anything**).

    Returns:
      vacuum_state (chamber_vacuum / chamber_air / chamber_evacuating /
      chamber_venting / exchange_air / exchange_evacuating),
      exchange_state (out / in / inserting / extracting / error),
      observation_on, accelerating_voltage_kv, exchange_allowed (a list of the exchange operations the instrument allows now, "in" / "out"; empty when none).
    """
    raise NotImplementedError

  @tool
  def get_field_of_view(self) -> dict[str, Any]:
    """Return the actual size of the field of view at the current magnification and the actual size per pixel (**does not move anything**).

    It tells "how many µm one pixel of the image is" without capturing an image, so it can
    be used to estimate movements.
    """
    raise NotImplementedError

  @tool
  def check_stage_z(self) -> dict[str, Any]:
    """Check whether the current stage Z is within the safe range (**does not move anything**).

    Use it to confirm that Z is within the expected range after Z has moved by a route that
    does not pass the server's safety check (the instrument's own autofocus, operations on
    the screen).
    """
    raise NotImplementedError

  @tool
  def get_pcd_state(self) -> dict[str, Any]:
    """Read whether the PCD (probe current detector) is inserted (**does not move anything**).

    **While it is in, the electron beam does not reach the specimen.** The image becomes
    completely black and EDS counts drop by orders of magnitude (on the instrument of the
    paper, 14-25 cps with it in and about 23,000 cps with it out). Yet the capture record
    looks normal and the EDS reservation becomes completed, so **you cannot notice it from
    the results**. When counts or images look wrong, read this first. Setting or measuring
    the probe current and starting an EDS acquisition may make the instrument insert the PCD
    and leave it in.

    Returns:
      pcd ("in" / "out") / state_code.
    """
    raise NotImplementedError

  @tool
  def get_probe_current(self) -> dict[str, Any]:
    """Read the current probe current (**when the PCD is out, it is not the beam current**).

    The meaning of the value depends on how it is measured (absorbed current, or beam
    current measured with the PCD). To know the beam current itself, use measure_probe_current.
    """
    raise NotImplementedError

  @tool
  def get_photo_scan_settings(self, index: int = 0) -> dict[str, Any]:
    """Read the scan settings for capture (scan speed, capture size, averaging, etc.)."""
    raise NotImplementedError

  @tool
  def get_live_sharpness(
    self,
    n_frames: int = 5,
    interval_ms: float = 50.0,
    roi_frac: float = 0.6,
    blur_sigma: float = 1.0,
  ) -> dict[str, Any]:
    """Read the sharpness (variance of the Laplacian) of the live image on the screen (the instrument does not move).

    Takes n_frames frames of the central roi_frac region of the live image and returns only
    the numbers calculated on the spot (the images are not transferred). For diagnosing the
    route used by autofocus_by_sharpness(source="live").
    **Retract the PCD before reading** (while it is in, the image is completely black).

    Returns:
      sharpness / blank (if true, no image was obtained: observation OFF, frozen, or
      acquisition failure) / frame_ms (time per frame) / roi / roi_source.
    """
    raise NotImplementedError

  @tool
  def get_sem_layout(self) -> dict[str, Any]:
    """Read whether the screen layout of the instrument software is normal (observation) or EDS (**changes neither the instrument nor the screen**).

    On some instruments, using EDS switches the screen to the EDS layout (a small live image
    next to the spectrum display), and it stays that way. Live-image sharpness, focusing and
    OM focus are evaluated in the normal layout, so they do not work correctly while the EDS
    layout remains.

    Returns:
      layout (normal / eds / unknown) / panel_width_frac (live image width / window width) /
      relpath (the captured screen).
    """
    raise NotImplementedError

  @tool
  def list_holder_names(self) -> dict[str, Any]:
    """Return the holder names registered in the instrument (the names to pass to prepare_observation)."""
    raise NotImplementedError


  @tool
  def prepare_observation(
    self,
    holder_name: str,
    accelerating_voltage_kv: float = 15.0,
    sample_height_mm: float = 0.0,
    scan_mode: int = 0,
    measure_probe: bool = False,
    probe_current_a: float = 0.0,
    wait_s: float = 25.0,
  ) -> dict[str, Any]:
    """Run the observation preparation in one call (evacuate -> insert -> accelerating voltage -> beam current -> start observation -> scan mode).

    The result of each stage is accumulated in steps, so even if it fails partway you can
    see how far it got.

    **It may return before evacuation has finished.** Then `prepared: False` and `pending`
    ("evacuate" / "insert") are included. **This is not an error**: check the progress with
    get_chamber_status, then call again with the same arguments to continue from where it
    stopped (each stage is idempotent; finished stages return `already` and are skipped).

    **When running in parallel with investigation, call it with `wait_s=0`** (it starts the
    evacuation and returns immediately). Start-up does not depend on "which specimen is
    measured under which conditions", so it may be started before calculations, literature
    search and planning.

    Args:
      holder_name: Holder name returned by list_holder_names.
      accelerating_voltage_kv: Accelerating voltage [kV].
      sample_height_mm: Specimen height [mm].
      scan_mode: Scan mode (a number defined by the instrument).
      probe_current_a: Target beam current [A] (e.g. 1e-8 = 10 nA). If 0, the current is not touched.
        For measurements involving comparison, pass the same value for all specimens and fix
        it before the first one.
      measure_probe: If True, insert the PCD after setting and measure the current (takes tens of seconds).
      wait_s: Upper limit [s] for waiting for evacuation and insertion. Keep it shorter than
        the server's request timeout (if longer, the server keeps holding the instrument
        after the call is cut off, and even the read-only tools cannot respond).
    """
    raise NotImplementedError

  @tool
  def shutdown_instrument(
    self,
    vent: bool = False,
    confirm_vent: bool = False,
    extract: bool = False,
  ) -> dict[str, Any]:
    """Shut down (insert PCD -> stop observation -> optionally extract -> optionally vent).

    By default it finishes **with the holder still inserted** and the vacuum kept (so the
    next measurement can start at once).
    **Extract with extract=True only when the user has instructed removal.** On some
    instruments, after extraction the holder overview (capture_holder_view) can no longer be
    captured, and locating the specimens has to start again from evacuation. To go as far as
    venting, pass extract=True, vent=True and confirm_vent=True (venting needs the holder
    extracted, so vent without extract is refused; with only one of vent and confirm_vent, it
    does not vent).
    """
    raise NotImplementedError

  @tool
  def set_observation(self, on: bool) -> dict[str, Any]:
    """Start or stop observation (electron beam irradiation). Does nothing if already in that state."""
    raise NotImplementedError


  @tool
  def set_accelerating_voltage(self, kv: float) -> dict[str, Any]:
    """Set the accelerating voltage [kV] (values outside the allowed range are rejected before being sent to the instrument)."""
    raise NotImplementedError

  @tool
  def set_probe_current(self, target_a: float, wait: bool = True) -> dict[str, Any]:
    """Automatically set the beam current to the target value (**changes the electron optics**).

    Uses the instrument's automatic beam current function, which adjusts the probe number,
    etc. to match the target.

    Args:
      target_a: Target beam current [A]. **The unit is A, not nA** (1e-8 for 10 nA).
        Values outside [1e-12, 1e-5] are rejected, to block order-of-magnitude mistakes
        before they are sent to the instrument.
      wait: If True, wait until the automatic process completes (default).

    Returns:
      target_a / probe_current_a (actual value read back after setting) / reported (value
      returned by the instrument and its kind) / deviation_ratio (deviation from the target).
      **Always check with deviation_ratio** (accepted and applied are different things).
      When the instrument shows an error dialog, dialog is returned. **On some instruments,
      all operations on the screen are disabled while a dialog is open** (stage moves and
      screen switches silently do nothing). Close it with click_device_window.
    """
    raise NotImplementedError

  @tool
  def measure_probe_current(self) -> dict[str, Any]:
    """Insert the PCD, measure the beam current and retract the PCD (**the instrument moves**).

    Reads after waiting for the current to stabilise (5 seconds or more). **The PCD may not
    come out after reading**, so it reads the PCD state, retracts it, reads again to check
    that it is out, and returns that in `pcd`.
    It does not return for tens of seconds, so do not send another operation right after it.
    To set the current, use set_probe_current.
    """
    raise NotImplementedError

  @tool
  def move_pcd(self, insert: bool) -> dict[str, Any]:
    """Insert / retract the PCD (probe current detector)."""
    raise NotImplementedError

  @tool
  def set_detector(self, detector: str, channel: int = -1) -> dict[str, Any]:
    """Switch the detector used for observation (given by detector name).

    Args:
      detector: Detector name. On the instrument of the paper, "SED" (secondary electrons),
        "BED-C" (backscattered electron composition image), etc.
        The accepted names are decided by the implementation; unknown names return error.
      channel: Channel number (-1 is the current channel).
    """
    raise NotImplementedError

  @tool
  def set_working_distance(self, wd_mm: float, autofocus: bool = True, source: str = "live") -> dict[str, Any]:
    """Set the WD (working distance) (**the instrument moves**; focusing is not done afterwards).

    **A call that includes focusing (autofocus=True, the default) returns error** (focusing
    takes minutes, and waiting synchronously loses the result). After
    set_working_distance(autofocus=False), focus with start_autofocus_by_sharpness and
    receive the result with get_job.

    The WD is the focus of the objective lens and is independent of the stage Z, so changing
    it never brings the specimen closer to the objective lens. Out-of-range values are
    rejected before being sent to the instrument.
    """
    raise NotImplementedError

  @tool
  def run_acb(self, verify: bool = True, magnification: int = 0) -> dict[str, Any]:
    """Apply automatic contrast and brightness (ACB) on its own (**the instrument moves**).

    **The instrument returning "executed" does not mean that ACB worked** (on the instrument
    of the paper, when 4 specimens were captured under the same conditions it worked on only
    1 image; the rest returned success without contrast, and that low contrast was misread as
    a difference in microstructure). Therefore, by default it is verified by the fraction of
    the brightness range used in the captured image, and if it fails, the field of view is
    shifted and ACB is applied again.

    **It does not need to be applied every time.** When to apply it: right after switching
    detectors, right after moving far to another specimen or field of view, and when `tone.ok`
    of a captured image was False.

    Args:
      verify: If False, only apply it without verification (returns `ok: None`).
        **Do not use unverified images for comparing contrast between specimens.**
      magnification: Magnification at which the verification image is captured. 0 keeps the current value.

    Returns:
      ok (True / False / None = cannot be judged) / attempts (tone of each attempt) / stage_offset_mm.
      A warning is attached when ok is not True.
    """
    raise NotImplementedError


  @tool
  def capture_holder_view(self, source: str = "topview") -> dict[str, Any]:
    """Capture an overview image of the holder and return its path.

    Args:
      source: "topview" (overview of the whole instrument software; the slots appear small) /
        "sns" (high-resolution overview for position adjustment; detection tends to be stable).
        Only looking is allowed with "topview"; detection and moves from it need allow_topview.
    """
    raise NotImplementedError

  @tool
  def detect_sample_position(
    self,
    holder_no: int,
    source: str = "sns",
    image_path: str = "",
    visualize: bool = True,
    expected_count: int = 0,
    allow_topview: bool = False,
  ) -> dict[str, Any]:
    """Detect the specimen position within a holder slot (**the instrument does not move**).

    Args:
      holder_no: Slot number (1-9 for the holder of the paper).
      source: "sns" (default) / "topview". If image_path is not given, a new image is captured
        from this source.
        "topview" landed several mm off on the resin every time on the instrument of the
        paper, so use it only together with allow_topview=True when the user explicitly
        instructs it.
      image_path: Give this to analyse an image already captured (no capture = the instrument
        is not touched).
      visualize: If True, save an image with the detected points overlaid and return its path
        (for visual checking).
      expected_count: **Number of specimens inserted** (a fact the instrument cannot read, so
        the caller passes it). If 1 or more is given, the detection settings are varied to
        **find the settings that give that number**. So as not to merely match the number,
        only settings for which neighbouring settings give the same number (a plateau) are adopted.

    Returns:
      detected / position (window_x, window_y are click coordinates) / candidates (number
      detected) / visualization (path of the visualisation image). If nothing is detected,
      detected=False and hints for adjustment.
      When expected_count is given, tuning and expected_matched are added.
      **Do not call move_to_sample while expected_matched is False** (it would be rejected).
    """
    raise NotImplementedError

  @tool
  def move_to_sample(
    self,
    holder_no: int,
    source: str = "sns",
    window_x: int = -1,
    window_y: int = -1,
    sns_x: float = -1,
    sns_y: float = -1,
    expected_count: int = 0,
    allow_topview: bool = False,
    allow_uncorrected: bool = False,
    allow_unmatched: bool = False,
  ) -> dict[str, Any]:
    """Move the stage to the detected specimen position (**the instrument moves**).

    If window_x / window_y are given, those coordinates are used without detecting again
    (recommended practice: check the result of detect_sample_position before moving). If
    neither is given (-1), it detects internally and then moves.
    **If you analysed the overview image yourself to get coordinates, pass sns_x / sns_y
    instead of window_x/y** (the conversion from image coordinates to operation coordinates
    includes a scale factor, not just a translation, so the server does it).

    However the coordinates were obtained, **a move that leaves the slot of the given
    holder_no is rejected before being sent to the instrument** (the distance from the
    centre is in slot_check of the result).

    On the instrument of the paper, one pixel of the overview corresponds to about 0.49 mm of
    the stage, and an embedded specimen 1-2 mm wide is only a few pixels. Use this tool only
    to get to the specimen; move the field of view by less than 1 mm with run_jog /
    center_on_image_point.

    **Confirm the move by the stage coordinates.** If it did not move, moved=False and error
    are returned.

    Procedure guards (all rejected before being sent to the instrument):
    - Rejected unless correct_stage_position has succeeded after insertion (lifted by allow_uncorrected).
    - When no coordinates are given (detection inside), the number of inserted specimens
      expected_count must be passed, and it is rejected if the detected number does not
      match. When window_x/y are given, expected_matched must be True in the latest
      detect_sample_position for that slot (lifted by allow_unmatched).
    - source="topview" is rejected without allow_topview.
    - After a move, the state is treated as "focus needed" until the SEM has been refocused
      (capturing without focusing adds a warning, and OM focus is rejected).
    """
    raise NotImplementedError

  @tool
  def calibrate_stage_reference(self) -> dict[str, Any]:
    """Calibrate the reference for stage position correction from **a state in which the current position is correct** (does not move the instrument).

    Detects and records the reference marker for alignment. Run it only once, while the
    marker is aligned.
    **Do not call it for routine insertions** (it breaks the reference).
    """
    raise NotImplementedError

  @tool
  def correct_stage_position(self) -> dict[str, Any]:
    """Correct the stage position by bringing the reference marker to its target position (**the instrument moves**).

    Gets the correction from the values saved by calibrate_stage_reference and the actual
    detection, and applies it. To prevent false detection, it stops if the correction is too large.
    **Call it first every time after insertion.** move_to_sample is rejected until it succeeds.
    """
    raise NotImplementedError

  @tool
  def center_on_image_point(
    self,
    x_px: float,
    y_px: float,
    image_width: int = 1280,
    image_height: int = 960,
    move: bool = True,
  ) -> dict[str, Any]:
    """Bring a point in the image to the centre of the field of view (**the stage moves**; XY only, Z does not move).

    It uses the correspondence between image pixels and actual size (derived from the
    magnification), so there is no need for trial and error with repeated captures.
    How to use: capture one image at low magnification (or get the live image with
    capture_live_view) -> pass the pixel coordinates of the point to be centred -> move in one go.

    Args:
      x_px / y_px: Pixel coordinates of the point to bring to the centre of the field of view
        (origin at the top left of the image area).
      image_width / image_height: Size of the image area those coordinates are on
        (images captured on the instrument of the paper are 1280x960 excluding the info bar).
      move: If False, only calculate and return the movement without moving the instrument (preview).

    Returns:
      magnification / fov_width_mm / fov_height_mm / mm_per_px / offset_px /
      stage_shift_mm, and with move=True, stage_before / stage_after.
      One move is limited to one field of view; larger requests are rejected before being
      sent to the instrument.
    """
    raise NotImplementedError

  @tool
  def run_jog(self, axes: list[str] | None = None, repeat: int = 1) -> dict[str, Any]:
    """Remove stage backlash (play in the gears) (**the stage moves**).

    Moving once and taking up the slack prevents the stage from stopping off position by the
    amount of play.
    **Unless this is done after focusing the OM, positions shift in EPMA measurements.**
    `align_om_focus` includes it by default. **The field of view may shift**, so if it is
    called after deciding the analysis field, get the field of view again after calling it.

    Args:
      axes: List of target axes ("X" / "Y" / "Z" / "T" / "R" / "fine_z"). If not given, X / Y / Z.
      repeat: Number of runs.

    Returns:
      axes / repeat / stage_before / stage_after / shift (movement) / moved /
      z_within_range (when Z is included).
    """
    raise NotImplementedError

  @tool
  def find_sample_area(self, magnification: int = 0, allow: bool = False) -> dict[str, Any]:
    """Search for the specimen boundary and move the stage towards the specimen (does not capture images).

    **Prohibited (use with allow=True only when the user explicitly instructs it).** With
    small embedded specimens it wanders without approaching the specimen (on the instrument of
    the paper, after searching 10 fields of view it ended up about 5 mm away from the specimen).
    Move to the specimen with move_to_sample.

    Returns:
      {"quadrant": 1..4 (quadrant containing the specimen), "stage": coordinates after the move}.
      With allow=False, the instrument is not touched and {"error": ...} is returned.
    """
    raise NotImplementedError


  @tool
  def run_om_autofocus(
    self,
    wait: bool = True,
    ensure_lamp: bool = True,
    allow_without_sem_focus: bool = False,
  ) -> dict[str, Any]:
    """Run the optical microscope (OM) autofocus (**the stage Z moves**).

    This is not an operation to make the image sharp; it **brings the specimen height to the
    focal position for X-ray analysis**.
    **Finish it before deciding the field of view and analysis area.** The instrument moves Z,
    so after running, the safe range is checked and returned as z_within_range. If false,
    check before going on to the next operation.

    Args:
      wait: If True, wait until completion and return the outcome (last_result) as well.
        False only starts it and returns immediately.
      ensure_lamp: If True, turn on the OM lamp before running.
      allow_without_sem_focus: Run even if high-magnification SEM focusing has not been done
        (rejected by default; True only when the user explicitly instructs it).

    Returns:
      focused / last_result (success|failure) / z_before / z_after /
      z_within_range / working_distance_mm.
    """
    raise NotImplementedError

  @tool
  def align_om_focus(
    self,
    realign_sem: bool = True,
    jog: bool = True,
    allow_without_sem_focus: bool = False,
  ) -> dict[str, Any]:
    """Set the OM focus = specimen height (Z), including backlash removal (**the stage moves**).

    Brings Z to the reference position, runs the OM autofocus, checks the outcome, removes
    backlash and then refocuses the SEM. **Skipping backlash removal shifts positions in EPMA
    measurements**, so it is done by default. For the OM autofocus alone use
    run_om_autofocus; for backlash removal alone use run_jog.

    Args:
      realign_sem: Refocus the SEM afterwards (default true).
      jog: Remove backlash after focusing (default true).
      allow_without_sem_focus: Without it, the call returns error unless the SEM has been focused
        at this position (the OM focus follows the SEM focus in the procedure).
    """
    raise NotImplementedError

  @tool
  def align_om_focus_by_cross(
    self,
    span_um: float = 0,
    step_um: float = 0,
    jog: bool = True,
    verify: bool = True,
    apply: bool = True,
    allow_without_sem_focus: bool = False,
  ) -> dict[str, Any]:
    """Move to the Z at which the split cross mark in the OM field of view overlaps (**the stage moves**).

    Proceeds in the order: sweep -> intersection of the V shape -> approach that Z from below
    -> capture again and check.
    The instrument's built-in OM autofocus only searches near the current Z and may return
    success even when not in focus, so the difference of this tool is that **the judgement is
    not left to the instrument**.

    Args:
      span_um / step_um: Sweep width and step [µm] (0 for the defaults 40 / 5). **If the focus
        is outside the range, the fit does not hold**, and strongest_mark (the Z where the mark
        was strongest) is returned.
      jog: Remove backlash after focusing (default true).
      verify: After focusing, capture again and check that the separation is below the threshold.
      apply: If false, only sweep and estimate; the stage stays at the starting Z (preview).
      allow_without_sem_focus: Without it, the call returns error unless the SEM has been focused
        at this position (the OM focus follows the SEM focus in the procedure).

    Returns:
      aligned / z_before / z_focus_mm / z_after / residual_um / fit / steps / warnings.
    """
    raise NotImplementedError

  @tool
  def align_sem_focus(
    self,
    magnifications: list[int] | None = None,
    run_acb: bool = False,
    run_auto_stigmator: bool = False,
  ) -> dict[str, Any]:
    """Focus the SEM (**catch the focus at x50-x100, and narrow the range at high magnification**; the instrument moves).

    **Cannot be called synchronously**: a call that includes focusing always returns error
    (focusing takes minutes, and waiting synchronously loses the result). Use
    start_capture_sem_image(align_focus=True, focus_magnifications=...) or
    start_autofocus_by_sharpness, and receive the result with get_job.

    The order is `ACB -> focus -> stigmation -> focus`. Stigmation shifts the focus, so always
    focus once more afterwards. Focusing is done by measuring the sharpness.
    **Do not try to focus at high magnification straight away.** Starting at high
    magnification from an out-of-focus state cannot find the sharpness peak at all, and the
    sweep returns "success" while stuck at the end of the search range. Catch the peak at
    x50-x100, where the depth of focus is large, then raise the magnification; in the
    high-magnification stages, sweep around the previous stage's WD with a range and step
    shrunk in inverse proportion to the magnification.

    Args:
      magnifications: Sequence of magnifications at which to focus. If not given, stages from
        x100 up to the current magnification are built automatically.
      run_acb: If True, apply ACB before the first stage and verify that it worked (not needed every time).
      run_auto_stigmator: If True, apply stigmation after focusing at the last stage and focus
        again (only when the image looks smeared in one direction).

    Returns:
      magnifications / steps (focusing result per stage) / acb / auto_stigmator / autofocus /
      working_distance_mm. **A warning is attached if no peak appears at the last stage.**
    """
    raise NotImplementedError

  @tool
  def autofocus_by_sharpness(
    self,
    wd_min_mm: float = 10.5,
    wd_max_mm: float = 11.5,
    bracket_steps: int = 7,
    tol_mm: float = 0.05,
    max_probes: int = 16,
    roi_frac: float = 0.6,
    source: str = "live",
    frames_per_probe: int = 5,
    settle_s: float | None = None,
    final_photo: bool = True,
    allow_outside_band: bool = False,
  ) -> dict[str, Any]:
    """Focus by moving the WD while measuring the sharpness (**the instrument moves**).

    **Cannot be called synchronously**: a call that includes focusing always returns error.
    Use start_autofocus_by_sharpness (same arguments) and receive the result with get_job.

    At each WD, the sharpness (variance of the Laplacian in the centre of the field of view)
    is measured. First the whole range is measured at coarse equal intervals to fix the
    interval containing the peak, and then that interval is narrowed by golden-section
    division. It ends when the interval is narrower than tol_mm.

    Source of the sharpness, source:
      - "live" (default): takes frames_per_probe frames of the live image and uses the median.
        **The live image catches up with a WD change only after a few seconds**, so a short
        wait shifts the peak in the sweep direction (on the instrument of the paper, it waited
        8 seconds).
      - "photo": captures an image at each point (several to a dozen or so seconds per point).
    **On either route, observation is turned ON and freeze is released before the sweep**
    (searching without an electron beam ends normally at a meaningless WD). If it cannot be
    turned ON, error.
    If final_photo=True, one image is captured at the best position to record the result.

    Args:
      wd_min_mm / wd_max_mm: Search range (default 10.5-11.5 mm; the band where the focus
        always lies on the instrument of the paper).
        Values outside the band are limited to within it (recorded in notes); a range that lies
        wholly outside the band returns error. The best value
        appearing at the end of the sweep does not mean that "the focus is outside the range".
        For a sweep with no peak (flat), it does not focus on the noise maximum but returns to
        the WD before the sweep (restored_to_start=true, focused=false).
      allow_outside_band: Explicit flag to sweep beyond the band (only when the user explicitly instructs it).
      bracket_steps: Number of measurement points for bracketing.
      tol_mm: Interval width at which the search stops.
      max_probes: Upper limit on the number of measurements (when reached, it stops with the best so far).
      roi_frac: Fraction of the centre of the field of view used for evaluation.
      frames_per_probe: Number of frames per point for live.
      settle_s: Wait for stabilisation after a WD change [s] (None for the implementation's default).

    Returns:
      best_wd_mm / focused / warnings / sweep_contrast / final / bracket, refine (measured
      values at each point) / n_probes / probe_s / elapsed_s. When focused=false, warnings
      contains the reason.
    """
    raise NotImplementedError

  @tool
  def start_autofocus_by_sharpness(
    self,
    wd_min_mm: float = 10.5,
    wd_max_mm: float = 11.5,
    bracket_steps: int = 7,
    tol_mm: float = 0.05,
    max_probes: int = 16,
    roi_frac: float = 0.6,
    source: str = "live",
    frames_per_probe: int = 5,
    settle_s: float | None = None,
    final_photo: bool = True,
    allow_outside_band: bool = False,
  ) -> dict[str, Any]:
    """**Start** the focusing sweep **and return immediately** (receive the result with get_job).

    The arguments are the same as autofocus_by_sharpness. The difference is that it does not wait.
    **If the capture magnification is x1000 or more, it focuses with captured images only,
    without the live image** (at high magnification the live-image sharpness hardly responds,
    and on the instrument of the paper images kept being captured at a WD 0.3 mm off focus).
    It sweeps coarsely at low magnification to find the peak position, then refines at the
    capture magnification. The whole takes about 10 minutes.

    Returns:
      job_id / kind / state / started_at. Afterwards, watch state with get_job(job_id)
      (running -> done / failed). If done, result has the same content as the synchronous version.
    """
    raise NotImplementedError


  @tool
  def capture_live_view(self) -> dict[str, Any]:
    """Take the live image on the screen, save it under the data root and return the path (the stage does not move).

    Capturing (capture_sem_image) involves scanning and takes tens of seconds per image.
    **Use this when you only want to check the field of view and decide the position.**
    **Retract the PCD before reading.**

    Typical use: look at the field of view with capture_live_view -> read the pixel
    coordinates of the point to be centred -> move to that point with center_on_image_point.

    Returns:
      image (path that can be retrieved) / roi / roi_source / size / image_area (rectangle
      within the ROI where the image actually appears) / pcd (result of the retraction).
      **When passing pixel coordinates to center_on_image_point, use the size of image_area,
      not size.**
    """
    raise NotImplementedError

  @tool
  def capture_sem_image(
    self,
    sample_id: str,
    magnification: int = 0,
    search_area: bool = False,
    align_focus: bool = True,
    focus_magnifications: list[int] | None = None,
    run_acb: bool = False,
    run_auto_stigmator: bool = False,
    allow_search: bool = False,
  ) -> dict[str, Any]:
    """Capture one SEM image (synchronous; **align_focus=True (with focusing) returns error**).

    Captures with focusing or field-of-view search take tens of seconds to minutes, and
    waiting synchronously loses the return value, so use start_capture_sem_image for captures
    with focusing. Settings whose scan takes a long time (scan speed 11 or more on the
    instrument of the paper) also return error without capturing.

    The save location is fixed to <sample_id>/ under the data root (the caller does not give a path).

    Args:
      sample_id: Specimen identifier (becomes the name of the save folder).
      magnification: Capture magnification. 0 keeps the current value.
      search_area: If True, automatically search for an area suitable for capture.
        **Prohibited (default False).** Use it only together with allow_search=True when the
        user explicitly instructs it (treated the same as find_sample_area).
      allow_search: Explicit flag to allow search_area=True.
      align_focus: If True, focus before capturing (catch the peak at x50-x100 and refine up
        to the capture magnification).
      focus_magnifications: Sequence of magnifications at which to focus. If not given, stages
        up to the capture magnification are built automatically.
      run_acb: If True, apply ACB before focusing and verify that it worked (not needed every time).
      run_auto_stigmator: If True, apply stigmation after focusing at the last stage and focus
        again (not needed every time).

    Returns:
      {"image": saved path, "size": [width, height] in pixels, "magnification": ..., "searched": ...,
      "focused": ..., "tone": ...}
      **`focused` means "whether a sharpness peak actually appeared"**, not whether focusing
      was run (whether it was run is `focus_requested`). When False, the image is out of focus,
      and its patterns and contrast must not be read as microstructure.
    """
    raise NotImplementedError

  @tool
  def start_capture_sem_image(
    self,
    sample_id: str,
    magnification: int = 0,
    search_area: bool = False,
    align_focus: bool = True,
    focus_magnifications: list[int] | None = None,
    run_acb: bool = False,
    run_auto_stigmator: bool = False,
    allow_search: bool = False,
  ) -> dict[str, Any]:
    """**Start** an SEM capture **and return immediately** (receive the result with get_job).

    The arguments are the same as capture_sem_image. The difference is that it does not wait.
    With focusing it takes tens of seconds to minutes, so use this in that case.

    Returns:
      job_id / kind / state / started_at. If done, result has the same content as capture_sem_image.
    """
    raise NotImplementedError

  @tool
  def set_photo_scan_settings(
    self,
    index: int = 0,
    scan_speed: int = -1,
    capture_size: int = -1,
    averaging: int = -1,
  ) -> dict[str, Any]:
    """Change the scan settings for capture (items given as -1 are kept as they are).

    With settings that take minutes per image (scan speed 11 or more on the instrument of the
    paper), capture with start_capture_sem_image (asynchronous). Check the new values in the
    return value (some items may not be applied even if given).
    """
    raise NotImplementedError

  @tool
  def cleanup_sem_scratch(self, keep_latest: int = 20) -> dict[str, Any]:
    """Delete, oldest first, the images for judgement generated during field-of-view search (result images are not touched)."""
    raise NotImplementedError


  @tool
  def prepare_eds_measurement(
    self,
    probe_current_a: float = 0.0,
    jog: bool = True,
    realign_sem: bool = True,
    allow_existing_reservations: bool = False,
    allow_without_sem_focus: bool = False,
  ) -> dict[str, Any]:
    """Run the preparation for EDS measurement in one call (**the stage moves**; call it "before" reserving).

    Performs, in order: OM focus (= specimen height adjustment) -> backlash removal -> open
    the EDS aperture -> set the beam current (only when `probe_current_a` is given).

    **Always call it before reserving analysis positions.** OM focus and backlash removal
    move the stage, so if they are run after reserving, the analysis positions on the field
    of view image and the actual analysis positions differ.
    While unfinished reservations remain, it refuses to run, so as not to silently invalidate them.

    Args:
      probe_current_a: Target beam current [A] (1e-8 for 10 nA). If 0, the current is not touched.
      jog: Whether to remove backlash after OM focus (default True).
      realign_sem: Whether to refocus the SEM after OM focus.
      allow_existing_reservations: Run even if unfinished reservations remain (the existing
        reservation positions will shift).
      allow_without_sem_focus: Run OM focus even if high-magnification SEM focusing has not been done.

    Returns:
      prepared / steps (result of each stage). Even if it fails partway, steps shows how far it got.
    """
    raise NotImplementedError

  @tool
  def list_eds_condition_choices(self) -> dict[str, Any]:
    """List from the instrument the values that can be passed to set_eds_condition (**does not touch the instrument**).

    Names written in descriptions or defaults may differ from the instrument (on the
    instrument of the paper, the default map resolution did not exist, and with the default
    it always failed). Do not guess names; look at the real ones here.

    Returns:
      The choices for each of resolution / process_time / spectrum_preset_kind /
      line_preset_kind / map_preset_kind.
    """
    raise NotImplementedError

  @tool
  def set_eds_condition(
    self,
    kind: str,
    preset_kind: str = "",
    preset_value: int = 0,
    process_time: str = "",
    auto_qualitative: bool = True,
    resolution: str = "",
    dwell_time_ms: float = 0.2,
  ) -> dict[str, Any]:
    """Set the EDS acquisition conditions (stop condition, process time, resolution).

    Args:
      kind: "spectrum" / "line" / "map".
      preset_kind: Kind of stop condition (real time, live time, number of sweeps, etc.).
        Use a name returned by list_eds_condition_choices. If empty, the default for each kind.
      preset_value: Value of the stop condition (seconds for time, count for number of sweeps).
        If 0, the default value for each kind.
      process_time: Process time (a name returned by list_eds_condition_choices). If empty, the default.
      auto_qualitative: Whether to run automatic qualitative analysis after acquisition.
      resolution / dwell_time_ms: map only. dwell accepts only the discrete values the instrument accepts.

    Returns:
      {"set": kind, ...} or {"error": ...} (out-of-range values are blocked here).
    """
    raise NotImplementedError

  @tool
  def get_eds_count_rate(self) -> dict[str, Any]:
    """Return the current EDS count rate (for checking that the measurement conditions are appropriate)."""
    raise NotImplementedError

  @tool
  def list_eds_apertures(self) -> dict[str, Any]:
    """Read the list of EDS detector apertures and the aperture currently in use (**changes nothing**).

    The instrument of the paper has 4: Large / Medium / Small / Close.
    """
    raise NotImplementedError

  @tool
  def set_eds_aperture(self, label: str) -> dict[str, Any]:
    """Set the EDS aperture to label (a name returned by list_eds_apertures).

    A wider aperture increases the solid angle for collecting X-rays and **raises the count
    rate without changing the beam current**. A dead time of 20-30 % is the guide; on the
    instrument of the paper, Medium at 10 nA gave only 2-4 %.

    Returns:
      label / before / detectors (the list after switching).
    """
    raise NotImplementedError

  @tool
  def get_eds_aperture_state(self) -> dict[str, Any]:
    """Read whether the EDS aperture is open or closed (**does not press or move anything**).

    If it stays closed, X-rays do not reach the detector element, and **the image is normal
    and the reservation is completed, but only the counts drop by orders of magnitude**.
    Always check before an EDS measurement.

    Returns:
      state (open / close / unknown) / scores / image (path of the image used for the judgement).
      unknown means "could not be read", not close.
    """
    raise NotImplementedError

  @tool
  def open_eds_aperture(self) -> dict[str, Any]:
    """Open the EDS aperture (**may operate the instrument's screen**).

    Does nothing if it is already open (idempotent). After the operation it reads the state
    again to verify, and returns error if it is not open (pressed is not taken to mean
    opened). When the state cannot be read (unknown), it returns error without operating
    blindly.

    Returns:
      state / was (state before the operation) / clicked (whether it operated) / image.
    """
    raise NotImplementedError

  @tool
  def close_eds_aperture_view(self) -> dict[str, Any]:
    """Close the window (count rate display) opened to view the aperture state (**the instrument does not move**).

    Returns already=True if it is already closed.
    """
    raise NotImplementedError

  @tool
  def calibrate_eds_aperture(
    self,
    monitor_window_name: str = "",
    open_monitor_xy: list[int] | None = None,
    status_xy: list[int] | None = None,
    open_item_xy: list[int] | None = None,
    close_item_xy: list[int] | None = None,
    state_roi: dict[str, int] | None = None,
    template_threshold: float = 0.0,
  ) -> dict[str, Any]:
    """Write the coordinates and judgement regions to the settings, for implementations that open and close the aperture by operating the screen.

    Pass only values measured on the real instrument (items not passed are kept as they are).
    Not needed for implementations that can open and close the aperture directly with the
    means of controlling the instrument.

    Args:
      monitor_window_name: Title of the window that shows the aperture state (partial match).
      open_monitor_xy: Coordinates [x, y] of the button that opens that window.
      status_xy: Coordinates [x, y] of the state display within the window.
      open_item_xy / close_item_xy: Coordinates of the "open" and "close" items that appear
        after pressing the state display.
      state_roi: Rectangle used for the state judgement {"x":..,"y":..,"width":..,"height":..}.
      template_threshold: Threshold of the template correlation (0 keeps the current value).

    Returns:
      calibrated (whether all items are present) / missing (items not calibrated) / the settings after saving.
    """
    raise NotImplementedError

  @tool
  def save_eds_aperture_template(
    self,
    state: str,
    x: int,
    y: int,
    width: int,
    height: int,
    image_path: str = "",
  ) -> dict[str, Any]:
    """Cut out the aperture state display and save it as a template for the judgement (for implementations that read the state from the screen).

    Args:
      state: "open" / "close". If the open display differs with the aperture size, add it
        with a name prefixed by open_ (e.g. "open_large").
      x / y / width / height: Rectangle to cut out.
      image_path: Give this to use an image already captured (if omitted, a new capture).
    """
    raise NotImplementedError

  @tool
  def reserve_eds_analysis(
    self,
    kind: str,
    view_width: int,
    view_height: int,
    points: list[list[float]],
    name: str = "",
  ) -> dict[str, Any]:
    """Add an EDS analysis to the reservation list (line / map).

    **Use "map" when you want the composition.** The overall spectrum of the result is the
    integrated spectrum of that rectangle. Specifying a narrow rectangle also gives the
    composition of a region close to a point.
    On the instrument of the paper, "area" and "point" gave no counts, so they are not
    accepted (error is returned).

    Args:
      kind: "map" (area analysis; get the composition with this) / "line" (line analysis).
      view_width / view_height: Size of the field of view (pixels). Match the instrument's current image size.
      points: Two analysis positions [[start x, y], [end x, y]].
      name: Reservation name. The instrument may not accept it, so normally omit it (the
        instrument's default name is given).

    Returns:
      {"reserved": kind, "points": ...} or {"error": ...} (outside the field of view, wrong number of points, etc.).
    """
    raise NotImplementedError

  @tool
  def list_eds_reservations(self) -> dict[str, Any]:
    """Return the reservation list (with kind, state, shape and position; including the identifier guid of each reservation)."""
    raise NotImplementedError

  @tool
  def start_eds_sequence(
    self,
    ensure_aperture_open: bool = True,
    keep_pcd_out_s: float = 0.0,
    pcd_watch_interval_s: float = 0.5,
  ) -> dict[str, Any]:
    """Start running the reservations and return immediately (watch the progress with get_eds_status).

    Returns error when there is no reservation (to prevent empty runs).
    **OM focus and backlash removal are not done here** (the reserved analysis positions would shift).
    Finish them with prepare_eds_measurement before reserving.

    With ensure_aperture_open=True (default), the EDS aperture is opened before starting.
    Running with it closed makes **only the counts drop by orders of magnitude**, so this
    stops it mechanically. **It also makes sure the electron beam reaches the specimen**
    (observation ON + PCD retracted). The aperture and the PCD block the beam in different
    ways, so unless both are checked, the same kind of failure occurs.

    If the instrument re-measures the beam current during acquisition (which involves
    inserting the PCD), the electron beam does not reach the specimen during that time, and
    the failure looks like success. If `keep_pcd_out_s` is positive, the PCD is watched for
    that many seconds and retracted again whenever it is inserted. This overrides an intended
    behaviour of the instrument, so normalisation by beam current may stop working (properly,
    the re-measurement should be stopped in the instrument settings).

    Args:
      ensure_aperture_open: Whether to open the aperture before starting.
      keep_pcd_out_s: Seconds to watch the PCD and retract it again (default 0 = do not watch).
      pcd_watch_interval_s: Watch interval [s].
    """
    raise NotImplementedError

  @tool
  def get_eds_status(self) -> dict[str, Any]:
    """Return the execution state of the EDS reservations and the progress of each reservation.

    Returns:
      executing_state (of the whole queue: idle / queued / running / paused), running, completed,
      total, errors (reservations that ended in error), reservations (each with its own state:
      reserved / measuring / completed / paused / error).
    """
    raise NotImplementedError

  @tool
  def stop_eds_sequence(self, immediate: bool = False, skip_current: bool = False) -> dict[str, Any]:
    """Stop the running EDS reservations, or skip the current one.

    Args:
      immediate: If True, stop immediately; if False, stop at the end of the frame / line (default).
      skip_current: If True, do not stop but skip only the running one and go on to the next.
    """
    raise NotImplementedError

  @tool
  def get_eds_result(
    self,
    guid: str,
    kind: str = "spectrum",
    max_items: int = 256,
    save_files: bool = True,
    label: str = "",
  ) -> dict[str, Any]:
    """Get one EDS analysis result, and write the numerical data to files.

    **Putting everything in the return value makes it too large and it gets cut off**, so the
    spectrum and map numbers are written as CSV and PNG to `eds/` under the data root, and only
    a summary and the paths are returned. Read the contents with fetch_measurement_file.

    **Per-element counts (summary.elements / element maps) cannot be used to compare
    specimens.** When the set of elements found by the instrument's automatic qualitative
    analysis changes between specimens, the apportioning of overlaps and background changes.
    **To compare compositions, recount the overall spectrum with the same windows using
    analyze_eds_spectrum.**

    Args:
      guid: Reservation identifier returned by list_eds_reservations / get_eds_status.
      kind: "spectrum" / "line" / "map" (match the kind of the reservation).
      max_items: Number of elements to which arrays in the return value are truncated.
      save_files: If False, do not write files and only return the value.
      label: Mark added to the start of the file names written (specimen name, etc.).

    Returns:
      summary (total counts of the overall spectrum, counts per element), files (relative
      paths of the files written, including the overall spectrum `..._spectrum.csv`), result
      (the truncated result).
    """
    raise NotImplementedError

  @tool
  def analyze_eds_spectrum(
    self,
    relpath: str = "",
    guid: str = "",
    windows: dict | None = None,
    reference: str = "Fe",
  ) -> dict[str, Any]:
    """Integrate a saved overall spectrum over windows, and return background-subtracted net counts and ratios (**the instrument does not move**).

    **Use this to compare compositions between specimens.** Recount all specimens with the same windows.

    Args:
      relpath: CSV of the overall spectrum written by get_eds_result (`eds/..._spectrum.csv`).
      guid: Instead of relpath, pass a reservation identifier to read directly from the result
        remaining in the instrument.
      windows: Windows [keV]. `{"Cr": {"peak": [5.31, 5.51], "bg": [[5.11, 5.25], [5.57, 5.71]]}, ...}`.
        If omitted, the default windows for Si, Cr, Mn and Fe are used (returned in `defaults_used`).
      reference: Element used as the denominator of the ratios (default Fe).

    Returns:
      total_counts / fe_peak_ch (check of the energy calibration) / lines (per element gross,
      background, net, net_error, ratio_to_<reference>, ratio_error). **The errors are
      counting statistics only** and do not include differences between fields of view.
    """
    raise NotImplementedError


  @tool
  def set_sem_layout(self, mode: str = "normal") -> dict[str, Any]:
    """Set the screen layout of the instrument software to normal ("normal") or EDS ("eds") (**operates the screen**).

    Does nothing if it is already in that layout. After switching, it reads again to check.
    After finishing an EDS measurement, return to "normal" before using live-image focusing
    or OM focus.

    Returns:
      layout / was (before the operation) / clicked (whether it operated).
    """
    raise NotImplementedError

  @tool
  def list_device_windows(self, keyword: str = "") -> dict[str, Any]:
    """Return the list of windows open on the PC that operates the instrument (**changes neither the instrument nor the screen**).

    capture_window chooses a window by title, so check the title here before capturing.

    Args:
      keyword: Filter by partial match of the title. If empty, all.

    Returns:
      count / truncated / windows (title / size / rect / visible / minimized).
      **Capturing a window whose minimized is true does not show its contents.**
    """
    raise NotImplementedError

  @tool
  def capture_window(self, window_name: str, tag: str = "") -> dict[str, Any]:
    """Capture any window on the PC that operates the instrument and return a path that can be retrieved (**the instrument does not move**).

    A general entry point for checking analysis condition windows, progress dialogs, error
    displays, etc. Use it to **check visually that an operation worked as intended**. If the
    window does not exist, it does not open it.
    **Captured is not the same as visible.** Capture succeeds even when the window is
    minimised, hidden behind other windows or not yet drawn, and an image with no content is
    returned. When `looks_blank` is true, suspect the state of the screen.

    Args:
      window_name: Window title.
      tag: Mark added to the saved name. Use it when capturing the same window repeatedly to
        compare before and after an operation.

    Returns:
      relpath (can be passed as it is to fetch_measurement_file(relpath, mode="base64")) / size /
      mean / std / looks_blank.
    """
    raise NotImplementedError

  @tool
  def click_device_window(self, window_name: str, x: int, y: int, double: bool = False) -> dict[str, Any]:
    """Click the coordinates (x, y) in a window on the PC that operates the instrument (**operates the screen**; does not open windows).

    The use is to close dialogs shown by the instrument (such as a failure to set the beam
    current). On some instruments, all operations on the instrument software are disabled
    while a dialog is open.

    Args:
      window_name: Window title (partial match).
      x / y: Coordinates with the origin at the top left of the window (the same origin as the
        image of capture_window).
      double: If True, double-click.

    Returns:
      clicked / response. Check the state after clicking with capture_window.
    """
    raise NotImplementedError


  @tool
  def list_measurement_files(self, subdir: str = "", pattern: str = "*", limit: int = 200) -> dict[str, Any]:
    """List the measurement result files under the data root, newest first.

    Args:
      subdir: Subfolder relative to the data root (if omitted, recursively from the root).
      pattern: File name filter in fnmatch format (e.g. "*.csv").
      limit: Maximum number of entries returned.

    Returns:
      files: [{path (relative), size_bytes, mtime}] in descending order of mtime.
    """
    raise NotImplementedError

  @tool
  def fetch_measurement_file(self, relpath: str, mode: str = "auto") -> dict[str, Any]:
    """Return the contents of a measurement result file (under the data root only).

    Args:
      relpath: Relative path returned by list_measurement_files, etc.
      mode: "auto" (decide whether it is text, then text or base64) / "text" / "base64".

    Returns:
      text or content_base64, and size_bytes / encoding.
      Files over the limit return error (reduce large raw data before retrieving it).
    """
    raise NotImplementedError

  @tool
  def get_job(self, job_id: str = "") -> dict[str, Any]:
    """Return the state of a started job and, if finished, its result (**the instrument does not move**).

    Args:
      job_id: If omitted, **the most recently started job** is shown.

    Returns:
      job_id / kind / state (running / done / failed) / elapsed_s, and result when done,
      error when failed.
      **Even when state is done, result may contain an error** (it ran to the end but the
      content failed). Judge success by looking into result.
    """
    raise NotImplementedError

  @tool
  def list_jobs(self) -> dict[str, Any]:
    """Return the list of started jobs, newest first (without the result bodies; **does not move anything**)."""
    raise NotImplementedError
