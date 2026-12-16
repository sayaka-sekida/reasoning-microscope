"""
Plug-in point for thermodynamic calculation (the tools of the tc-local server).

In the paper, these tools were provided by a server that calls Thermo-Calc from TC-Python.
That server needs a commercial license and is not included. Instead, the tool names,
arguments and descriptions are kept here. The user inherits ThermoBackend and implements
the methods with the calculation software at hand (Thermo-Calc, pycalphad, etc.).

Handling of the composition (done by the server before a method is called):
  composition (element -> wt%; Fe is the balance) > sample_lot_no (looked up in the table
  config.COMPOSITIONS_FILE) > the approximate composition of SCM435, the steel of the paper,
  in this order; the result is passed to the method as composition.
  sample_lot_no is passed through as it is, so the implementation need not use it.

Phase names follow the notation of the Thermo-Calc steel database (TCFE) (FCC_A1, BCC_A2,
CEMENTITE, etc.). When implementing with other software, translate them in the implementation.
"""

from __future__ import annotations

from typing import Any

from ..plugin import tool

SCM435_WT = {"C": 0.38, "Cr": 1.05, "Mo": 0.22, "Mn": 0.75, "Si": 0.25}


class ThermoBackend:
  """Thermodynamic calculation tools. Each method becomes one MCP tool."""

  @tool
  def list_databases(self) -> dict[str, Any]:
    """Return the names of the available thermodynamic databases.

    Use cases:
      - Check whether the DB generation to be compared with literature values is available

    **Being listed and actually opening can be different things** (a generation the license
    does not allow fails at calculation time). The implementation should preferably show
    the DBs it has confirmed actually open.

    Returns:
      databases (list of DB names) / default (name of the default DB).
    """
    raise NotImplementedError

  @tool
  def equilibrium_phases(
    self,
    temperature_c: float,
    composition: dict[str, float] | None = None,
    sample_lot_no: int | None = None,
    database: str | None = None,
    suspend_phases: list[str] | None = None,
    gibbs_energy_additions: dict[str, float] | None = None,
  ) -> dict[str, Any]:
    """Return the stable phases and their mole fractions at a given temperature and composition.

    Use cases:
      - Get the stable phases and phase fractions at the heat-treatment temperature, and
        obtain the amount of precipitate to put into the precipitation-strengthening
        equation (Ashby-Orowan) or the grain-growth pinning equation (Zener) (both use
        volume fractions; the result is in mole fractions, so convert with molar_volume)
      - Get the reference line (equilibrium value) for phase fractions measured by XRD or
        electrolytic extraction
      - Check the boundary where the precipitating phase changes when the composition or
        atmosphere is changed

    Args:
      temperature_c: Equilibrium temperature [degC].
      composition: dict of element -> wt% (Fe is the balance).
      sample_lot_no: Lot number in the composition table. If given, the measured composition is used.
      database: Thermodynamic DB to use. If not given, the default DB.
      suspend_phases: List of phases excluded from the calculation (e.g. ["GAS"]). The default
        None lets all phases take part.
        **Phases that do not form within the actual heat-treatment time (graphite, gas, etc.)
        enter the equilibrium solution**, so calculations compared with experiments need
        exclusions for each steel type.
          - Nitrogen steels (N >= about 0.1 wt%): ["GAS", "MN6N5", "SI3N4", ...]
            If GAS is allowed, "the state in which elements have escaped into the gas" becomes
            the solution, and **GAS alone is not enough** (nitrides take the nitrogen and the
            gamma fraction drops to half or less). First look at stable_phases without
            exclusions, identify the phases taking the nitrogen, and add them to the list too.
          - High-Si steels (Si >= 1.5 wt%) or high-C steels (C >= 0.5 wt%; even with low Si): ["GRAPHITE"]
            Graphite becomes a stable phase and takes the carbon, and **the eutectoid
            temperature (the Ae1/Acm side) comes out several tens of K higher**.
            The Ae3 side is hardly affected.
          - Ordinary low-alloy steels (SCM435, etc.): no exclusion needed.
        Keep GAS to imitate the open system of a gas-flow furnace. **Phase names that do not
        exist in the DB are dropped and listed in `unavailable_suspend_phases` and `note`, and
        the calculation continues** (so that one misspelling does not lose the main purpose).
        Check with `suspended_phases` that the intended phases were excluded.
      gibbs_energy_additions: Constant added to the Gibbs energy of a phase {phase name: J/mol}
        (default None = no correction). The unit is **per mole of formula unit of that phase**.
        Use case: an equilibrium with -300 J/mol added to gamma to stabilise gamma. An error
        if the phase name is not in the DB. The applied values are returned in
        `gibbs_energy_additions`.

    Returns:
      stable_phases / phase_fractions (phase name -> mole fraction; phase names carry an
      ordinal, e.g. BCC_A2#1) / composition (composition used in the calculation) /
      database / suspended_phases.
    """
    raise NotImplementedError

  @tool
  def equilibrium_phase_composition(
    self,
    temperature_c: float,
    phase: str = "CEMENTITE",
    elements: list[str] | None = None,
    composition: dict[str, float] | None = None,
    sample_lot_no: int | None = None,
    database: str | None = None,
    suspend_phases: list[str] | None = None,
    gibbs_energy_additions: dict[str, float] | None = None,
  ) -> dict[str, Any]:
    """Return the element concentrations (wt%) in a given phase at a given temperature.

    Use cases:
      - Compare the in-phase concentration measured on extraction residue, 3DAP or EPMA with
        the equilibrium value, and judge how close to equilibrium it is (mass fraction)
      - Estimate the concentration in the partner phase from the tie line / get the
        partition coefficient between two phases
      - Get the amount in solid solution in a phase, as a criterion for solid-solution
        strengthening or supersaturation

    Args:
      phase: Phase whose composition is examined (default CEMENTITE).
      elements: Elements whose concentrations are returned (if not given, the default is
        C/Cr/Mo in the composition).
      suspend_phases: List of phases excluded from the calculation. **Nitrogen steels need
        ["GAS", nitrides...], and high-Si and high-C steels (C >= 0.5 wt%) need ["GRAPHITE"]**
        (see equilibrium_phases). If GAS is kept for a nitrogen steel, the phase composition
        of "an alloy whose nitrogen has escaped into the gas" is returned.
      gibbs_energy_additions: Constant added to the Gibbs energy of a phase {phase name: J/mol}
        (per mole of formula unit of the phase). See equilibrium_phases for details.
      The other arguments are the same as for equilibrium_phases.
    """
    raise NotImplementedError

  @tool
  def tempering_phase_scan(
    self,
    temperatures_c: list[float],
    composition: dict[str, float] | None = None,
    sample_lot_no: int | None = None,
    database: str | None = None,
    suspend_phases: list[str] | None = None,
    gibbs_energy_additions: dict[str, float] | None = None,
  ) -> dict[str, Any]:
    """Calculate the stable phases and mole fractions at several temperatures in one call.

    Use cases:
      - Line up the equilibrium amount of precipitate at each temperature, and evaluate what
        fraction of the equilibrium value the measurement has reached
      - Find the intercritical annealing temperature that gives the target phase fraction
        (in-phase concentrations are not returned; get them per temperature with
        equilibrium_phase_composition)
      - Narrow down the temperature range where the target phase appears or disappears

    Args:
      temperatures_c: List of temperatures [degC] to evaluate.
      suspend_phases: List of phases excluded from the calculation (see equilibrium_phases).
      gibbs_energy_additions: The same values are added at all temperatures (see equilibrium_phases).
      The other arguments are the same as for equilibrium_phases.

    The keys of the returned phase_fractions carry an ordinal (BCC_A2#1, etc.). **FCC_A1#2 is
    "the second fcc composition set", and what it is depends on the steel** (MC carbide in
    V/Nb/Ti-added steels, TiN in steels containing Ti+N, Cu-rich fcc in Cu-containing steels).
    Do not assume it is a carbide; check it by its composition.
    """
    raise NotImplementedError

  @tool
  def transformation_temperatures(
    self,
    composition: dict[str, float] | None = None,
    sample_lot_no: int | None = None,
    database: str | None = None,
    temperature_min_c: float = 400.0,
    temperature_max_c: float = 1000.0,
    suspend_phases: list[str] | None = None,
    gibbs_energy_additions: dict[str, float] | None = None,
  ) -> dict[str, Any]:
    """Estimate the A1 (austenite appears) and A3 (ferrite disappears) transformation temperatures from a temperature step calculation.

    Use cases:
      - Make a table of transformation points of the material, and design the
        austenitising, isothermal transformation and tempering temperatures (temperature [degC])
      - Compare in which direction alloying additions move A1 / A3 (increase or decrease of temperature)
      - Judge whether the tempering temperature exceeds A1 and re-austenitises the steel

    Returns the boundary temperatures where the mole fractions of BCC_A2 (ferrite) and
    FCC_A1 (austenite) appear or disappear.

    **Note the definition of A1**: A1 in this tool is "the temperature at which austenite
    first appears". The literature sometimes defines Ae1 as "the boundary temperature between
    the alpha+gamma and alpha+gamma+theta regions (= the temperature at which cementite
    disappears)", in which case a difference of about 20 K appears (a difference of
    definition, not an error).

    **Valid for hypoeutectoid compositions only.** `A3_ferrite_end_c` can be read as Ae3 only
    on the hypoeutectoid side, where ferrite is the last phase to disappear on the high
    temperature side. In hypereutectoid compositions ferrite disappears just above Ae1, so
    the returned value is neither Ae3 nor Acm.

    The returned values are equilibrium temperatures (Ae). Ac1 / Ac3 observed on actual
    heating come out higher depending on the heating rate, so allow for the transformation
    delay when comparing with measurements.

    Args:
      temperature_min_c / temperature_max_c: Temperature range to search [degC].
      suspend_phases: List of phases excluded from the calculation. **Required for nitrogen
        steels and high-Si and high-C steels** (see equilibrium_phases). If graphite is kept
        for high-Si or high-C steels, the eutectoid equilibrium is replaced and A1 comes out
        several tens of K higher.
      gibbs_energy_additions: Use case: adding -300 J/mol to FCC_A1 stabilises gamma and
        lowers A1 and A3. See equilibrium_phases for details.

    Returns:
      A1_austenite_start_c / A3_ferrite_end_c, and the composition and DB used in the calculation.
    """
    raise NotImplementedError

  @tool
  def carbide_driving_force(
    self,
    temperature_c: float,
    composition: dict[str, float] | None = None,
    sample_lot_no: int | None = None,
    database: str | None = None,
    suspend_phases: list[str] | None = None,
  ) -> dict[str, Any]:
    """Return the normalised precipitation driving force of each carbide phase at a given temperature.

    Use cases:
      - Get the ranking of precipitation driving forces of carbides and nitrides, and
        relate it to the ranking of measured precipitate number density and size
        (normalised driving force = dimensionless)
      - Explain conditions where nothing precipitates despite a driving force, from the
        balance between the change of driving force with temperature and the diffusion distance

    The larger the positive driving force, the stronger the tendency to precipitate. The
    target phases are resolved by matching against the phase names that exist in the DB
    (cementite, M7C3, M23C6, M6C, M3C2, MC, FCC_A1#2, HCP_A3#2, etc.).
    **Transition carbides of early tempering (epsilon / eta / chi) have no thermodynamic data
    in the DB and are not covered.**
    **A stable phase returns a driving force of 0.0**, so to avoid confusing "no value" with
    "zero driving force", phases that could not be calculated are shown explicitly with the
    value null, and phases that did not exist in the DB are listed in unavailable_phases.

    **Note: FCC_A1#2 is not necessarily a carbide.** It is "the second fcc composition set":
    an MC carbide in V/Nb/Ti-added steels, but TiN in steels containing Ti+N and Cu-rich fcc
    in Cu-containing steels. Check what a value reported as a carbide actually is with
    equilibrium_phase_composition.

    Args:
      suspend_phases: List of phases excluded from the reference equilibrium (see
        equilibrium_phases). The driving force is "how much the phase wants to precipitate,
        seen from this equilibrium state", so a different reference equilibrium gives a
        different value. If the target phase itself is suspended, its driving force cannot
        be evaluated.
      The other arguments are the same as for equilibrium_phases.
    """
    raise NotImplementedError

  @tool
  def paraequilibrium_phase_composition(
    self,
    temperature_c: float,
    phase: str = "BCC_A2",
    reference_phase: str = "FCC_A1",
    elements: list[str] | None = None,
    unit: str = "mole_fraction",
    interstitials: list[str] | None = None,
    composition: dict[str, float] | None = None,
    sample_lot_no: int | None = None,
    database: str | None = None,
  ) -> dict[str, Any]:
    """Return the concentration of each element in `phase` on the paraequilibrium tie line (mole fraction or mass fraction).

    Use cases:
      - Get the in-phase concentration under paraequilibrium referenced to one phase, and
        check the temperature range where the difference from orthoequilibrium is small

    Builds the paraequilibrium tie line that takes `reference_phase` (default FCC_A1) as a
    single phase with the alloy composition, and solves `phase` (default BCC_A2) with
    "substitutional mole fractions = those of reference, interstitial chemical potentials =
    those of reference". The interstitials (C, N) are redistributed so that their chemical
    potentials are equal in both phases, and the substitutionals are frozen. If
    `phase` = `reference_phase`, the alloy composition itself is returned.

    Args:
      temperature_c: Temperature [degC].
      phase: Phase whose concentrations are returned (default BCC_A2).
      reference_phase: Partner of the paraequilibrium (the side with the alloy composition; default FCC_A1).
      elements: Elements whose concentrations are returned. If not given, all elements including Fe.
      unit: "mole_fraction" (default) or "mass_fraction".
      interstitials: Interstitial elements. If not given, C and N in the composition are used.
        An explicit empty list [] is treated as partitionless (the T0 condition).
      The other arguments are the same as for equilibrium_phases.
    """
    raise NotImplementedError

  @tool
  def molar_volume(
    self,
    temperature_c: float,
    phases: list[str] | None = None,
    composition: dict[str, float] | None = None,
    sample_lot_no: int | None = None,
    database: str | None = None,
    suspend_phases: list[str] | None = None,
  ) -> dict[str, Any]:
    """Return the molar volume [m3/mol] of the system and of each phase, and the volume fraction of each phase.

    Use cases:
      - Convert an amount of precipitate given in mole fraction into volume fraction (vol%)
        (measurements and strengthening equations are mostly based on volume fraction)
      - From the molar volume change dV that accompanies a transformation or precipitation,
        estimate the stress-induced energy barrier W = sigma*dV (J/mol)

    Args:
      phases: Target phases. If not given, all stable phases.
      The other arguments are the same as for equilibrium_phases.

    The returned volume_fraction is the volume fraction. **It is null for phases and DBs that
    have no molar volume data**, so when null is returned, take it that the DB has no data,
    and if needed check with another DB generation.
    """
    raise NotImplementedError

  @tool
  def diffusivity(
    self,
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
  ) -> dict[str, Any]:
    """Get diffusion coefficients from the mobility DB as a function of temperature, and convert them to Arrhenius coefficients and diffusion distances.

    Use cases:
      - Narrow down the rate-controlling element and temperature range before estimating
        holding times for homogenisation or tempering
      - Compare the segregation width with the diffusion distance to get the order of
        magnitude of the holding time needed

    For the given phase and composition, gets the diffusion coefficient at each temperature
    and finds D0 and the activation energy Q by least squares on ln D = ln D0 - Q/(RT).
    Also returns the diffusion distance sqrt(2 D t) for typical holding times (a guide to the
    distance over which concentrations change significantly).

    Args:
      temperatures_c: List of temperatures [degC] to evaluate. At least 2 points are needed
        for the Arrhenius coefficients.
      element: Diffusing element.
      phase: Phase in which diffusion takes place (e.g. FCC_A1 / BCC_A2 / CEMENTITE).
      kind: `tracer` (tracer diffusion coefficient; the mobility of a single element) /
        `chemical` (chemical diffusion coefficient; the response to a concentration gradient,
        needs gradient_element). If a kind that cannot be obtained is requested, the reason
        is put in unavailable_kinds and tracer is returned.
      gradient_element: Element on the concentration-gradient side when kind="chemical"
        (if not given, the same as element).
      reference_element: Reference element when kind="chemical" (default Fe).
      mobility_database: Mobility DB. If not given, the default.
      diffusion_times_s: Times [s] used for the distance conversion (default 1h / 10h / 100h).
      The other arguments are the same as for equilibrium_phases.

    Returns:
      by_temperature (diffusion coefficient and diffusion distance per temperature) /
      arrhenius (fitting result). If the phase is not stable at a given temperature, the value
      itself can still be evaluated, so the calculation continues and the stable phases are
      added to `note`.
    """
    raise NotImplementedError

  @tool
  def coarsening_rate_constant(
    self,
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
  ) -> dict[str, Any]:
    """Obtain the LSW coarsening rate constant k analytically from an equilibrium calculation and the mobility DB.

    Use cases:
      - Estimate carbide coarsening on the long-time side (growth of the mean radius)
        without running a precipitation calculation
      - Independently check whether the coarsening regime of a precipitation calculation
        agrees with theory

    Calculates the rate constant of r^3 - r0^3 = k * t (r is the mean radius [m], t is the
    time [s]) by the following equation.

        k = 8 * sigma * Vm * C_eq * D / (9 * R * T)

    sigma is the interfacial energy, Vm the molar volume of the precipitate phase, C_eq the
    equilibrium mole fraction of the rate-controlling element in the matrix, D the tracer
    diffusion coefficient of that element in the matrix, R the gas constant and T the
    absolute temperature.

    Args:
      rate_limiting_element: Element that controls coarsening (for substitutional carbides,
        a slowly diffusing metallic element such as Cr or Mo; **often not C**).
      interfacial_energy: Interfacial energy [J/m^2] (default 0.3; k is proportional to sigma,
        so the uncertainty of this value becomes the uncertainty of k as it is).
      The other arguments are the same as for precipitation_isothermal.

    Besides k, the result gives in `r_after` the mean radius at typical times (1h / 10h /
    100h / 1000h), as r = (k t)^(1/3) with initial radius r0 = 0. **The nucleation and
    growth stages are not included**, so it cannot be used for predictions on the
    short-time side.
    """
    raise NotImplementedError

  @tool
  def precipitation_isothermal(
    self,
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
  ) -> dict[str, Any]:
    """Isothermal precipitation simulation (nucleation, growth and coarsening; multicomponent).

    Use cases:
      - Evaluate the amount of precipitation strengthening and the progress of coarsening
        from the time evolution of number density, mean radius and volume fraction
      - Vary the interfacial energy and nucleation sites to find conditions that match the
        measured precipitate distribution
      - Pass the final size distribution of stage 1 as the initial state of stage 2, and
        calculate multi-step tempering as a chain

    Returns the time evolution of the number density, mean radius, volume fraction,
    nucleation rate and critical radius of the precipitate phase during isothermal ageing at
    the given temperature. If `size_distribution_at_s` is given, the size distribution at
    those times (radius [m] and size density [m^-4]) is returned as well. The mean radius
    alone cannot be compared with a measured distribution, so get the distribution too when
    comparing with measurements (SEM/TEM/APT).

    Args:
      temperature_c: Isothermal ageing temperature [degC].
      simulation_time_s: Simulation time [s].
      precipitate_phase: Precipitate phase name (e.g. CEMENTITE, M23C6, M7C3, MC).
      matrix_phase: Matrix phase name (default BCC_A2).
      interfacial_energy: Matrix/precipitate interfacial energy [J/m^2]. If not given, the
        estimate of the calculation software.
        **The adjustable quantity that affects the result most**; calibration against one
        measured point is assumed.
      nucleation_sites: Nucleation sites. "bulk" / "grain_boundaries" / "dislocations".
      morphology: Precipitate morphology. "sphere" (default) / "plate" / "needle" / "cuboid".
      aspect_ratio: Aspect ratio for plates and needles.
      growth_mode: Growth mode. "simplified" / "general" / "advanced" / "para_eq" /
        "nple" / "pe_automatic". Cementite in low-temperature tempering actually grows under
        paraequilibrium, where substitutional elements cannot move, so "para_eq" is closer
        to reality.
      initial_psd: Initial state of the precipitates. **Passing the previous stage's
        `size_distributions[].precipitate_state` as a whole** is the way to chain multi-step
        heat treatments. It is a valid initial state only when all three of the following
        are present:
          {"bins": [{"radius_m": 1e-9, "number_density_per_m4": 1e30}, ...],
           "volume_fraction": 0.05,
           "composition_wt": {"C": 6.7, "Cr": 8.0}}
        The unit of `bins` is **m^-4** (per unit volume and unit length), not the number
        density [m^-3].
      grain_radius_m: Grain radius of the matrix [m] (affects the site density for grain
        boundary nucleation).
      dislocation_density_m2: Dislocation density of the matrix [m^-2] (affects the site
        density for nucleation on dislocations).
      size_distribution_at_s: List of times [s] at which the size distribution is returned.
      n_time_points: Number of time points in the result (logarithmically spaced).
      keep_elements: Elements kept even when the number of elements is reduced.
      database / mobility_database: Thermodynamic DB and mobility DB. If not given, the defaults.

    An implementation that reduces the number of elements to limit the computation returns
    the removed elements in note / dropped_elements. The reduction keeps Fe, C and **the
    elements the precipitate phase needs** (V for VC) first, then keeps the top elements by
    wt%. **When calculating MC precipitation in a steel with a small V addition, always pass
    keep_elements=["V"]** (otherwise V is dropped and the calculation becomes the meaningless
    "VC precipitation in an alloy without V").
    """
    raise NotImplementedError
