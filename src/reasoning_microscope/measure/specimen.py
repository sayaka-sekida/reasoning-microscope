"""
Structured data centred on the "specimens" extracted from papers (the specimen ledger, input/specimens.json).

Full-text search in RAG cannot do **narrowing that combines conditions**, such as "the Mn map of the specimen of
Fe-0.2C-3Mn-1.5Si annealed at 725 °C for 24 h". The specimen is used as the node that links composition, heat
treatment, specimen preparation, measurement conditions and results.

The ledger is a JSON list with one entry per specimen; each entry has the fields of `Specimen` below, with
`treatments`, `preparation` and `measurement_plans` as nested objects with the fields of `Treatment`,
`Preparation` and `MeasurementPlan`. Fields with a default may be omitted. This release only reads the ledger
(get_related, describe_node, search_specimens); the classes here record its format.

Design points:

- **Extraction only goes as far as a suggestion; a person confirms** (`status`). Papers are written
  differently by different people, and a machine reading cannot be taken as authoritative.
- **Always keep the section number of the evidence.** Without a way back to the original text, the extraction
  itself cannot be checked.
- **Also keep why that condition was chosen (`purpose`).** Papers state, for example, "homogenisation for 48 h
  from a diffusion-distance calculation for an Mn segregation width of 124 µm", "tempering at 450 °C to prevent
  cracking in rolling", "austenitising at 900 °C, chosen as a temperature above Ae3 = 862 °C"; this is as
  valuable as the condition itself.
- **Keep the heating method, atmosphere and cooling separately from the condition.** The same "900 °C 600 s"
  gives a different microstructure in a salt bath or a dilatometer, with water quenching or He gas cooling.
"""

from __future__ import annotations

from dataclasses import dataclass, field

STATUS_SUGGESTED = "suggested"
STATUS_CONFIRMED = "confirmed"
STATUS_REJECTED = "rejected"
STATUSES = (STATUS_SUGGESTED, STATUS_CONFIRMED, STATUS_REJECTED)


@dataclass
class Treatment:
  """One heat treatment, surface treatment or working step. Steps are ordered for each specimen.

  Fields:
    seq: order of the step within the specimen (1, 2, ...).
    kind: type of step (e.g. austenitising, tempering, rolling, nitriding).
    temperature_c: temperature [°C].
    time_s: holding time [s]. 0 means no hold (e.g. as-quenched).
    method: heating means (e.g. salt bath, tube furnace, dilatometer).
    atmosphere: atmosphere (e.g. Ar, vacuum).
    container: container or encapsulation (e.g. sealed quartz tube).
    cooling: cooling method (e.g. water quench, He gas cooling, furnace cooling).
    cooling_rate_c_per_s: cooling rate [°C/s].
    specimen_size: size of the specimen during the step.
    equipment: equipment used.
    purpose: why this condition was chosen, as stated in the paper.
    source_section: section of the paper that gives the step.
    note: free-text note."""

  seq: int
  kind: str
  temperature_c: float | None = None
  time_s: float | None = None
  method: str = ""
  atmosphere: str = ""
  container: str = ""
  cooling: str = ""
  cooling_rate_c_per_s: float | None = None
  specimen_size: str = ""
  equipment: str = ""
  purpose: str = ""
  source_section: str = ""
  note: str = ""


@dataclass
class Preparation:
  """Preparation of the specimen for observation (polishing, etching).

  Fields:
    polishing: polishing procedure (e.g. colloidal silica).
    etchant: etchant.
    etch_time_s: etching time [s].
    electropolish: electropolishing conditions.
    surface: observed surface (e.g. TD plane).
    source_section: section of the paper that gives the preparation.
    note: free-text note."""

  polishing: str = ""
  etchant: str = ""
  etch_time_s: float | None = None
  electropolish: str = ""
  surface: str = ""
  source_section: str = ""
  note: str = ""


@dataclass
class MeasurementPlan:
  """Measurement conditions stated in the paper (the reference against which the conditions in the measurement data are checked).

  Fields:
    technique: measurement technique (e.g. EBSD, EPMA, SEM).
    equipment: instrument.
    accel_kv: accelerating voltage [kV].
    probe_current_na: probe current [nA].
    step_um: step size [µm].
    dwell_ms: dwell time per point [ms].
    magnification: magnification, as written in the paper.
    standards: standards used for quantification.
    corrections: corrections applied (e.g. ZAF).
    source_section: section of the paper that gives the conditions.
    note: free-text note."""

  technique: str
  equipment: str = ""
  accel_kv: float | None = None
  probe_current_na: float | None = None
  step_um: float | None = None
  dwell_ms: float | None = None
  magnification: str = ""
  standards: str = ""
  corrections: str = ""
  source_section: str = ""
  note: str = ""


@dataclass
class Specimen:
  """One specimen, identified by its name in the paper.

  Fields:
    specimen_id: `<doc_id>#<name>`; unique in the ledger.
    doc_id: ID of the document the specimen comes from (the id in papers.jsonl).
    name: the specimen's name in the paper.
    composition: composition text, e.g. `Fe-0.2C-1.5Mn`. Text after the nominal name (analysed values,
      as-received values) is allowed; give the nominal composition first.
    form: form of the material (e.g. hot-rolled plate).
    naming_rule: how the files or folders of this specimen are named, in words.
    folder_patterns: regular expressions (case-insensitive) that match the names or paths of the files or
      folders of this specimen. A match is strong evidence in linking measurements to the specimen.
    treatments: list of `Treatment`, in order.
    preparation: `Preparation`, or null.
    measurement_plans: list of `MeasurementPlan`.
    status: `suggested` (extracted by machine, default), `confirmed` (confirmed by a person) or
      `rejected` (rejected by a person). Entries judged by a person are not overwritten by new suggestions.
    reviewed_at: when a person reviewed the entry.
    source_section: section of the paper that describes the specimen.
    note: free-text note.
    in_document: whether the specimen's composition appears in the text of the document; null if not checked."""

  specimen_id: str
  doc_id: str
  name: str
  composition: str = ""
  form: str = ""
  naming_rule: str = ""
  folder_patterns: list[str] = field(default_factory=list)
  treatments: list[Treatment] = field(default_factory=list)
  preparation: Preparation | None = None
  measurement_plans: list[MeasurementPlan] = field(default_factory=list)
  status: str = STATUS_SUGGESTED
  reviewed_at: str = ""
  source_section: str = ""
  note: str = ""
  in_document: bool | None = None

  @property
  def confirmed(self) -> bool:
    return self.status == STATUS_CONFIRMED



