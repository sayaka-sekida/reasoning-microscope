"""
Thermo-Calc implementation of the thermodynamic calculation tools, as used in the paper.

It runs the calculations through TC-Python, the Python API of Thermo-Calc, and needs an
installed Thermo-Calc with a license for TC-Python, the databases and, for
precipitation_isothermal, TC-PRISMA. The paper used Thermo-Calc 2026b with TCFE12 and
MOBFE7. Only the 11 tools that the agent called in the paper are included.

To use it, install TC-Python into the environment of the thermodynamic server and set
  THERMO_BACKEND = "reasoning_microscope.instruments.thermo.tcpython:TcPythonBackend"
The tool descriptions are in interface.py. The server resolves the composition before a
method is called (see interface.py), so the methods receive it as composition.

Settings read from the environment: TC_HOME (or TC<version>_HOME, set by the installer),
TC_DEFAULT_DATABASE (TCFE12), TC_MOBILITY_DB (MOBFE7), TC_PRECIP_MAX_ELEMENTS (8),
TC_LOCK_WAIT_S (45), TC_PRECIP_TIMEOUT_MIN (10), TC_PARAEQ_EXCLUDED_ELEMENTS (Al,N,S) and LSHOST.
"""

from __future__ import annotations

import contextlib
import math
import os
import threading

from tc_python import SingleEquilibriumOptions, TCPython
from tc_python.precipitation import (
  CompositionUnit,
  FixedGrainSize,
  GrainGrowthModel,
  GrowthRateModel,
  MatrixPhase,
  ParticleSizeDistribution,
  PrecipitateMorphology,
  PrecipitatePhase,
  VolumeFractionOfPhaseType,
)
from tc_python.quantity_factory import ThermodynamicQuantity as TQ
from tc_python.step_or_map_diagrams import CalculationAxis

from .interface import SCM435_WT, ThermoBackend


def _resolve_composition(composition: dict[str, float] | None, sample_lot_no: int | None) -> dict[str, float]:
  # the server has already resolved sample_lot_no into composition (interface.py)
  return dict(composition) if composition else dict(SCM435_WT)


DEFAULT_DATABASE = os.environ.get("TC_DEFAULT_DATABASE", "TCFE12")


CARBIDE_PHASES = (
  "CEMENTITE",
  "M7C3",
  "M23C6",
  "M6C",
  "M3C2",
  "M5C2",
  "KSI_CARBIDE",
  "MC_SHP",
  "MC_ETA",
  "FCC_A1#2",
  "HCP_A3#2",
)


def _match_carbide_phases(available: list[str]) -> tuple[list[str], list[str]]:
  resolved: list[str] = []
  unmatched: list[str] = []
  for pattern in CARBIDE_PHASES:
    hits = [
      ph for ph in available
      if ph == pattern or ph.startswith(f"{pattern}_")
    ]
    if hits:
      resolved.extend(ph for ph in hits if ph not in resolved)
    else:
      unmatched.append(pattern)
  return resolved, unmatched


def _resolve_interstitials(
  interstitials: list[str] | None,
  comp: dict[str, float],
) -> tuple[list[str], dict | None]:
  if interstitials is None:
    inters = [e for e in ("C", "N") if e in comp]
    if not inters:
      return [], {
        "error": "no fast-diffusion component present; paraequilibrium requires an "
                 "interstitial such as C or N in the composition. Pass "
                 "interstitials=[] explicitly for a partitionless (T0) calculation.",
        "composition_wt": comp,
      }
    return inters, None

  inters = [e for e in interstitials if e in comp]
  if interstitials and not inters:
    return [], {
      "error": "none of the specified interstitials are present in the composition: "
               f"{list(interstitials)} not in {sorted(comp)}",
      "composition_wt": comp,
    }
  return inters, None


def _phase_names_in_label(label: str) -> list[str]:
  return [p.strip() for p in label.upper().split("+") if p.strip()]


def _label_has_phase(label: str, phase: str) -> bool:
  target = phase.upper()
  return any(n == target or n == f"{target}#1" for n in _phase_names_in_label(label))


def _resolve_suspend_names(names: list[str] | None, available: list[str]) -> tuple[list[str], list[str]]:
  if not names:
    return [], []
  pool = {a.upper() for a in available}
  resolved: list[str] = []
  unavailable: list[str] = []
  for ph in names:
    up = ph.upper()
    if up == "*" or up in pool or any(a.split("_")[0] == up or a.startswith(up + "_") for a in pool):
      resolved.append(ph)
    else:
      unavailable.append(ph)
  return resolved, unavailable


def _apply_suspended_phases(
  calc, suspend_phases: list[str] | None, available: list[str] | None = None
) -> tuple[list[str], list[str]]:
  requested = list(suspend_phases or ())
  if available:
    requested, unavailable = _resolve_suspend_names(requested, available)
  else:
    unavailable = []
  applied: list[str] = []
  for ph in requested:
    calc.set_phase_to_suspended(ph)
    applied.append(ph)
  return applied, unavailable


def _phases_in_system(system) -> list[str]:
  try:
    return list(system.get_phases_in_system())
  except Exception:
    return []


_KELVIN = 273.15


_GAS_CONSTANT = 8.31446261815324


def _elements_from_composition(composition: dict[str, float]) -> list[str]:
  return ["Fe"] + [el for el in composition if el != "Fe"]


def _tc_home() -> str | None:
  explicit = os.environ.get("TC_HOME")
  if explicit and os.path.isdir(os.path.join(explicit, "data")):
    return explicit
  candidates = [
    (name, value)
    for name, value in os.environ.items()
    if name.startswith("TC") and name.endswith("_HOME") and value
  ]
  for _name, value in sorted(candidates, reverse=True):
    if os.path.isdir(os.path.join(value, "data")):
      return value
  return None


def _apply_composition(calc, composition: dict[str, float]) -> None:
  for el, wt_pct in composition.items():
    if el == "Fe":
      continue
    calc.set_condition(f"W({el})", wt_pct / 100.0)


DEFAULT_MOBILITY_DB = os.environ.get("TC_MOBILITY_DB", "MOBFE7")


_PRECIP_MAX_ELEMENTS = int(os.environ.get("TC_PRECIP_MAX_ELEMENTS", "8"))


PHASE_ALIASES = {
  "CEMENTITE": "CEMENTITE_D011",
  "M7C3": "M7C3_D101",
  "M23C6": "M23C6_D84",
  "M3C2": "M3C2_D510",
  "KSI_CARBIDE": "KSI_CARBIDE",
}


def _resolve_phase_name(phase: str) -> str:
  return PHASE_ALIASES.get(phase.upper(), phase)


_PHASE_REQUIRED_ELEMENTS: dict[str, tuple[str, ...]] = {
  "CEMENTITE": ("C",), "M7C3": ("C",), "M23C6": ("C",), "M6C": ("C",),
  "M3C2": ("C",), "M5C2": ("C",), "MC": ("C",), "MC_SHP": ("C",), "MC_ETA": ("C",),
  "KSI_CARBIDE": ("C",), "GRAPHITE": ("C",), "FCC_A1": ("C",), "HCP_A3": ("C",),
  "VC": ("V", "C"), "NBC": ("Nb", "C"), "TIC": ("Ti", "C"),
  "CRN": ("Cr", "N"), "ALN": ("Al", "N"), "MON": ("Mo", "N"), "VN": ("V", "N"),
  "TIN": ("Ti", "N"), "NBN": ("Nb", "N"), "SI3N4": ("Si", "N"),
  "MN6N5": ("Mn", "N"), "MN3N2": ("Mn", "N"),
  "GAMMA_PRIME": ("N",),
  "MNS": ("Mn", "S"),
}


def _precipitate_phase_elements(phase: str) -> tuple[str, ...] | None:
  s = phase.upper().split("#")[0]
  if s in _PHASE_REQUIRED_ELEMENTS:
    return _PHASE_REQUIRED_ELEMENTS[s]
  base = s.split("_")[0]
  return _PHASE_REQUIRED_ELEMENTS.get(base)


def _protected_elements(
  precipitate_phase: str, keep_elements: list[str] | None
) -> tuple[tuple[str, ...], str | None]:
  protect: list[str] = ["C"]
  for el in keep_elements or ():
    if el not in protect:
      protect.append(el)
  required = _precipitate_phase_elements(precipitate_phase)
  note = None
  if required is None:
    note = (
      f"unknown precipitate phase {precipitate_phase!r}: its constituent elements could not "
      "be resolved, so only C (plus keep_elements) is protected from composition reduction. "
      "Pass keep_elements explicitly (e.g. ['V'] for VC) to avoid computing the precipitation "
      "of a phase whose forming element was dropped."
    )
  else:
    for el in required:
      if el not in protect:
        protect.append(el)
  return tuple(protect), note


def _limit_composition(
  composition: dict[str, float],
  max_elements: int = _PRECIP_MAX_ELEMENTS,
  keep_elements: tuple[str, ...] = ("C",),
) -> tuple[dict[str, float], list[str]]:
  limited: dict[str, float] = {}
  if "Fe" in composition:
    limited["Fe"] = composition["Fe"]

  protected = sorted(
    ((el, composition[el]) for el in keep_elements if el in composition and el != "Fe"),
    key=lambda kv: kv[1],
    reverse=True,
  )
  for el, wt in protected:
    if len(limited) >= max_elements:
      break
    limited[el] = wt

  rest = sorted(
    (
      (el, wt)
      for el, wt in composition.items()
      if el != "Fe" and el not in limited
    ),
    key=lambda kv: kv[1],
    reverse=True,
  )
  for el, wt in rest:
    if len(limited) >= max_elements:
      break
    limited[el] = wt

  dropped = [el for el in composition if el not in limited]
  return limited, dropped


def _error(exc: Exception) -> dict:
  msg = str(exc).encode("ascii", "replace").decode("ascii")
  out = {"error": msg, "error_type": type(exc).__name__}
  if "PRISMA_FULL" in msg or "No valid licenses" in msg:
    out["hint"] = (
      "A Thermo-Calc license feature could not be checked out. Check that the license "
      f"covers it, that the license server LSHOST={os.environ.get('LSHOST')!r} is "
      "reachable and that seats are free."
    )
  elif "No phase named" in msg:
    out["hint"] = (
      "The phase name was not found in the loaded databases. Commercial databases use "
      "suffixed names (CEMENTITE -> CEMENTITE_D011, M23C6 -> M23C6_D84, M7C3 -> M7C3_D101); "
      "the tools resolve these aliases automatically, so pass one of the known aliases or "
      "the exact database phase name."
    )
  elif "TC26B_HOME" in msg or "not found" in msg and "Environment variable" in msg:
    out["hint"] = (
      "TC-Python needs the environment variable of the matching Thermo-Calc release "
      "(TC-Python 2026.x requires TC26B_HOME). Restart the server from a shell that has it."
    )
  return out


_TC_LOCK = threading.Lock()


_session = None


_tc_python = None


_systems: dict[tuple[str, tuple[str, ...]], object] = {}


_TC_LOCK_WAIT_S = float(os.environ.get("TC_LOCK_WAIT_S", "45"))


_PRECIP_TIMEOUT_MIN = float(os.environ.get("TC_PRECIP_TIMEOUT_MIN", "10"))


@contextlib.contextmanager
def _tc_locked(timeout: float = _TC_LOCK_WAIT_S):
  if not _TC_LOCK.acquire(timeout=timeout):
    raise RuntimeError(
      "TC engine is busy with a long-running calculation (likely a submitted "
      "diffusion/precipitation job). Poll it with wait_calculation, then retry."
    )
  try:
    yield
  finally:
    _TC_LOCK.release()


def _get_session():
  global _session, _tc_python
  if _session is None:
    _tc_python = TCPython()
    _session = _tc_python.__enter__()
  return _session


def _get_system(db: str, composition: dict[str, float]):
  key = (db, tuple(sorted(el for el in composition if el != "Fe")))
  system = _systems.get(key)
  if system is None:
    session = _get_session()
    system = session.select_database_and_elements(
      db, _elements_from_composition(composition)
    ).get_system()
    _systems[key] = system
  return system


def _reset_session() -> None:
  global _session, _tc_python
  _systems.clear()
  if _tc_python is not None:
    try:
      _tc_python.__exit__(None, None, None)
    except Exception as exc:
      print(
        f"WARNING: failed to shut down the TC java gateway "
        f"({type(exc).__name__}: {exc}); it may keep occupying memory and a license seat",
        flush=True,
      )
  _tc_python = None
  _session = None


def list_databases() -> dict:
  try:
    tc_home = _tc_home()
    if not tc_home:
      return {"databases": [], "note": "no TC<version>_HOME environment variable is set"}
    data_dir = os.path.join(tc_home, "data")
    if not os.path.isdir(data_dir):
      return {"databases": [], "note": f"data dir not found: {data_dir}"}
    names = sorted(d for d in os.listdir(data_dir) if os.path.isdir(os.path.join(data_dir, d)))
    return {"databases": names, "default": DEFAULT_DATABASE}
  except Exception as exc:
    return _error(exc)


def equilibrium_phases(
  temperature_c: float,
  composition: dict[str, float] | None = None,
  sample_lot_no: int | None = None,
  database: str | None = None,
  suspend_phases: list[str] | None = None,
  gibbs_energy_additions: dict[str, float] | None = None,
) -> dict:
  try:
    comp = _resolve_composition(composition, sample_lot_no)
    db = database or DEFAULT_DATABASE
    with _tc_locked():
      try:
        system = _get_system(db, comp)
        calc = system.with_single_equilibrium_calculation()
        suspended, unavailable_suspend = _apply_suspended_phases(
          calc, suspend_phases, _phases_in_system(system)
        )
        gibbs = _apply_gibbs_energy_additions(calc, gibbs_energy_additions, system)
        calc.set_condition("T", temperature_c + _KELVIN)
        calc.set_condition("P", 101325)
        calc.set_condition("N", 1)
        _apply_composition(calc, comp)
        result = calc.calculate()
        stable = list(result.get_stable_phases())
      except Exception:
        _reset_session()
        raise
      fractions = {}
      for ph in stable:
        try:
          fractions[ph] = result.get_value_of(TQ.mole_fraction_of_a_phase(ph))
        except Exception:
          fractions[ph] = None
      out = {
        "temperature_c": temperature_c,
        "database": db,
        "composition_wt": comp,
        "suspended_phases": suspended,
        "stable_phases": stable,
        "phase_fractions": fractions,
      }
      if gibbs:
        out["gibbs_energy_additions"] = _gibbs_addition_report(
          gibbs, stable, _phase_main_elements(result, stable, comp)
        )
      if unavailable_suspend:
        out["unavailable_suspend_phases"] = unavailable_suspend
        out["note"] = (
          f"suspend_phases {unavailable_suspend} do not exist in {db} and were ignored "
          "(calculation continued); check the phase name for this database generation"
        )
      return out
  except Exception as exc:
    return _error(exc)


def tempering_phase_scan(
  temperatures_c: list[float],
  composition: dict[str, float] | None = None,
  sample_lot_no: int | None = None,
  database: str | None = None,
  suspend_phases: list[str] | None = None,
  gibbs_energy_additions: dict[str, float] | None = None,
) -> dict:
  try:
    comp = _resolve_composition(composition, sample_lot_no)
    db = database or DEFAULT_DATABASE
    with _tc_locked():
      try:
        system = _get_system(db, comp)
        rows = []
        suspended: list[str] = []
        unavailable_suspend: list[str] = []
        phase_pool = _phases_in_system(system)
        gibbs: dict[str, float] = {}
        scan_main: dict[str, dict] = {}
        for t_c in temperatures_c:
          calc = system.with_single_equilibrium_calculation()
          suspended, unavailable_suspend = _apply_suspended_phases(
            calc, suspend_phases, phase_pool
          )
          gibbs = _apply_gibbs_energy_additions(calc, gibbs_energy_additions, system)
          calc.set_condition("T", t_c + _KELVIN)
          calc.set_condition("P", 101325)
          calc.set_condition("N", 1)
          _apply_composition(calc, comp)
          result = calc.calculate()
          stable = list(result.get_stable_phases())
          fractions = {}
          for ph in stable:
            try:
              fractions[ph] = result.get_value_of(TQ.mole_fraction_of_a_phase(ph))
            except Exception:
              fractions[ph] = None
          rows.append(
            {"temperature_c": t_c, "stable_phases": stable, "phase_fractions": fractions}
          )
          if gibbs:
            for ph, info in _phase_main_elements(result, stable, comp).items():
              if ph not in scan_main or info["main_element"] == "Fe":
                scan_main[ph] = info
      except Exception:
        _reset_session()
        raise
      out = {
        "database": db,
        "composition_wt": comp,
        "suspended_phases": suspended,
        "scan": rows,
      }
      if gibbs:
        out["gibbs_energy_additions"] = _gibbs_addition_report(
          gibbs, [ph for row in rows for ph in row["stable_phases"]], scan_main
        )
      if unavailable_suspend:
        out["unavailable_suspend_phases"] = unavailable_suspend
        out["note"] = (
          f"suspend_phases {unavailable_suspend} do not exist in {db} and were ignored"
        )
      return out
  except Exception as exc:
    return _error(exc)


def transformation_temperatures(
  composition: dict[str, float] | None = None,
  sample_lot_no: int | None = None,
  database: str | None = None,
  temperature_min_c: float = 400.0,
  temperature_max_c: float = 1000.0,
  suspend_phases: list[str] | None = None,
  gibbs_energy_additions: dict[str, float] | None = None,
) -> dict:
  try:
    comp = _resolve_composition(composition, sample_lot_no)
    db = database or DEFAULT_DATABASE
    with _tc_locked():
      try:
        system = _get_system(db, comp)
        calc = system.with_property_diagram_calculation()
        suspended, unavailable_suspend = _apply_suspended_phases(
          calc, suspend_phases, _phases_in_system(system)
        )
        gibbs = _apply_gibbs_energy_additions(calc, gibbs_energy_additions, system)
        calc.set_condition("P", 101325)
        calc.set_condition("N", 1)
        _apply_composition(calc, comp)
        axis = (
          CalculationAxis(TQ.temperature())
          .set_min(temperature_min_c + _KELVIN)
          .set_max(temperature_max_c + _KELVIN)
        )
        calc.with_axis(axis)
        result = calc.calculate()
        grouped = result.get_values_grouped_by_stable_phases_of(
          TQ.temperature(), TQ.mole_fraction_of_a_phase("*")
        )
      except Exception:
        _reset_session()
        raise
      a1_c = _first_appearance_c(grouped, "FCC_A1")
      a3_c = _last_appearance_c(grouped, "BCC_A2")
      out_of_range: list[str] = []
      if a1_c is not None and a1_c - temperature_min_c <= _RANGE_EDGE_TOL_C:
        a1_c = None
        out_of_range.append("A1_austenite_start_c")
      if a3_c is not None and temperature_max_c - a3_c <= _RANGE_EDGE_TOL_C:
        a3_c = None
        out_of_range.append("A3_ferrite_end_c")
      out = {
        "database": db,
        "composition_wt": comp,
        "suspended_phases": suspended,
        "A1_austenite_start_c": a1_c,
        "A3_ferrite_end_c": a3_c,
        "scan_range_c": [temperature_min_c, temperature_max_c],
        "available_phase_curves": sorted(grouped.keys()),
      }
      if gibbs:
        out["gibbs_energy_additions"] = _gibbs_addition_report(
          gibbs, [ph for label in grouped for ph in _phase_names_in_label(label)]
        )
      if out_of_range:
        out["out_of_range"] = out_of_range
        out["note"] = (
          f"{out_of_range} could not be determined inside the scan range "
          f"[{temperature_min_c}, {temperature_max_c}] degC: the phase is already stable at "
          "the range edge. Widen the range and call again (null is returned instead of the "
          "edge temperature so it cannot be mistaken for a transformation temperature)."
        )
      if unavailable_suspend:
        out["unavailable_suspend_phases"] = unavailable_suspend
      return out
  except Exception as exc:
    return _error(exc)


_RANGE_EDGE_TOL_C = 0.5


def _first_appearance_c(grouped: dict, phase_key_part: str) -> float | None:
  best = None
  for label, group in grouped.items():
    if not _label_has_phase(label, phase_key_part):
      continue
    xs = getattr(group, "x", None) or []
    xs = [x for x in xs if x == x]
    if not xs:
      continue
    t_min = min(xs) - _KELVIN
    best = t_min if best is None else min(best, t_min)
  return best


def _last_appearance_c(grouped: dict, phase_key_part: str) -> float | None:
  best = None
  for label, group in grouped.items():
    if not _label_has_phase(label, phase_key_part):
      continue
    xs = getattr(group, "x", None) or []
    xs = [x for x in xs if x == x]
    if not xs:
      continue
    t_max = max(xs) - _KELVIN
    best = t_max if best is None else max(best, t_max)
  return best


def carbide_driving_force(
  temperature_c: float,
  composition: dict[str, float] | None = None,
  sample_lot_no: int | None = None,
  database: str | None = None,
  suspend_phases: list[str] | None = None,
) -> dict:
  try:
    comp = _resolve_composition(composition, sample_lot_no)
    db = database or DEFAULT_DATABASE
    with _tc_locked():
      try:
        system = _get_system(db, comp)
        available = _phases_in_system(system)
        targets, unmatched = (
          _match_carbide_phases(available) if available
          else (list(CARBIDE_PHASES), [])
        )
        calc = system.with_single_equilibrium_calculation()
        suspended, unavailable_suspend = _apply_suspended_phases(
          calc, suspend_phases, available
        )
        calc.set_condition("T", temperature_c + _KELVIN)
        calc.set_condition("P", 101325)
        calc.set_condition("N", 1)
        _apply_composition(calc, comp)
        result = calc.calculate()
      except Exception:
        _reset_session()
        raise
      driving: dict[str, float | None] = {}
      failed: dict[str, str] = {}
      for ph in targets:
        try:
          driving[ph] = result.get_value_of(TQ.normalized_driving_force_of_a_phase(ph))
        except Exception as exc:
          driving[ph] = None
          failed[ph] = str(exc)[:200]
      out = {
        "temperature_c": temperature_c,
        "database": db,
        "composition_wt": comp,
        "suspended_phases": suspended,
        "normalized_driving_force": driving,
        "unavailable_phases": unmatched,
        "failed_phases": failed,
      }
      if unavailable_suspend:
        out["unavailable_suspend_phases"] = unavailable_suspend
      return out
  except Exception as exc:
    return _error(exc)


def _paraequilibrium_solve(
  system,
  parent_phase: str,
  product_phase: str,
  comp: dict[str, float],
  inters: list[str],
  t_k: float,
) -> dict:
  subs = ["Fe"] + [e for e in comp if e not in inters]
  all_elems = ["Fe"] + list(comp)
  mf = TQ.mass_fraction_of_a_component
  mu = TQ.chemical_potential_of_component
  xf = TQ.mole_fraction_of_a_component
  calc = system.with_single_equilibrium_calculation().with_options(
    SingleEquilibriumOptions().set_max_no_of_iterations(15000)
  )

  calc.remove_all_conditions()
  calc.set_phase_to_suspended("*")
  calc.set_phase_to_entered(parent_phase)
  calc.set_condition(TQ.temperature(), t_k)
  calc.set_condition(TQ.pressure(), 101325)
  for el, wt in comp.items():
    calc.set_condition(mf(el), wt / 100.0)
  calc.set_condition(TQ.system_size(), 1)
  calc.disable_global_minimization()
  rp = calc.calculate()
  x_sub = {e: rp.get_value_of(xf(e)) for e in subs}
  mu_parent = {e: rp.get_value_of(mu(e)) for e in subs}
  mu_int = {e: rp.get_value_of(mu(e)) for e in inters}
  x_parent = {e: rp.get_value_of(xf(e)) for e in all_elems}
  w_parent = {e: rp.get_value_of(mf(e)) for e in all_elems}

  calc.remove_all_conditions()
  calc.set_phase_to_suspended("*")
  calc.set_phase_to_entered(product_phase)
  calc.set_condition(TQ.temperature(), t_k)
  calc.set_condition(TQ.pressure(), 101325)
  calc.set_condition(TQ.system_size(), 1)
  for e in subs:
    if e != "Fe":
      calc.set_condition(xf(e), x_sub[e])
  for e in inters:
    calc.set_condition(mu(e), mu_int[e])
  calc.disable_global_minimization()
  rq = calc.calculate()
  mu_product = {e: rq.get_value_of(mu(e)) for e in subs}
  x_product = {e: rq.get_value_of(xf(e)) for e in all_elems}
  w_product = {e: rq.get_value_of(mf(e)) for e in all_elems}

  return {
    "subs": subs,
    "x_sub": x_sub,
    "mu_parent": mu_parent,
    "mu_int": mu_int,
    "mu_product": mu_product,
    "x_parent": x_parent,
    "w_parent": w_parent,
    "x_product": x_product,
    "w_product": w_product,
  }


def paraequilibrium_phase_composition(
  temperature_c: float,
  phase: str = "BCC_A2",
  reference_phase: str = "FCC_A1",
  elements: list[str] | None = None,
  unit: str = "mole_fraction",
  interstitials: list[str] | None = None,
  composition: dict[str, float] | None = None,
  sample_lot_no: int | None = None,
  database: str | None = None,
) -> dict:
  try:
    if unit not in ("mole_fraction", "mass_fraction"):
      return {"error": f"unit must be 'mole_fraction' or 'mass_fraction', got {unit!r}"}
    comp = _resolve_composition(composition, sample_lot_no)
    db = database or DEFAULT_DATABASE
    inters, inters_error = _resolve_interstitials(interstitials, comp)
    if inters_error is not None:
      return inters_error
    t_k = temperature_c + _KELVIN
    with _tc_locked():
      try:
        system = _get_system(db, comp)
        sol = _paraequilibrium_solve(system, reference_phase, phase, comp, inters, t_k)
      except Exception:
        _reset_session()
        raise

    key = "x_product" if unit == "mole_fraction" else "w_product"
    targets = elements or (["Fe"] + list(comp))
    comp_in_phase = {e: sol[key].get(e) for e in targets}
    return {
      "temperature_c": temperature_c,
      "database": db,
      "composition_wt": comp,
      "phase": phase,
      "reference_phase": reference_phase,
      "interstitials": inters,
      "unit": unit,
      "composition_in_phase": comp_in_phase,
    }
  except Exception as exc:
    return _error(exc)


def equilibrium_phase_composition(
  temperature_c: float,
  phase: str = "CEMENTITE",
  elements: list[str] | None = None,
  composition: dict[str, float] | None = None,
  sample_lot_no: int | None = None,
  database: str | None = None,
  suspend_phases: list[str] | None = None,
  gibbs_energy_additions: dict[str, float] | None = None,
) -> dict:
  try:
    comp = _resolve_composition(composition, sample_lot_no)
    target_elems = elements or [e for e in ("C", "Cr", "Mo") if e in comp]
    db = database or DEFAULT_DATABASE
    with _tc_locked():
      try:
        system = _get_system(db, comp)
        calc = system.with_single_equilibrium_calculation()
        suspended, unavailable_suspend = _apply_suspended_phases(
          calc, suspend_phases, _phases_in_system(system)
        )
        gibbs = _apply_gibbs_energy_additions(calc, gibbs_energy_additions, system)
        calc.set_condition("T", temperature_c + _KELVIN)
        calc.set_condition("P", 101325)
        calc.set_condition("N", 1)
        _apply_composition(calc, comp)
        result = calc.calculate()
        stable = list(result.get_stable_phases())
      except Exception:
        _reset_session()
        raise
      if not any(phase in s for s in stable):
        out = {
          "temperature_c": temperature_c,
          "phase": phase,
          "composition_wt": comp,
          "suspended_phases": suspended,
          "stable": False,
          "note": "requested phase is not stable at this temperature",
          "stable_phases": stable,
        }
        if gibbs:
          out["gibbs_energy_additions"] = _gibbs_addition_report(gibbs, stable, _phase_main_elements(result, stable, comp))
        if unavailable_suspend:
          out["unavailable_suspend_phases"] = unavailable_suspend
        return out
      comp_in_phase = {}
      for el in target_elems:
        try:
          comp_in_phase[el] = result.get_value_of(
            TQ.composition_of_phase_as_weight_fraction(phase, el)
          )
        except Exception:
          comp_in_phase[el] = None
      out = {
        "temperature_c": temperature_c,
        "phase": phase,
        "composition_wt": comp,
        "suspended_phases": suspended,
        "stable": True,
        "stable_phases": stable,
        "weight_fraction_in_phase": comp_in_phase,
      }
      if gibbs:
        out["gibbs_energy_additions"] = _gibbs_addition_report(gibbs, stable, _phase_main_elements(result, stable, comp))
      if unavailable_suspend:
        out["unavailable_suspend_phases"] = unavailable_suspend
      return out
  except Exception as exc:
    return _error(exc)


_LATTICE_FAMILY_PREFIXES = ("FCC_", "BCC_", "HCP_")


def _composition_set_key(name: str) -> tuple[str, int]:
  base, _, ordinal = name.upper().partition("#")
  return base, int(ordinal) if ordinal.isdigit() else 1


def _lattice_family(base: str) -> str:
  for prefix in _LATTICE_FAMILY_PREFIXES:
    if base.startswith(prefix):
      return prefix
  return base


def _apply_gibbs_energy_additions(
  calc, additions: dict[str, float] | None, system
) -> dict[str, float]:
  if not additions:
    return {}
  available = _phases_in_system(system)
  applied: dict[str, float] = {}
  for name, value in additions.items():
    try:
      val = float(value)
    except (TypeError, ValueError):
      raise ValueError(f"gibbs_energy_additions[{name!r}] is not a number: {value!r}") from None
    if not math.isfinite(val):
      raise ValueError(f"gibbs_energy_additions[{name!r}] must be finite, got {value!r}")
    resolved, unmatched = _resolve_phase_names([name], available)
    if unmatched:
      raise ValueError(
        f"gibbs_energy_additions phase {name!r} does not exist in this system; "
        f"{_phase_hint(available)}"
      )
    phase = resolved[0]
    if phase in applied:
      raise ValueError(
        f"gibbs_energy_additions gives two values for the same phase {phase!r}"
      )
    calc.set_gibbs_energy_addition_for(phase, val)
    applied[phase] = val
  return applied


def _phase_main_elements(result, phases, composition: dict[str, float]) -> dict[str, dict]:
  elements = list(dict.fromkeys(["Fe", *composition]))
  out: dict[str, dict] = {}
  for ph in dict.fromkeys(phases):
    x = {el: _try_value(result, TQ.composition_of_phase_as_mole_fraction(ph, el)) for el in elements}
    x = {el: v for el, v in x.items() if v is not None and math.isfinite(v)}
    if x:
      el = max(x, key=x.get)
      out[ph] = {"main_element": el, "mole_fraction": round(float(x[el]), 4)}
  return out


def _gibbs_addition_report(applied: dict[str, float], stable_phases,
                           main_elements: dict[str, dict] | None = None) -> dict:
  targets = {_composition_set_key(p) for p in applied}
  families = {_lattice_family(base) for base, _ in targets}
  others: list[str] = []
  for ph in dict.fromkeys(stable_phases):
    key = _composition_set_key(ph)
    if key in targets:
      continue
    if _lattice_family(key[0]) in families:
      others.append(ph)
  report: dict = {
    "applied_j_per_mol_formula_unit": dict(applied),
    "stable_phases_of_same_lattice_without_addition": others,
  }
  positive = any(v > 0 for v in applied.values())
  if others and main_elements is not None:
    matrix_family = {_lattice_family(b) for b, n in targets if n == 1}
    checks = []
    for ph in others:
      info = main_elements.get(ph)
      fam = _lattice_family(_composition_set_key(ph)[0])
      if info is None or fam not in matrix_family:
        verdict = "undetermined"
      elif info["main_element"] == "Fe":
        verdict = "likely_escape"
      else:
        verdict = "likely_distinct_phase"
      checks.append({"phase": ph, **(info or {}), "verdict": verdict})
    report["same_lattice_phase_checks"] = checks
    escaped = [c["phase"] for c in checks if c["verdict"] == "likely_escape"]
    if escaped and positive:
      report["warning"] = (
        f"The positive Gibbs energy addition was probably escaped: {escaped} is stable, has no "
        "addition and is Fe-rich like the matrix phase you corrected, so the minimizer most "
        "likely moved the matrix there. The result then equals the calculation without the "
        "addition. Give the same addition to these phases too, or exclude them with "
        "suspend_phases, and calculate again."
      )
      return report
  if others and positive:
    report["note"] = (
      "A positive Gibbs energy addition was given and the result contains stable phases of the "
      f"same lattice model without the addition ({others}). The minimizer can move a phase to "
      "another composition set or to the ordered variant to avoid a positive addition; check "
      "their compositions, or give the same addition to those phases explicitly."
    )
  return report


_GENERIC_PHASE_ALIASES: dict[str, tuple[str, ...]] = {
  "MC": ("MC_SHP", "MC_ETA", "FCC_A1#2"),
  "M2C": ("HCP_A3#2", "MC_SHP"),
  "VC": ("FCC_A1#2", "MC_SHP"),
  "NBC": ("FCC_A1#2", "MC_SHP"),
  "TIC": ("FCC_A1#2", "MC_SHP"),
  "CRN": ("FCC_A1#2",),
  "VN": ("FCC_A1#2",),
  "TIN": ("FCC_A1#2",),
  "NBN": ("FCC_A1#2",),
  "MON": ("FCC_A1#2",),
  "ALN": ("ALN", "FCC_A1#2"),
  "GAMMA_PRIME": ("FE4N_LP1", "GAMMA_PRIME"),
  "FE4N": ("FE4N_LP1", "GAMMA_PRIME"),
}


def _resolve_phase_names(names: list[str], available: list[str]) -> tuple[list[str], list[str]]:
  if not available:
    return list(names), []
  pool = list(available)
  upper = {a.upper(): a for a in pool}
  resolved: list[str] = []
  unmatched: list[str] = []
  for want in names:
    w = want.upper()
    if w in upper:
      resolved.append(upper[w])
      continue
    if "#" in w:
      base = w.split("#")[0]
      if base in upper:
        resolved.append(want)
        continue
    base = w.split("#")[0]
    hit = [a for a in pool if a.upper() == base or a.upper().startswith(base + "_")]
    if hit:
      resolved.append(sorted(hit, key=len)[0])
      continue
    alias_hit = None
    for cand in _GENERIC_PHASE_ALIASES.get(base, ()):
      c = cand.upper()
      if c in upper:
        alias_hit = upper[c]
        break
      if "#" in c and c.split("#")[0] in upper:
        alias_hit = cand
        break
    if alias_hit:
      resolved.append(alias_hit)
    else:
      unmatched.append(want)
  return resolved, unmatched


def _phase_hint(available: list[str], limit: int = 40) -> str:
  names = sorted(available)[:limit]
  more = "" if len(available) <= limit else f" (+{len(available) - limit} more)"
  return f"phases in this system: {names}{more}"


def _prepare_equilibrium(
  system, comp: dict[str, float], temperature_c: float,
  suspend_phases: list[str] | None = None,
  only_phase: str | None = None,
  available: list[str] | None = None,
):
  calc = system.with_single_equilibrium_calculation().with_options(
    SingleEquilibriumOptions().set_max_no_of_iterations(15000)
  )
  if only_phase:
    calc.set_phase_to_suspended("*")
    calc.set_phase_to_entered(only_phase)
    suspended, unavailable = [], []
  else:
    suspended, unavailable = _apply_suspended_phases(calc, suspend_phases, available)
  calc.set_condition("T", temperature_c + _KELVIN)
  calc.set_condition("P", 101325)
  calc.set_condition("N", 1)
  _apply_composition(calc, comp)
  return calc, suspended, unavailable


def _try_value(result, quantity) -> float | None:
  try:
    return result.get_value_of(quantity)
  except Exception:
    return None


def molar_volume(
  temperature_c: float,
  phases: list[str] | None = None,
  composition: dict[str, float] | None = None,
  sample_lot_no: int | None = None,
  database: str | None = None,
  suspend_phases: list[str] | None = None,
) -> dict:
  try:
    comp = _resolve_composition(composition, sample_lot_no)
    db = database or DEFAULT_DATABASE
    with _tc_locked():
      try:
        system = _get_system(db, comp)
        available = _phases_in_system(system)
        calc, suspended, unavailable = _prepare_equilibrium(
          system, comp, temperature_c, suspend_phases, None, available
        )
        result = calc.calculate()
        stable = list(result.get_stable_phases())
        want = phases or stable
        resolved, unmatched = _resolve_phase_names(want, available)
        vm_phase = {ph: _try_value(result, TQ.molar_volume_of_phase(ph)) for ph in resolved}
        vf = {ph: _try_value(result, TQ.volume_fraction_of_a_phase(ph)) for ph in resolved}
        mf = {ph: _try_value(result, TQ.mole_fraction_of_a_phase(ph)) for ph in resolved}
        vm_system = _try_value(result, TQ.molar_volume_of_system())
      except Exception:
        _reset_session()
        raise
      out = {
        "temperature_c": temperature_c,
        "database": db,
        "composition_wt": comp,
        "suspended_phases": suspended,
        "stable_phases": stable,
        "molar_volume_of_system_m3_per_mol": vm_system,
        "molar_volume_of_phase_m3_per_mol": vm_phase,
        "volume_fraction": vf,
        "mole_fraction_of_phase": mf,
      }
      if unmatched:
        out["unavailable_phases"] = unmatched
      if unavailable:
        out["unavailable_suspend_phases"] = unavailable
      return out
  except Exception as exc:
    return _error(exc)


_PARAEQ_GROWTH_MODES = frozenset({"para_eq", "pe_automatic"})


_PARAEQ_EXCLUDED_ELEMENTS = tuple(
  el for el in os.environ.get("TC_PARAEQ_EXCLUDED_ELEMENTS", "Al,N,S").split(",") if el
)


def _paraequilibrium_mode(growth_mode: str | None) -> bool:
  return bool(growth_mode) and growth_mode.lower() in _PARAEQ_GROWTH_MODES


def _precip_setup(
  precipitate_phases: list[str],
  keep_elements: list[str] | None,
  composition: dict[str, float] | None,
  sample_lot_no: int | None,
  database: str | None,
  mobility_database: str | None,
  growth_mode: str | None = None,
) -> dict:
  comp_full = _resolve_composition(composition, sample_lot_no)
  protect: list[str] = []
  notes: list[str] = []
  for phase in precipitate_phases:
    phase_protect, phase_note = _protected_elements(phase, keep_elements)
    for el in phase_protect:
      if el not in protect:
        protect.append(el)
    if phase_note:
      notes.append(phase_note)
  excluded: list[str] = []
  if _paraequilibrium_mode(growth_mode):
    excluded = [el for el in _PARAEQ_EXCLUDED_ELEMENTS if el in comp_full]
    if excluded:
      comp_full = {el: wt for el, wt in comp_full.items() if el not in excluded}
      notes.append(
        f"dropped {excluded} because paraequilibrium growth (growth_mode={growth_mode!r}) "
        "was observed not to complete with them. This exclusion is empirical, not a physical "
        "requirement; set TC_PARAEQ_EXCLUDED_ELEMENTS to override it. Note that "
        "paraequilibrium growth is also far slower than the equilibrium modes, so keep the "
        "element set small and simulation_time_s short."
      )
  comp, dropped = _limit_composition(
    comp_full, max_elements=_PRECIP_MAX_ELEMENTS, keep_elements=tuple(protect)
  )
  if dropped:
    notes.append(
      f"composition reduced to {_PRECIP_MAX_ELEMENTS} elements for tractable runtime; "
      f"dropped {dropped} (lowest wt%, after protecting {protect})"
    )
  return {
    "composition": comp,
    "dropped": dropped + excluded,
    "protected": protect,
    "database": database or DEFAULT_DATABASE,
    "mobility_database": mobility_database or DEFAULT_MOBILITY_DB,
    "phase_names": [_resolve_phase_name(p) for p in precipitate_phases],
    "notes": notes,
  }


def _precip_system(setup: dict):
  session = _get_session()
  return session.select_thermodynamic_and_kinetic_databases_with_elements(
    setup["database"], setup["mobility_database"], _elements_from_composition(setup["composition"])
  ).get_system()


def _apply_precip_composition(calc, setup: dict):
  calc.set_composition_unit(CompositionUnit.MASS_PERCENT)
  for el, wt in setup["composition"].items():
    if el != "Fe":
      calc.set_composition(el, wt)
  return calc


_MORPHOLOGIES = {
  "sphere": PrecipitateMorphology.SPHERE,
  "plate": PrecipitateMorphology.PLATE,
  "needle": PrecipitateMorphology.NEEDLE,
  "cuboid": PrecipitateMorphology.CUBOID,
}


_GROWTH_MODES = {
  "simplified": GrowthRateModel.SIMPLIFIED,
  "general": GrowthRateModel.GENERAL,
  "advanced": GrowthRateModel.ADVANCED,
  "para_eq": GrowthRateModel.PARA_EQ,
  "nple": GrowthRateModel.NPLE,
  "pe_automatic": GrowthRateModel.PE_AUTOMATIC,
}


def _build_precipitate(
  phase_name: str,
  interfacial_energy: float | None = None,
  nucleation_sites: str = "bulk",
  morphology: str | None = None,
  aspect_ratio: float | None = None,
  growth_mode: str | None = None,
  initial_psd: dict | None = None,
):
  precip = PrecipitatePhase(phase_name)
  if interfacial_energy is not None:
    precip.set_interfacial_energy(interfacial_energy)
  _apply_nucleation_sites(precip, nucleation_sites)
  if morphology is not None:
    key = morphology.lower()
    if key not in _MORPHOLOGIES:
      raise ValueError(f"unknown morphology {morphology!r}; use one of {sorted(_MORPHOLOGIES)}")
    precip.set_precipitate_morphology(_MORPHOLOGIES[key])
  if aspect_ratio is not None:
    precip.set_aspect_ratio_value(aspect_ratio)
  if growth_mode is not None:
    key = growth_mode.lower()
    if key not in _GROWTH_MODES:
      raise ValueError(f"unknown growth_mode {growth_mode!r}; use one of {sorted(_GROWTH_MODES)}")
    precip.with_growth_rate_model(_GROWTH_MODES[key])
  if initial_psd is not None:
    bins = initial_psd.get("bins") or []
    volume_fraction = initial_psd.get("volume_fraction")
    comp_wt = initial_psd.get("composition_wt") or {}
    missing = [
      key for key, value in
      (("bins", bins), ("volume_fraction", volume_fraction), ("composition_wt", comp_wt))
      if not value
    ]
    if missing:
      raise ValueError(
        f"initial_psd is missing {missing}; it needs all of bins / volume_fraction / "
        "composition_wt. Copy the previous step's size_distributions[].precipitate_state "
        "verbatim, or omit initial_psd entirely to start from fresh nucleation"
      )
    psd = ParticleSizeDistribution()
    for entry in bins:
      psd.add_radius_and_number_density(
        float(entry["radius_m"]), float(entry["number_density_per_m4"])
      )
    psd.set_volume_fraction_of_phase_type(VolumeFractionOfPhaseType.VOLUME_FRACTION)
    psd.set_volume_fraction_of_phase_value(float(volume_fraction))
    for element, wt_pct in comp_wt.items():
      if element != "Fe":
        psd.set_initial_composition(element, float(wt_pct))
    precip.with_particle_size_distribution(psd)
  return precip


def _build_matrix(
  matrix_phase: str,
  precipitates: list,
  grain_radius_m: float | None = None,
  dislocation_density_m2: float | None = None,
):
  matrix = MatrixPhase(matrix_phase)
  if grain_radius_m is not None:
    matrix.with_grain_growth_model(GrainGrowthModel.fixed_grain_size(FixedGrainSize(grain_radius_m)))
  if dislocation_density_m2 is not None:
    matrix.set_dislocation_density(dislocation_density_m2)
  for precip in precipitates:
    matrix.add_precipitate_phase(precip)
  return matrix


def precipitation_isothermal(
  temperature_c: float,
  simulation_time_s: float,
  precipitate_phase: str,
  matrix_phase: str = "BCC_A2",
  interfacial_energy: float | None = None,
  nucleation_sites: str = "bulk",
  composition: dict[str, float] | None = None,
  sample_lot_no: int | None = None,
  database: str | None = None,
  mobility_database: str | None = None,
  n_time_points: int = 20,
  keep_elements: list[str] | None = None,
  morphology: str | None = None,
  aspect_ratio: float | None = None,
  growth_mode: str | None = None,
  initial_psd: dict | None = None,
  grain_radius_m: float | None = None,
  dislocation_density_m2: float | None = None,
  size_distribution_at_s: list[float] | None = None,
) -> dict:
  try:
    setup = _precip_setup(
      [precipitate_phase], keep_elements, composition, sample_lot_no, database, mobility_database,
      growth_mode=growth_mode,
    )
    phase_name = setup["phase_names"][0]
    with _tc_locked():
      try:
        system = _precip_system(setup)
        calc = system.with_isothermal_precipitation_calculation()
        _apply_precip_composition(calc, setup)
        calc.set_temperature(temperature_c + _KELVIN)
        calc.set_simulation_time(simulation_time_s)
        precip = _build_precipitate(
          phase_name,
          interfacial_energy=interfacial_energy,
          nucleation_sites=nucleation_sites,
          morphology=morphology,
          aspect_ratio=aspect_ratio,
          growth_mode=growth_mode,
          initial_psd=initial_psd,
        )
        calc.with_matrix_phase(
          _build_matrix(matrix_phase, [precip], grain_radius_m, dislocation_density_m2)
        )

        result = calc.calculate(timeout_in_minutes=_PRECIP_TIMEOUT_MIN)
        times = _log_time_points(simulation_time_s, n_time_points)
        series = [_precip_point_at(result, phase_name, t) for t in times]
        distributions = [
          _precip_size_distribution(result, phase_name, t, list(setup["composition"]))
          for t in (size_distribution_at_s or [])
        ]
      except Exception:
        _reset_session()
        raise
      out = {
        "temperature_c": temperature_c,
        "simulation_time_s": simulation_time_s,
        "precipitate_phase": phase_name,
        "matrix_phase": matrix_phase,
        "database": setup["database"],
        "mobility_database": setup["mobility_database"],
        "composition_wt": setup["composition"],
        "nucleation_sites": nucleation_sites,
        "morphology": morphology,
        "growth_mode": growth_mode,
        "protected_elements": setup["protected"],
        "time_series": series,
      }
      if distributions:
        out["size_distributions"] = distributions
      if setup["dropped"]:
        out["dropped_elements"] = setup["dropped"]
      if setup["notes"]:
        out["note"] = " | ".join(setup["notes"])
      return out
  except Exception as exc:
    return _error(exc)


_GAS_CONSTANT = 8.314462618


def coarsening_rate_constant(
  temperature_c: float,
  precipitate_phase: str,
  rate_limiting_element: str,
  interfacial_energy: float = 0.3,
  matrix_phase: str = "BCC_A2",
  composition: dict[str, float] | None = None,
  sample_lot_no: int | None = None,
  database: str | None = None,
  mobility_database: str | None = None,
  suspend_phases: list[str] | None = None,
) -> dict:
  try:
    comp = _resolve_composition(composition, sample_lot_no)
    db = database or DEFAULT_DATABASE
    mob_db = mobility_database or DEFAULT_MOBILITY_DB
    phase_name = _resolve_phase_name(precipitate_phase)
    element = rate_limiting_element
    if element not in comp:
      raise ValueError(
        f"rate_limiting_element {element!r} is not in the composition {sorted(comp)}"
      )
    temp_k = temperature_c + _KELVIN
    with _tc_locked():
      try:
        session = _get_session()
        system = session.select_thermodynamic_and_kinetic_databases_with_elements(
          db, mob_db, _elements_from_composition(comp)
        ).get_system()
        calc = system.with_single_equilibrium_calculation()
        applied, unavailable = _apply_suspended_phases(
          calc, suspend_phases, _phases_in_system(system)
        )
        calc.set_condition("T", temp_k)
        _apply_composition(calc, comp)
        result = calc.calculate()
        stable = list(result.get_stable_phases())
        molar_volume = result.get_value_of(TQ.molar_volume_of_phase(phase_name))
        c_eq = result.get_value_of(
          TQ.composition_of_phase_as_mole_fraction(matrix_phase, element)
        )
        diffusivity = result.get_value_of(
          TQ.tracer_diffusion_coefficient(matrix_phase, element)
        )
      except Exception:
        _reset_session()
        raise
      k = (
        8.0 * interfacial_energy * molar_volume * c_eq * diffusivity
        / (9.0 * _GAS_CONSTANT * temp_k)
      )
      out = {
        "temperature_c": temperature_c,
        "precipitate_phase": phase_name,
        "matrix_phase": matrix_phase,
        "rate_limiting_element": element,
        "database": db,
        "mobility_database": mob_db,
        "composition_wt": comp,
        "interfacial_energy": interfacial_energy,
        "molar_volume_m3_per_mol": molar_volume,
        "equilibrium_mole_fraction_in_matrix": c_eq,
        "tracer_diffusion_coefficient_m2_per_s": diffusivity,
        "coarsening_rate_constant_m3_per_s": k,
        "model": "LSW: r^3 - r0^3 = k t, k = 8 sigma Vm Ceq D / (9 R T)",
        "stable_phases": stable,
        "r_after": [
          {"time_s": t, "hours": t / 3600.0, "mean_radius_m": (k * t) ** (1.0 / 3.0)}
          for t in (3600.0, 36000.0, 360000.0, 3600000.0)
        ],
      }
      notes = []
      if phase_name not in " ".join(stable).upper():
        notes.append(
          f"phase {phase_name} is not among the stable phases {stable} at {temperature_c} degC; "
          "its molar volume was still evaluated, but coarsening of a phase that is not stable "
          "here is not meaningful."
        )
      if unavailable:
        out["unavailable_suspend_phases"] = unavailable
      if applied:
        out["suspended_phases"] = applied
      if notes:
        out["note"] = " | ".join(notes)
      return out
  except Exception as exc:
    return _error(exc)


def _arrhenius_fit(temps_k: list[float], values: list[float]) -> dict | None:
  pts = [(1.0 / t, math.log(d)) for t, d in zip(temps_k, values) if d and d > 0.0]
  if len(pts) < 2:
    return None
  n = float(len(pts))
  sx = sum(x for x, _ in pts)
  sy = sum(y for _, y in pts)
  sxx = sum(x * x for x, _ in pts)
  sxy = sum(x * y for x, y in pts)
  denom = n * sxx - sx * sx
  if abs(denom) < 1e-30:
    return None
  slope = (n * sxy - sx * sy) / denom
  intercept = (sy - slope * sx) / n
  mean_y = sy / n
  ss_tot = sum((y - mean_y) ** 2 for _, y in pts)
  ss_res = sum((y - (intercept + slope * x)) ** 2 for x, y in pts)
  r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else 1.0
  return {
    "D0_m2_per_s": math.exp(intercept),
    "activation_energy_j_per_mol": -slope * _GAS_CONSTANT,
    "activation_energy_kj_per_mol": -slope * _GAS_CONSTANT / 1000.0,
    "r_squared": r2,
    "n_points": len(pts),
  }


def diffusivity(
  temperatures_c: list[float],
  element: str,
  phase: str = "FCC_A1",
  kind: str = "tracer",
  gradient_element: str | None = None,
  reference_element: str = "Fe",
  composition: dict[str, float] | None = None,
  sample_lot_no: int | None = None,
  database: str | None = None,
  mobility_database: str | None = None,
  suspend_phases: list[str] | None = None,
  diffusion_times_s: list[float] | None = None,
) -> dict:
  try:
    comp = _resolve_composition(composition, sample_lot_no)
    db = database or DEFAULT_DATABASE
    mob_db = mobility_database or DEFAULT_MOBILITY_DB
    phase_name = _resolve_phase_name(phase)
    if not temperatures_c:
      raise ValueError("temperatures_c is empty; give at least one temperature in degC")
    kind_l = (kind or "tracer").lower()
    unavailable_kinds: dict[str, str] = {}
    if kind_l == "intrinsic":
      unavailable_kinds["intrinsic"] = (
        "IntrinsicDiffusionCoefficient is not exposed by ThermodynamicQuantity in this "
        "TC-Python build; falling back to tracer"
      )
      kind_l = "tracer"
    if kind_l not in ("tracer", "chemical"):
      raise ValueError(f"kind must be 'tracer' or 'chemical' (got {kind!r})")
    grad_el = gradient_element or element
    times = list(diffusion_times_s) if diffusion_times_s else [3600.0, 36000.0, 360000.0]

    with _tc_locked():
      try:
        session = _get_session()
        system = session.select_thermodynamic_and_kinetic_databases_with_elements(
          db, mob_db, _elements_from_composition(comp)
        ).get_system()
        available = _phases_in_system(system)
        rows = []
        stable_by_temp = {}
        for temp_c in temperatures_c:
          temp_k = temp_c + _KELVIN
          calc = system.with_single_equilibrium_calculation()
          applied, unavailable = _apply_suspended_phases(calc, suspend_phases, available)
          calc.set_condition("T", temp_k)
          _apply_composition(calc, comp)
          result = calc.calculate()
          stable_by_temp[temp_c] = list(result.get_stable_phases())
          if kind_l == "tracer":
            quantity = TQ.tracer_diffusion_coefficient(phase_name, element)
          else:
            quantity = TQ.chemical_diffusion_coefficient(
              phase_name, element, grad_el, reference_element
            )
          value = result.get_value_of(quantity)
          rows.append({
            "temperature_c": temp_c,
            "diffusivity_m2_per_s": value,
            "diffusion_distance_m": [
              {"time_s": t, "hours": t / 3600.0,
               "sqrt_2Dt_m": math.sqrt(2.0 * value * t) if value and value > 0 else None}
              for t in times
            ],
          })
      except Exception:
        _reset_session()
        raise

    fit = _arrhenius_fit(
      [r["temperature_c"] + _KELVIN for r in rows],
      [r["diffusivity_m2_per_s"] for r in rows],
    )
    out = {
      "element": element,
      "phase": phase_name,
      "kind": kind_l,
      "database": db,
      "mobility_database": mob_db,
      "composition_wt": comp,
      "by_temperature": rows,
      "arrhenius": fit,
      "model": "D = D0 exp(-Q/RT); distance = sqrt(2 D t)",
    }
    if kind_l == "chemical":
      out["gradient_element"] = grad_el
      out["reference_element"] = reference_element
    if unavailable_kinds:
      out["unavailable_kinds"] = unavailable_kinds
    notes = []
    if fit is None:
      notes.append(
        "Arrhenius fit needs at least two temperatures with a positive diffusivity; "
        "only per-temperature values are returned"
      )
    absent = [t for t, ph in stable_by_temp.items()
              if phase_name not in " ".join(ph).upper()]
    if absent:
      notes.append(
        f"phase {phase_name} is not among the stable phases at {absent} degC "
        "(the diffusivity is still evaluated for that phase)"
      )
    if unavailable_kinds:
      notes.append(" | ".join(unavailable_kinds.values()))
    if notes:
      out["note"] = " | ".join(notes)
    out["stable_phases_by_temperature"] = {str(k): v for k, v in stable_by_temp.items()}
    return out
  except Exception as exc:
    return _error(exc)


def _apply_nucleation_sites(precip, sites: str) -> None:
  s = sites.lower()
  if s == "grain_boundaries":
    precip.set_nucleation_at_grain_boundaries()
  elif s == "dislocations":
    precip.set_nucleation_at_dislocations()
  else:
    precip.set_nucleation_in_bulk()


def _log_time_points(total_s: float, n: int) -> list[float]:
  import math

  if n <= 1 or total_s <= 0:
    return [total_s]
  start = math.log10(max(total_s * 1e-6, 1e-9))
  end = math.log10(total_s)
  step = (end - start) / (n - 1)
  return [10 ** (start + step * i) for i in range(n)]


def _precip_point_at(result, phase: str, t: float) -> dict:
  point = {"time_s": t}
  getters = {
    "number_density_m-3": "get_number_density_of",
    "mean_radius_m": "get_mean_radius_of",
    "volume_fraction": "get_volume_fraction_of",
    "nucleation_rate_m-3s-1": "get_nucleation_rate_of",
    "critical_radius_m": "get_critical_radius_of",
  }
  for key, method_name in getters.items():
    try:
      method = getattr(result, method_name)
      ts, ys = method(phase)
      point[key] = _interp_at(ts, ys, t)
    except Exception:
      point[key] = None
  return point


def _precip_size_distribution(result, phase: str, t: float, elements: list[str]) -> dict:
  out: dict = {"time_s": t}
  try:
    radii, densities = result.get_size_distribution_for_radius_of(phase, t)
    points = [
      {"radius_m": r, "number_density_per_m4": d} for r, d in zip(radii, densities)
    ]
    out["points"] = points
    state: dict = {
      "bins": [p for p in points if p["radius_m"] > 0 and p["number_density_per_m4"] > 0],
      "volume_fraction": _series_value_at(t, result.get_volume_fraction_of, phase),
      "composition_wt": {},
    }
    for element in elements:
      if element == "Fe":
        continue
      value = _series_value_at(
        t, result.get_precipitate_composition_in_weight_fraction_of, phase, element
      )
      if value is not None:
        state["composition_wt"][element] = value * 100.0
    out["precipitate_state"] = state
  except Exception as exc:
    out["points"] = []
    out["error"] = str(exc).encode("ascii", "replace").decode("ascii")
  return out


def _series_value_at(t: float, getter, *args):
  try:
    ts, ys = getter(*args)
    return _interp_at(ts, ys, t)
  except Exception:
    return None


def _interp_at(xs, ys, x: float):
  xs = list(xs)
  ys = list(ys)
  if not xs:
    return None
  if x <= xs[0]:
    return ys[0]
  if x >= xs[-1]:
    return ys[-1]
  for i in range(1, len(xs)):
    if x <= xs[i]:
      x0, x1, y0, y1 = xs[i - 1], xs[i], ys[i - 1], ys[i]
      if x1 == x0:
        return y1
      return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
  return ys[-1]


class TcPythonBackend(ThermoBackend):
  """The tools of interface.ThermoBackend, computed with Thermo-Calc through TC-Python."""


for _name in ['list_databases', 'equilibrium_phases', 'equilibrium_phase_composition', 'tempering_phase_scan', 'transformation_temperatures', 'carbide_driving_force', 'paraequilibrium_phase_composition', 'molar_volume', 'diffusivity', 'coarsening_rate_constant', 'precipitation_isothermal']:
  setattr(TcPythonBackend, _name, staticmethod(globals()[_name]))
