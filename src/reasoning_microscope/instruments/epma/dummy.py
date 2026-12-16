"""
Dummy FE-EPMA backend (for checking the wiring).

It does not operate the instrument and returns a fixed state and all-black images. Use it
to confirm that the server starts, the tools are listed, and the flow capture -> job ->
file retrieval works. The values have no meaning. Images are written to a folder in the system's
temporary folder (reasoning_microscope_epma_dummy), not under RM_HOME.
"""

from __future__ import annotations

import base64
import fnmatch
import inspect
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

from ..plugin import tool_names
from .interface import EpmaBackend

_NOTE = "dummy backend: the instrument was not operated"


class DummyEpmaBackend(EpmaBackend):
  """Return fixed values without operating the instrument."""

  def __init__(self, data_root: Path | None = None) -> None:
    self.root = Path(data_root or Path(tempfile.gettempdir()) / "reasoning_microscope_epma_dummy")
    self.jobs: dict[str, dict[str, Any]] = {}
    self.last_job = ""
    # State for the procedure guards that the tool descriptions promise
    self.stage_corrected = False
    self.sem_focused = False
    self.matched_slots: set[int] = set()
    self.pending_reservations = 0
    self.scan_speed = 0

  def epma_health_check(self) -> dict[str, Any]:
    return {
      "dummy": True, "control_available": False, "control_connect_ok": None,
      "data_root": str(self.root), "data_root_exists": self.root.exists(),
      "server_time": time.strftime("%Y-%m-%dT%H:%M:%S"), "running_jobs": [],
    }

  def get_instrument_status(self) -> dict[str, Any]:
    return {
      "dummy": True, "magnification": 100,
      "stage": {"X": 0.0, "Y": 0.0, "Z": 0.0, "R": 0.0, "T": 0.0, "fine_z": 0.0},
      "working_distance_mm": 11.0,
    }

  def get_chamber_status(self) -> dict[str, Any]:
    return {
      "dummy": True, "vacuum_state": "chamber_vacuum", "exchange_state": "in",
      "observation_on": False, "accelerating_voltage_kv": 15.0, "exchange_allowed": [],
    }

  @staticmethod
  def _search_refused(kwargs: dict[str, Any]) -> dict[str, Any] | None:
    if kwargs.get("search_area") and not kwargs.get("allow_search"):
      return {"error": "search_area=True needs allow_search=True (use it only when the user explicitly instructs it)"}
    return None

  def capture_sem_image(self, sample_id: str, magnification: int = 0, **kwargs: Any) -> dict[str, Any]:
    refused = self._search_refused(kwargs)
    if refused:
      return refused
    if kwargs.get("align_focus", True):
      return {"error": "align_focus=True is not allowed in the synchronous call; use start_capture_sem_image"}
    if self.scan_speed >= _SLOW_SCAN_SPEED:
      return {"error": f"scan speed {self.scan_speed} takes minutes per image; use start_capture_sem_image"}
    return self._capture(sample_id, magnification, focus_requested=False)

  def start_capture_sem_image(self, sample_id: str, magnification: int = 0, **kwargs: Any) -> dict[str, Any]:
    refused = self._search_refused(kwargs)
    if refused:
      return refused
    focus = bool(kwargs.get("align_focus", True))
    if focus:
      self.sem_focused = True
    return self._finish_job("capture_sem_image", self._capture(sample_id, magnification, focus_requested=focus))

  def capture_live_view(self) -> dict[str, Any]:
    rel = self._write_blank("live", "live_view.png")
    return {"dummy": True, "image": rel, "size": [1280, 960], "image_area": [0, 0, 1280, 960], "roi_source": "dummy"}

  def start_autofocus_by_sharpness(self, **kwargs: Any) -> dict[str, Any]:
    lo, hi = float(kwargs.get("wd_min_mm", 10.5)), float(kwargs.get("wd_max_mm", 11.5))
    notes = []
    if not kwargs.get("allow_outside_band") and (lo < 10.5 or hi > 11.5):
      lo, hi = max(lo, 10.5), min(hi, 11.5)
      notes.append(f"the search range was limited to the band: {lo}-{hi} mm")
    if lo >= hi:
      return {"error": f"empty search range: {lo}-{hi} mm"}
    self.sem_focused = True
    result = {"dummy": True, "best_wd_mm": round((lo + hi) / 2, 3), "focused": False, "warnings": [_NOTE],
              "notes": notes, "arguments": kwargs}
    return self._finish_job("autofocus_by_sharpness", result)

  def get_job(self, job_id: str = "") -> dict[str, Any]:
    job = self.jobs.get(job_id or self.last_job)
    return dict(job) if job else {"error": f"no such job: {job_id or '(none started)'}"}

  def list_jobs(self) -> dict[str, Any]:
    jobs = [{k: v for k, v in j.items() if k != "result"} for j in self.jobs.values()]
    return {"jobs": list(reversed(jobs))}

  def list_measurement_files(self, subdir: str = "", pattern: str = "*", limit: int = 200) -> dict[str, Any]:
    base = self._safe(subdir)
    if not base.exists():
      return {"files": []}
    files = [p for p in base.rglob("*") if p.is_file() and fnmatch.fnmatch(p.name, pattern)]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return {"files": [
      {"path": p.relative_to(self.root).as_posix(), "size_bytes": p.stat().st_size, "mtime": p.stat().st_mtime}
      for p in files[:limit]
    ]}

  def fetch_measurement_file(self, relpath: str, mode: str = "auto") -> dict[str, Any]:
    path = self._safe(relpath)
    if not path.is_file():
      return {"error": f"not found: {relpath}"}
    data = path.read_bytes()
    if mode == "text" or (mode == "auto" and path.suffix.lower() in {".csv", ".txt", ".json"}):
      return {"text": data.decode("utf-8", errors="replace"), "size_bytes": len(data), "encoding": "utf-8"}
    return {"content_base64": base64.b64encode(data).decode("ascii"), "size_bytes": len(data), "encoding": "base64"}

  def _capture(self, sample_id: str, magnification: int, *, focus_requested: bool) -> dict[str, Any]:
    rel = self._write_blank(sample_id, f"{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}.png")
    return {
      "dummy": True, "image": rel, "size": [1280, 960], "magnification": magnification or 100, "searched": False,
      "focus_requested": focus_requested, "focused": False, "tone": {"ok": False},
      "warnings": [_NOTE] + ([] if focus_requested or self.sem_focused
                             else ["the stage moved since the last SEM focus; refocus before trusting the image"]),
    }

  def _write_blank(self, folder: str, name: str) -> str:
    import cv2
    import numpy as np

    out = self._safe(folder) / name
    out.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out), np.zeros((960, 1280), dtype=np.uint8))
    return out.relative_to(self.root).as_posix()

  def _finish_job(self, kind: str, result: dict[str, Any]) -> dict[str, Any]:
    job_id = uuid.uuid4().hex[:12]
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    self.jobs[job_id] = {"job_id": job_id, "kind": kind, "state": "done", "started_at": now, "elapsed_s": 0.0, "result": result}
    self.last_job = job_id
    return {"job_id": job_id, "kind": kind, "state": "running", "started_at": now}

  def _safe(self, rel: str) -> Path:
    """Reject a path that points outside the data root."""
    path = (self.root / rel).resolve()
    if path != self.root.resolve() and self.root.resolve() not in path.parents:
      raise ValueError(f"path outside the data root: {rel}")
    return path

  def set_probe_current(self, target_a: float, wait: bool = True) -> dict[str, Any]:
    if not 1e-12 <= float(target_a) <= 1e-5:
      return {"error": f"target_a={target_a!r} A is outside [1e-12, 1e-5] A (the unit is A, not nA)"}
    return {"dummy": True, "tool": "set_probe_current", "note": _NOTE,
            "arguments": {"target_a": target_a, "wait": wait}}


_HOLDER_SLOTS = range(1, 10)
_DUMMY_SAMPLES_PER_SLOT = 1
_DETECTORS = ("SED", "BED-C")
_SLOW_SCAN_SPEED = 11
_OVERVIEW_PX = (1280, 960)
_KV_RANGE = (0.5, 30.0)
_WD_RANGE_MM = (5.0, 25.0)
_ASKED = "(use it only when the user explicitly instructs it)"


def _with_defaults(name: str, kwargs: dict[str, Any]) -> dict[str, Any]:
  """Return the arguments with the interface defaults filled in."""
  sig = inspect.signature(getattr(EpmaBackend, name))
  bound = sig.bind(None, **kwargs)
  bound.apply_defaults()
  return {k: v for k, v in bound.arguments.items() if k != "self"}


def _guard(backend: DummyEpmaBackend, name: str, a: dict[str, Any]) -> dict[str, Any] | None:
  """Refuse the calls that the tool descriptions say are rejected before reaching the instrument.

  The ranges (slot numbers, accelerating voltage, WD) are the dummy's own values; a real
  backend uses the ranges of its instrument.
  """
  if name in ("autofocus_by_sharpness", "align_sem_focus"):
    return {"error": f"{name} cannot be called synchronously; use start_capture_sem_image(align_focus=True) "
                     "or start_autofocus_by_sharpness and read the result with get_job"}
  if name in ("prepare_observation", "prepare_eds_measurement"):
    current = float(a.get("probe_current_a") or 0.0)
    if current and not 1e-12 <= current <= 1e-5:
      return {"error": f"probe_current_a={current!r} A is outside [1e-12, 1e-5] A (the unit is A, not nA)"}
  if name == "set_detector" and a.get("detector") not in _DETECTORS:
    return {"error": f"unknown detector: {a.get('detector')!r} (the dummy accepts {list(_DETECTORS)})"}
  if name == "find_sample_area" and not a.get("allow"):
    return {"error": f"find_sample_area needs allow=True {_ASKED}"}
  if name in ("detect_sample_position", "move_to_sample"):
    if int(a["holder_no"]) not in _HOLDER_SLOTS:
      return {"error": f"holder_no={a['holder_no']} is not a slot of the holder (1-9)"}
    if a.get("source") == "topview" and not a.get("allow_topview"):
      return {"error": f"source='topview' needs allow_topview=True {_ASKED}"}
  if name == "move_to_sample":
    if not backend.stage_corrected and not a.get("allow_uncorrected"):
      return {"error": "run correct_stage_position after insertion first (allow_uncorrected=True lifts this)"}
    given = a["window_x"] >= 0 or a["window_y"] >= 0 or a["sns_x"] >= 0 or a["sns_y"] >= 0
    if any(float(a[k]) > _OVERVIEW_PX[i % 2] for i, k in enumerate(("window_x", "window_y", "sns_x", "sns_y"))):
      return {"error": "the coordinates leave the slot (the dummy has no slot geometry and only refuses points "
                       f"outside its {_OVERVIEW_PX[0]}x{_OVERVIEW_PX[1]} overview)"}
    if not given and int(a["expected_count"]) < 1:
      return {"error": "pass expected_count (the number of inserted specimens) when no coordinates are given"}
    if given and int(a["holder_no"]) not in backend.matched_slots and not a.get("allow_unmatched"):
      return {"error": "the latest detect_sample_position for this slot did not have expected_matched=True "
                       "(allow_unmatched=True lifts this)"}
  if name in ("run_om_autofocus", "align_om_focus", "align_om_focus_by_cross", "prepare_eds_measurement"):
    if not backend.sem_focused and not a.get("allow_without_sem_focus"):
      return {"error": "focus the SEM first (start_capture_sem_image(align_focus=True)); "
                       f"allow_without_sem_focus=True lifts this {_ASKED}"}
  if name == "prepare_eds_measurement" and backend.pending_reservations and not a.get("allow_existing_reservations"):
    return {"error": "unfinished EDS reservations remain (allow_existing_reservations=True runs anyway)"}
  if name == "set_working_distance":
    if a.get("autofocus"):
      return {"error": "a call that includes focusing is not allowed; pass autofocus=False and focus with "
                       "start_autofocus_by_sharpness"}
    if not _WD_RANGE_MM[0] <= float(a["wd_mm"]) <= _WD_RANGE_MM[1]:
      return {"error": f"wd_mm={a['wd_mm']} is outside the allowed range {_WD_RANGE_MM} mm"}
  if name == "set_accelerating_voltage" and not _KV_RANGE[0] <= float(a["kv"]) <= _KV_RANGE[1]:
    return {"error": f"kv={a['kv']} is outside the allowed range {_KV_RANGE} kV"}
  if name == "center_on_image_point":
    w, h = int(a["image_width"]), int(a["image_height"])
    if not (0 <= float(a["x_px"]) <= w and 0 <= float(a["y_px"]) <= h):
      return {"error": "the point is outside the image; one move is limited to one field of view"}
  if name == "reserve_eds_analysis":
    if a.get("kind") not in ("map", "line"):
      return {"error": f"kind={a.get('kind')!r} is not accepted (use 'map' or 'line')"}
    points = a.get("points") or []
    if len(points) != 2 or any(len(pt) != 2 for pt in points):
      return {"error": "points must be two positions [[x1, y1], [x2, y2]]"}
    w, h = float(a["view_width"]), float(a["view_height"])
    if any(not (0 <= float(x) <= w and 0 <= float(y) <= h) for x, y in points):
      return {"error": f"a point is outside the field of view ({w:g}x{h:g})"}
  if name == "set_eds_condition":
    if a.get("kind") not in ("spectrum", "line", "map"):
      return {"error": f"kind={a.get('kind')!r} is not one of 'spectrum', 'line', 'map'"}
    if float(a.get("dwell_time_ms") or 0) <= 0 or float(a.get("preset_value") or 0) < 0:
      return {"error": "dwell_time_ms must be positive and preset_value not negative"}
  if name == "shutdown_instrument" and a.get("vent") and a.get("confirm_vent") and not a.get("extract"):
    return {"error": "venting needs the holder extracted first; pass extract=True as well"}
  if name == "start_eds_sequence" and not backend.pending_reservations:
    return {"error": "there is no EDS reservation (reserve with reserve_eds_analysis first)"}
  return None


def _record(backend: DummyEpmaBackend, name: str, a: dict[str, Any], result: dict[str, Any]) -> None:
  """Advance the procedure state after an accepted call."""
  if name == "correct_stage_position":
    backend.stage_corrected = True
  elif name in ("capture_holder_view", "detect_sample_position"):
    # a blank stand-in for the overview or visualisation image, under _holder_view/ as on the instrument
    result["image"] = backend._write_blank("_holder_view", f"{name}_{time.strftime('%Y%m%d_%H%M%S')}.png")
  if name == "detect_sample_position":
    slot = int(a["holder_no"])
    # the dummy holder has exactly one sample in each slot
    matched = int(a.get("expected_count") or 0) == _DUMMY_SAMPLES_PER_SLOT
    result["found"] = _DUMMY_SAMPLES_PER_SLOT
    result["expected_matched"] = matched
    (backend.matched_slots.add if matched else backend.matched_slots.discard)(slot)
  elif name == "move_to_sample":
    backend.sem_focused = False
  elif name == "reserve_eds_analysis":
    backend.pending_reservations += 1
  elif name == "set_photo_scan_settings" and int(a.get("scan_speed", -1)) >= 0:
    backend.scan_speed = int(a["scan_speed"])
  elif name == "start_eds_sequence":
    backend.pending_reservations = 0
  elif name == "shutdown_instrument":
    result["vented"] = bool(a.get("vent") and a.get("confirm_vent"))
    result["extracted"] = bool(a.get("extract"))
    backend.stage_corrected = backend.stage_corrected and not a.get("extract")


def _dummy_method(name: str):
  def method(self, **kwargs: Any) -> dict[str, Any]:
    try:
      args = _with_defaults(name, kwargs)
    except TypeError as exc:
      return {"error": f"{name}: {exc}"}
    refused = _guard(self, name, args)
    if refused:
      return refused
    result = {"dummy": True, "tool": name, "note": _NOTE, "arguments": kwargs}
    _record(self, name, args, result)
    return result

  method.__name__ = name
  return method


for _name in tool_names(EpmaBackend):
  if _name not in vars(DummyEpmaBackend):
    setattr(DummyEpmaBackend, _name, _dummy_method(_name))
