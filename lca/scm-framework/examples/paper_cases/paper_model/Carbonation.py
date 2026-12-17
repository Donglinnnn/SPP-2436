from __future__ import annotations

from dataclasses import dataclass, field
from math import log, pi
from typing import Any, Dict, Optional


# ============================================================
# Generic carbonation inventory model
# Route-adaptive version
# ------------------------------------------------------------
# Internal basis
#   1 kg dry carbonatable feed
#
# Main logic
#   1) Read retained CO2 uptake from the material record
#   2) Calculate dry carbonated product mass
#   3) Build water and CO2 make-up balances
#   4) Activate route-dependent unit operations
#   5) Report per kg dry feed and per kg dry carbonated product
# ============================================================


KWH_PER_J = 1.0 / 3_600_000.0
KWH_PER_KJ = 1.0 / 3600.0
CO2_MOLAR_MASS_KG_PER_MOL = 0.04401
GAS_CONSTANT_J_PER_MOL_K = 8.31446261815324

# Positive magnitudes of exothermic carbonation reaction heat, normalized per
# mol CO2 taken up. These are screening/proxy values; case builders can always
# override them with an explicit `reaction_heat_kj_per_mol_co2`.
REACTION_HEAT_LIBRARY_KJ_PER_MOL_CO2: Dict[str, Dict[str, Any]] = {
    "cao_to_calcite": {
        "reaction_heat_kj_per_mol_co2": 178.3,
        "reaction": "CaO + CO2 -> CaCO3",
        "note": "Free lime carbonation proxy.",
    },
    "portlandite_to_calcite": {
        "reaction_heat_kj_per_mol_co2": 113.7,
        "reaction": "Ca(OH)2 + CO2 -> CaCO3 + H2O",
        "note": "Portlandite carbonation proxy.",
    },
    "c2s_to_calcite_silicic_acid": {
        "reaction_heat_kj_per_mol_co2": 203.5,
        "reaction": "Ca2SiO4 + 2CO2 + 2H2O -> 2CaCO3 + H4SiO4",
        "note": "Dicalcium silicate proxy used by Li et al. 2023.",
    },
    "c3s_to_calcite_silicic_acid": {
        "reaction_heat_kj_per_mol_co2": 195.1,
        "reaction": "Ca3SiO5 + 3CO2 + 2H2O -> 3CaCO3 + H4SiO4",
        "provenance_tag": "DER/LIT",
        "note": (
            "Tricalcium silicate proxy. Derived as "
            "(2*C2S carbonation heat + CaO carbonation heat)/3 mol CO2."
        ),
        "source_note": (
            "Derived proxy from Li et al. 2023 C2S carbonation heat and "
            "the CaO-to-calcite reaction heat used in this library."
        ),
    },
    "csh_to_calcite_silica_gel": {
        "reaction_heat_kj_per_mol_co2": 218.6,
        "reaction": (
            "3CaO.2SiO2.4H2O + 3CO2 -> "
            "3CaCO3 + 2SiO2(am) + 4H2O"
        ),
        "provenance_tag": "DER/LIT",
        "note": (
            "Stoichiometric C-S-H proxy based on C3S2H4. Derived by Hess cycle "
            "from C3S carbonation, C3S hydration heat, and portlandite carbonation."
        ),
        "source_note": (
            "C-S-H composition is variable; this is a C3S2H4 proxy informed by "
            "Richardson 2008 and C-S-H(I) carbonation studies by Garbev/Black et al. "
            "The heat value is derived, not directly measured."
        ),
    },
}

# Piccinno-style 10,000 L stirred reactor scenario used when route-specific
# equipment data are not supplied.
PICCINNO_MIXTURE_VOLUME_M3 = 10.0
PICCINNO_REACTOR_VOLUME_M3 = PICCINNO_MIXTURE_VOLUME_M3
PICCINNO_REACTOR_FILL_FRACTION = 1.0
PICCINNO_MIXING_POWER_NUMBER = 0.79
PICCINNO_IMPELLER_SPEED_PER_S = 0.658
PICCINNO_IMPELLER_DIAMETER_M = 0.803
PICCINNO_STIRRING_EFFICIENCY = 0.90
PICCINNO_TANK_DIAMETER_M = 2.41
STANDARD_GRAVITY_M_PER_S2 = 9.81
PICCINNO_GAS_EFFICIENCY = 0.30


# Route presets define which unit operations are available by default. Numeric
# operating conditions such as L/S ratio, pressure, gas flow, and operation
# energy should come from the case builder or an explicit scenario.
CARBONATION_ROUTE_PRESETS: Dict[str, Dict[str, Any]] = {
    "dry_semi_dry_gas_solid": {
        "liquid_to_solid_ratio": 0.0,
        "gas_circulation": True,
        "pressurization": False,
        "mixing": False,
        "heating": False,
        "clarifier": False,
        "centrifuge": False,
        "filtration": False,
        "drying": False,
        "wastewater": False,
        "comment": "Dry or semi-dry gas-solid carbonation route.",
    },
    "wet_low_water": {
        "liquid_to_solid_ratio": 0.0,
        "gas_circulation": True,
        "pressurization": False,
        "mixing": True,
        "heating": False,
        "clarifier": False,
        "centrifuge": False,
        "filtration": False,
        "drying": False,
        "wastewater": False,
        "comment": "Low-water wet or humidified-solid carbonation route.",
    },
    "slurry_high_water": {
        "liquid_to_solid_ratio": 0.0,
        "gas_circulation": True,
        "pressurization": False,
        "mixing": True,
        "heating": False,
        "clarifier": True,
        "centrifuge": True,
        "filtration": False,
        "drying": False,
        "wastewater": True,
        "comment": "Wet slurry carbonation route.",
    },
    "pressurized_slurry": {
        "liquid_to_solid_ratio": 0.0,
        "gas_circulation": False,
        "pressurization": True,
        "mixing": True,
        "heating": False,
        "clarifier": True,
        "centrifuge": True,
        "filtration": False,
        "drying": False,
        "wastewater": True,
        "comment": "Pressurized wet slurry carbonation route.",
    },
}


# Captured/liquefied CO2 supply scenario parameters. These are not used by the
# baseline route-adaptive model unless a case builder explicitly calls the
# helper function.
CAPTURED_CO2_MINERALIZATION_PLANT_KWH_PER_KG = 0.000133
CAPTURED_CO2_SUPPLY_KWH_PER_KG_CO2 = 0.276


@dataclass
class CarbonationMaterialSettings:
    co2_uptake_kg: float

    def __post_init__(self) -> None:
        if self.co2_uptake_kg < 0:
            raise ValueError("co2_uptake_kg must be non-negative.")


@dataclass
class CarbonationRouteSettings:
    carbonation_route: str = "lab_benchmark"

    def __post_init__(self) -> None:
        valid_routes = {"lab_benchmark", *CARBONATION_ROUTE_PRESETS.keys()}
        if self.carbonation_route not in valid_routes:
            raise ValueError(
                f"carbonation_route must be one of {sorted(valid_routes)}."
            )


@dataclass
class CarbonationProcessSettings:
    # Water and CO2 balance
    liquid_to_solid_ratio: Optional[float] = None
    water_kg: Optional[float] = None
    water_recycle_ratio: float = 0.0
    water_loss_kg: float = 0.0
    water_purge_kg: Optional[float] = None
    wastewater_out_kg: Optional[float] = None
    co2_loss_fraction: float = 0.10

    # Batch scale
    reactor_volume_m3: float = PICCINNO_REACTOR_VOLUME_M3
    active_slurry_volume_m3: Optional[float] = None
    reactor_fill_fraction: float = PICCINNO_REACTOR_FILL_FRACTION
    batch_loading_kg_per_m3: Optional[float] = None
    water_density_kg_per_m3: float = 1000.0
    solid_density_kg_per_m3: float = 2600.0

    # Reaction and heat
    t_reaction_h: float = 24.0
    t0_C: float = 20.0
    t_reaction_C: float = 20.0
    cp_solid_kj_per_kgK: float = 0.90
    cp_water_kj_per_kgK: float = 4.18
    eta_heating: float = 0.80
    reaction_phase: Optional[str] = None
    reaction_heat_kj_per_mol_co2: float = 0.0
    reaction_heat_utilization_factor: float = 0.0
    co2_molar_mass_kg_per_mol: float = CO2_MOLAR_MASS_KG_PER_MOL
    reaction_heat_credit_kj: float = 0.0
    heat_loss_kj: float = 0.0
    hold_loss_kj_per_kg_h_per_deltaT100K: float = 22.0

    # Drying
    eta_drying: float = 0.80
    evaporated_water_kg: Optional[float] = 0.0
    initial_cake_moisture: Optional[float] = None
    final_product_moisture: Optional[float] = None
    lambda_vap_kj_per_kg: float = 2257.0
    drying_delta_t_K: float = 80.0

    # Gas circulation
    gas_flow_rate_L_per_h: Optional[float] = None
    gas_flow_rate_m3_per_s: float = 0.0
    gas_delta_p_pa: Optional[float] = None
    gas_tank_diameter_m: float = PICCINNO_TANK_DIAMETER_M
    gas_slurry_density_kg_per_m3: Optional[float] = None
    gas_efficiency: float = PICCINNO_GAS_EFFICIENCY
    chamber_control_kwh_per_m3_h: float = 0.0

    # Pressurization
    pressurization_p1_pa: float = 101325.0
    pressurization_p2_pa: float = 101325.0
    pressurization_temperature_K: float = 293.15
    compressor_efficiency: float = 0.70

    # Mixing and stirring
    mixing_power_number: Optional[float] = PICCINNO_MIXING_POWER_NUMBER
    mixture_density_kg_per_m3: Optional[float] = None
    impeller_speed_per_s: Optional[float] = PICCINNO_IMPELLER_SPEED_PER_S
    impeller_diameter_m: Optional[float] = PICCINNO_IMPELLER_DIAMETER_M
    stirring_efficiency: Optional[float] = PICCINNO_STIRRING_EFFICIENCY

    # Separation
    e_clarifier_kwh_per_kg_slurry: float = 0.0
    e_centrifuge_kwh_per_kg_slurry: float = 0.0
    e_filtration_kwh_per_kg_dry_feed: float = 0.0

    # Optional direct overrides
    heating_kwh_override: Optional[float] = None
    gas_circulation_kwh_override: Optional[float] = None
    pressurization_kwh_override: Optional[float] = None
    mixing_kwh_override: Optional[float] = None
    clarifier_kwh_override: Optional[float] = None
    centrifuge_kwh_override: Optional[float] = None
    filtration_kwh_override: Optional[float] = None
    drying_kwh_override: Optional[float] = None

    include: Dict[str, bool] = field(default_factory=dict)
    include_was_provided: bool = False

    def __post_init__(self) -> None:
        non_negative_values = {
            "liquid_to_solid_ratio": self.liquid_to_solid_ratio,
            "water_kg": self.water_kg,
            "water_loss_kg": self.water_loss_kg,
            "water_purge_kg": self.water_purge_kg,
            "wastewater_out_kg": self.wastewater_out_kg,
            "reactor_volume_m3": self.reactor_volume_m3,
            "active_slurry_volume_m3": self.active_slurry_volume_m3,
            "batch_loading_kg_per_m3": self.batch_loading_kg_per_m3,
            "t_reaction_h": self.t_reaction_h,
            "evaporated_water_kg": self.evaporated_water_kg,
            "drying_delta_t_K": self.drying_delta_t_K,
            "gas_flow_rate_L_per_h": self.gas_flow_rate_L_per_h,
            "gas_flow_rate_m3_per_s": self.gas_flow_rate_m3_per_s,
            "gas_delta_p_pa": self.gas_delta_p_pa,
            "gas_tank_diameter_m": self.gas_tank_diameter_m,
            "gas_slurry_density_kg_per_m3": self.gas_slurry_density_kg_per_m3,
            "chamber_control_kwh_per_m3_h": self.chamber_control_kwh_per_m3_h,
            "pressurization_p1_pa": self.pressurization_p1_pa,
            "pressurization_p2_pa": self.pressurization_p2_pa,
            "pressurization_temperature_K": self.pressurization_temperature_K,
            "mixing_power_number": self.mixing_power_number,
            "mixture_density_kg_per_m3": self.mixture_density_kg_per_m3,
            "impeller_speed_per_s": self.impeller_speed_per_s,
            "impeller_diameter_m": self.impeller_diameter_m,
            "reaction_heat_kj_per_mol_co2": self.reaction_heat_kj_per_mol_co2,
            "reaction_heat_credit_kj": self.reaction_heat_credit_kj,
            "co2_molar_mass_kg_per_mol": self.co2_molar_mass_kg_per_mol,
            "e_clarifier_kwh_per_kg_slurry": self.e_clarifier_kwh_per_kg_slurry,
            "e_centrifuge_kwh_per_kg_slurry": self.e_centrifuge_kwh_per_kg_slurry,
            "e_filtration_kwh_per_kg_dry_feed": self.e_filtration_kwh_per_kg_dry_feed,
            "heating_kwh_override": self.heating_kwh_override,
            "gas_circulation_kwh_override": self.gas_circulation_kwh_override,
            "pressurization_kwh_override": self.pressurization_kwh_override,
            "mixing_kwh_override": self.mixing_kwh_override,
            "clarifier_kwh_override": self.clarifier_kwh_override,
            "centrifuge_kwh_override": self.centrifuge_kwh_override,
            "filtration_kwh_override": self.filtration_kwh_override,
            "drying_kwh_override": self.drying_kwh_override,
        }
        for label, value in non_negative_values.items():
            if value is not None and value < 0:
                raise ValueError(f"{label} must be non-negative.")
        if not 0 <= self.reaction_heat_utilization_factor <= 1:
            raise ValueError("reaction_heat_utilization_factor must be between 0 and 1.")
        if not 0 <= self.water_recycle_ratio <= 1:
            raise ValueError("water_recycle_ratio must be between 0 and 1.")
        if not 0 <= self.co2_loss_fraction < 1:
            raise ValueError("co2_loss_fraction must be >= 0 and < 1.")
        if self.reactor_fill_fraction <= 0 or self.reactor_fill_fraction > 1:
            raise ValueError("reactor_fill_fraction must be > 0 and <= 1.")
        if self.water_density_kg_per_m3 <= 0 or self.solid_density_kg_per_m3 <= 0:
            raise ValueError("water and solid densities must be positive.")
        if self.co2_molar_mass_kg_per_mol <= 0:
            raise ValueError("co2_molar_mass_kg_per_mol must be positive.")
        if (
            self.reaction_phase is not None
            and self.reaction_phase not in REACTION_HEAT_LIBRARY_KJ_PER_MOL_CO2
        ):
            valid = ", ".join(sorted(REACTION_HEAT_LIBRARY_KJ_PER_MOL_CO2))
            raise ValueError(f"reaction_phase must be one of: {valid}.")
        if self.gas_tank_diameter_m <= 0:
            raise ValueError("gas_tank_diameter_m must be positive.")
        if (
            self.gas_slurry_density_kg_per_m3 is not None
            and self.gas_slurry_density_kg_per_m3 <= 0
        ):
            raise ValueError("gas_slurry_density_kg_per_m3 must be positive.")
        if (
            self.eta_heating <= 0
            or self.eta_drying <= 0
            or self.gas_efficiency <= 0
            or self.compressor_efficiency <= 0
        ):
            raise ValueError("Energy conversion efficiencies must be positive.")
        if self.stirring_efficiency is not None and self.stirring_efficiency <= 0:
            raise ValueError("stirring_efficiency must be positive.")
        for label, value in {
            "initial_cake_moisture": self.initial_cake_moisture,
            "final_product_moisture": self.final_product_moisture,
        }.items():
            if value is not None and not 0 <= value < 1:
                raise ValueError(f"{label} must be >= 0 and < 1.")
        if (
            self.initial_cake_moisture is not None
            and self.final_product_moisture is not None
            and self.final_product_moisture > self.initial_cake_moisture
        ):
            raise ValueError("final_product_moisture cannot exceed initial_cake_moisture.")


@dataclass
class GeneralCarbonationProcess:
    material: CarbonationMaterialSettings
    process: CarbonationProcessSettings = field(default_factory=CarbonationProcessSettings)
    route: CarbonationRouteSettings = field(default_factory=CarbonationRouteSettings)

    @staticmethod
    def get_route_defaults(route: str) -> Dict[str, Any]:
        if route == "lab_benchmark":
            return {
                "liquid_to_solid_ratio": 0.0,
                "gas_circulation": False,
                "pressurization": False,
                "mixing": False,
                "heating": False,
                "clarifier": False,
                "centrifuge": False,
                "filtration": False,
                "drying": False,
                "wastewater": False,
                "comment": "Project-specific laboratory benchmark route.",
            }
        if route not in CARBONATION_ROUTE_PRESETS:
            valid_routes = ["lab_benchmark", *CARBONATION_ROUTE_PRESETS.keys()]
            raise ValueError(
                f"Unknown carbonation_route '{route}'. Available routes: {valid_routes}"
            )
        return dict(CARBONATION_ROUTE_PRESETS[route])

    @staticmethod
    def captured_liquefied_co2_carbonation_kwh(
        co2_uptake_kg: float,
        mineralization_plant_kwh_per_kg_material: float = (
            CAPTURED_CO2_MINERALIZATION_PLANT_KWH_PER_KG
        ),
        co2_supply_kwh_per_kg_co2: float = CAPTURED_CO2_SUPPLY_KWH_PER_KG_CO2,
    ) -> float:
        if co2_uptake_kg < 0:
            raise ValueError("co2_uptake_kg must be non-negative.")
        if mineralization_plant_kwh_per_kg_material < 0:
            raise ValueError("mineralization_plant_kwh_per_kg_material must be non-negative.")
        if co2_supply_kwh_per_kg_co2 < 0:
            raise ValueError("co2_supply_kwh_per_kg_co2 must be non-negative.")
        return (
            mineralization_plant_kwh_per_kg_material
            + co2_supply_kwh_per_kg_co2 * co2_uptake_kg
        )

    def route_defaults(self) -> Dict[str, Any]:
        return self.get_route_defaults(self.route.carbonation_route)

    def include_step(self, key: str) -> bool:
        if key in self.process.include:
            return self.process.include[key]
        return bool(self.route_defaults().get(key, False))

    def include_any_step(self, *keys: str) -> bool:
        if any(key in self.process.include for key in keys):
            return any(self.process.include.get(key, False) for key in keys)
        return any(bool(self.route_defaults().get(key, False)) for key in keys)

    def effective_co2_uptake_kg(self) -> float:
        # Name retained for backward-compatible reports; no realization factor is applied.
        return self.material.co2_uptake_kg

    def product_mass_kg(self) -> float:
        product_mass = 1.0 + self.effective_co2_uptake_kg()
        if product_mass <= 0:
            raise ValueError("Calculated dry carbonated product mass must be positive.")
        return product_mass

    def liquid_to_solid_ratio(self) -> float:
        if self.process.liquid_to_solid_ratio is not None:
            return self.process.liquid_to_solid_ratio
        if self.process.water_kg is not None:
            return self.process.water_kg
        return self.route_defaults()["liquid_to_solid_ratio"]

    def water_charged_kg(self) -> float:
        return self.liquid_to_solid_ratio()

    def water_purge_kg(self) -> float:
        if self.process.water_purge_kg is not None:
            return self.process.water_purge_kg
        if self.process.wastewater_out_kg is not None:
            return self.process.wastewater_out_kg
        return self.water_unrecycled_kg()

    def initial_cake_water_kg(self) -> float:
        """Water retained with the separated solids before drying."""
        if self.process.initial_cake_moisture is not None:
            return self.product_mass_kg() * (
                self.process.initial_cake_moisture
                / (1.0 - self.process.initial_cake_moisture)
            )
        return self.final_product_water_kg() + (
            0.0
            if self.process.evaporated_water_kg is None
            else self.process.evaporated_water_kg
        )

    def final_product_water_kg(self) -> float:
        """Water leaving the system in the product at its specified moisture."""
        if self.process.final_product_moisture is None:
            return 0.0
        return self.product_mass_kg() * (
            self.process.final_product_moisture
            / (1.0 - self.process.final_product_moisture)
        )

    def filtrate_water_kg(self) -> float:
        """Charged water available as filtrate after cake-water retention."""
        filtrate = self.water_charged_kg() - self.initial_cake_water_kg()
        if filtrate < -1.0e-12:
            raise ValueError(
                "Initial cake water exceeds charged process water; check the "
                "liquid-to-solid ratio and cake-moisture specification."
            )
        return max(0.0, filtrate)

    def water_recycled_kg(self) -> float:
        """Recovered filtrate returned to the next steady-state batch."""
        return self.filtrate_water_kg() * self.process.water_recycle_ratio

    def water_unrecycled_kg(self) -> float:
        """Filtrate not returned to the next batch."""
        return self.filtrate_water_kg() - self.water_recycled_kg()

    def freshwater_makeup_kg(self) -> float:
        # At steady state, freshwater replaces wastewater, water leaving with
        # the wet cake (evaporation plus final product moisture), and any
        # separately reported process-water loss.
        return (
            self.wastewater_kg()
            + self.initial_cake_water_kg()
            + self.process.water_loss_kg
        )

    def wastewater_kg(self) -> float:
        if self.process.wastewater_out_kg is not None:
            return self.process.wastewater_out_kg
        return self.water_purge_kg()

    def co2_makeup_kg(self) -> float:
        """External gas replacing uptake and losses, excluding recycled headspace.

        The pressurized-batch screening boundary recovers the terminal
        headspace inventory for the next batch. Its recompression consumes
        electricity but is not a second external CO2 input.
        """
        return self.effective_co2_uptake_kg() / (1.0 - self.process.co2_loss_fraction)

    def co2_lost_kg(self) -> float:
        """Return supplied CO2 that is neither retained nor internally recovered."""
        return self.co2_makeup_kg() - self.effective_co2_uptake_kg()

    def active_slurry_volume_m3(self) -> float:
        if self.process.active_slurry_volume_m3 is not None:
            return self.process.active_slurry_volume_m3
        return self.process.reactor_volume_m3 * self.process.reactor_fill_fraction

    def headspace_volume_m3(self) -> float:
        return max(0.0, self.process.reactor_volume_m3 - self.active_slurry_volume_m3())

    def feed_batch_kg(self) -> float:
        if self.process.batch_loading_kg_per_m3 is not None:
            return (
                self.active_slurry_volume_m3()
                * self.process.batch_loading_kg_per_m3
            )
        denominator = (
            self.liquid_to_solid_ratio() / self.process.water_density_kg_per_m3
            + 1.0 / self.process.solid_density_kg_per_m3
        )
        if denominator <= 0:
            raise ValueError("Batch feed denominator must be positive.")
        return self.active_slurry_volume_m3() / denominator

    def slurry_mass_kg(self) -> float:
        return 1.0 + self.water_charged_kg()

    def mixture_density_kg_per_m3(self) -> float:
        if self.process.mixture_density_kg_per_m3 is not None:
            return self.process.mixture_density_kg_per_m3
        mixture_volume_m3_per_kg_feed = (
            self.water_charged_kg() / self.process.water_density_kg_per_m3
            + 1.0 / self.process.solid_density_kg_per_m3
        )
        if mixture_volume_m3_per_kg_feed <= 0:
            raise ValueError("Mixture volume must be positive.")
        return self.slurry_mass_kg() / mixture_volume_m3_per_kg_feed

    def gas_flow_rate_m3_per_s(self) -> float:
        if self.process.gas_flow_rate_L_per_h is not None:
            return self.process.gas_flow_rate_L_per_h / 1000.0 / 3600.0
        return self.process.gas_flow_rate_m3_per_s

    def gas_liquid_height_m(self) -> float:
        tank_area_m2 = pi * self.process.gas_tank_diameter_m ** 2 / 4.0
        return self.active_slurry_volume_m3() / tank_area_m2

    def gas_slurry_density_kg_per_m3(self) -> float:
        if self.process.gas_slurry_density_kg_per_m3 is not None:
            return self.process.gas_slurry_density_kg_per_m3
        return self.mixture_density_kg_per_m3()

    def gas_pressure_drop_pa(self) -> float:
        if self.process.gas_delta_p_pa is not None:
            return self.process.gas_delta_p_pa
        return (
            self.gas_slurry_density_kg_per_m3()
            * STANDARD_GRAVITY_M_PER_S2
            * self.gas_liquid_height_m()
        )

    def gas_circulation_kwh(self) -> float:
        if not self.include_any_step("co2_delivery", "gas_circulation"):
            return 0.0
        if self.process.gas_circulation_kwh_override is not None:
            return self.process.gas_circulation_kwh_override
        flow_m3_per_s = self.gas_flow_rate_m3_per_s()
        if flow_m3_per_s <= 0:
            if self.process.chamber_control_kwh_per_m3_h <= 0:
                return 0.0
            return (
                self.process.chamber_control_kwh_per_m3_h
                * self.active_slurry_volume_m3()
                * self.process.t_reaction_h
                / self.feed_batch_kg()
            )
        energy_j_batch = (
            flow_m3_per_s
            * self.gas_pressure_drop_pa()
            * self.process.t_reaction_h
            * 3600.0
            / self.process.gas_efficiency
        )
        return energy_j_batch * KWH_PER_J / self.feed_batch_kg()

    def pressurization_components_kwh(self) -> Dict[str, float]:
        """P3 electricity per kg dry feed, with non-overlapping gas duties.

        Retain the existing final-pressure equivalent for initial headspace
        charging. Add compression of cumulative reaction/loss make-up gas.
        Terminal headspace is fully recovered at inlet pressure and charged
        again each batch; no pressure-energy recovery is credited. This is a
        screening approximation, not a transient vessel-filling calculation.
        Both pressures are absolute; upstream gas production is separate.
        An explicit measured override replaces the complete P3 duty.
        """
        result = {"headspace": 0.0, "makeup": 0.0, "override": 0.0}
        if not self.include_any_step("compression", "pressurization"):
            return result
        if self.process.pressurization_kwh_override is not None:
            result["override"] = self.process.pressurization_kwh_override
            return result
        p1 = self.process.pressurization_p1_pa
        p2 = self.process.pressurization_p2_pa
        if p1 <= 0 or p2 <= 0 or self.process.pressurization_temperature_K <= 0:
            raise ValueError("Absolute compression pressures and temperature must be positive.")
        if p2 <= p1:
            return result
        work_factor = log(p2 / p1) * KWH_PER_J / self.process.compressor_efficiency
        result["headspace"] = p2 * self.headspace_volume_m3() / self.feed_batch_kg() * work_factor
        result["makeup"] = (
            self.co2_makeup_kg()
            / self.process.co2_molar_mass_kg_per_mol
            * GAS_CONSTANT_J_PER_MOL_K
            * self.process.pressurization_temperature_K
            * work_factor
        )
        return result

    def pressurization_kwh(self) -> float:
        return sum(self.pressurization_components_kwh().values())

    def sensible_heating_kj(self) -> float:
        delta_t = max(0.0, self.process.t_reaction_C - self.process.t0_C)
        if delta_t <= 0:
            return 0.0
        return delta_t * (
            self.process.cp_solid_kj_per_kgK
            + self.process.cp_water_kj_per_kgK * self.water_charged_kg()
        )

    def hold_loss_kj(self) -> float:
        delta_t = max(0.0, self.process.t_reaction_C - self.process.t0_C)
        if delta_t <= 0:
            return 0.0
        return (
            self.process.hold_loss_kj_per_kg_h_per_deltaT100K
            * self.slurry_mass_kg()
            * self.process.t_reaction_h
            * delta_t
            / 100.0
        )

    def resolved_reaction_heat_kj_per_mol_co2(self) -> float:
        if self.process.reaction_heat_kj_per_mol_co2 > 0:
            return self.process.reaction_heat_kj_per_mol_co2
        if self.process.reaction_phase is None:
            return 0.0
        return float(
            REACTION_HEAT_LIBRARY_KJ_PER_MOL_CO2[self.process.reaction_phase][
                "reaction_heat_kj_per_mol_co2"
            ]
        )

    def reaction_heat_source(self) -> str:
        if self.process.reaction_heat_kj_per_mol_co2 > 0:
            return "explicit"
        if self.process.reaction_phase is None:
            return "none"
        return self.process.reaction_phase

    def reaction_heat_credit_from_uptake_kj(self) -> float:
        if (
            self.resolved_reaction_heat_kj_per_mol_co2() <= 0
            or self.process.reaction_heat_utilization_factor <= 0
        ):
            return 0.0
        co2_mol = self.effective_co2_uptake_kg() / self.process.co2_molar_mass_kg_per_mol
        return (
            co2_mol
            * self.resolved_reaction_heat_kj_per_mol_co2()
            * self.process.reaction_heat_utilization_factor
        )

    def total_reaction_heat_credit_kj(self) -> float:
        return (
            self.process.reaction_heat_credit_kj
            + self.reaction_heat_credit_from_uptake_kj()
        )

    def net_heating_kj(self) -> float:
        sensible_after_credit = max(
            0.0,
            self.sensible_heating_kj() - self.total_reaction_heat_credit_kj(),
        )
        return sensible_after_credit + self.process.heat_loss_kj + self.hold_loss_kj()

    def heating_kwh(self) -> float:
        if not self.include_step("heating"):
            return 0.0
        if self.process.heating_kwh_override is not None:
            return self.process.heating_kwh_override
        if self.net_heating_kj() <= 0:
            return 0.0
        return self.net_heating_kj() * KWH_PER_KJ / self.process.eta_heating

    def mixing_kwh(self) -> float:
        if not self.include_step("mixing"):
            return 0.0
        if self.process.mixing_kwh_override is not None:
            return self.process.mixing_kwh_override
        if (
            self.process.mixing_power_number is None
            or self.process.impeller_speed_per_s is None
            or self.process.impeller_diameter_m is None
            or self.process.stirring_efficiency is None
        ):
            raise ValueError(
                "mixing requires mixing_power_number (Np), "
                "impeller_speed_per_s (N), impeller_diameter_m (d), "
                "and stirring_efficiency (eta_stir), or an explicit "
                "mixing_kwh_override."
            )
        energy_j_batch = (
            self.process.mixing_power_number
            * self.mixture_density_kg_per_m3()
            * self.process.impeller_speed_per_s ** 3
            * self.process.impeller_diameter_m ** 5
            * self.process.t_reaction_h
            * 3600.0
            / self.process.stirring_efficiency
        )
        return energy_j_batch * KWH_PER_J / self.feed_batch_kg()

    def separation_kwh(self) -> Dict[str, float]:
        slurry_mass = self.slurry_mass_kg()
        clarifier_kwh = (
            self.process.clarifier_kwh_override
            if self.process.clarifier_kwh_override is not None
            else self.process.e_clarifier_kwh_per_kg_slurry * slurry_mass
        )
        centrifuge_kwh = (
            self.process.centrifuge_kwh_override
            if self.process.centrifuge_kwh_override is not None
            else self.process.e_centrifuge_kwh_per_kg_slurry * slurry_mass
        )
        filtration_kwh = (
            self.process.filtration_kwh_override
            if self.process.filtration_kwh_override is not None
            else self.process.e_filtration_kwh_per_kg_dry_feed
        )
        return {
            "clarifier_kwh": clarifier_kwh if self.include_step("clarifier") else 0.0,
            "centrifuge_kwh": centrifuge_kwh if self.include_step("centrifuge") else 0.0,
            "filtration_kwh": filtration_kwh if self.include_step("filtration") else 0.0,
        }

    def evaporated_water_kg(self) -> float:
        if (
            self.process.initial_cake_moisture is not None
            and self.process.final_product_moisture is not None
        ):
            initial_water_per_dry = (
                self.process.initial_cake_moisture
                / (1.0 - self.process.initial_cake_moisture)
            )
            final_water_per_dry = (
                self.process.final_product_moisture
                / (1.0 - self.process.final_product_moisture)
            )
            return self.product_mass_kg() * max(
                0.0,
                initial_water_per_dry - final_water_per_dry,
            )
        return 0.0 if self.process.evaporated_water_kg is None else self.process.evaporated_water_kg

    def drying_kwh(self) -> float:
        if not self.include_step("drying"):
            return 0.0
        if self.process.drying_kwh_override is not None:
            return self.process.drying_kwh_override
        water_evap = self.evaporated_water_kg()
        return (
            water_evap
            * (
                self.process.lambda_vap_kj_per_kg
                + self.process.cp_water_kj_per_kgK * self.process.drying_delta_t_K
            )
            * KWH_PER_KJ
            / self.process.eta_drying
        )

    def water_source_comment(self) -> str:
        if self.process.water_kg is not None:
            return "explicit charged water from case builder"
        if self.process.liquid_to_solid_ratio is not None:
            return "explicit liquid-to-solid ratio"
        return f"{self.route.carbonation_route} route default"

    def inventory_per_kg_dry_input(self) -> Dict[str, float]:
        separation = self.separation_kwh()
        drying_kwh = self.drying_kwh()

        gas_circulation_kwh = self.gas_circulation_kwh()
        pressurization_kwh = self.pressurization_kwh()
        mixing_kwh = self.mixing_kwh()
        heating_kwh = self.heating_kwh()

        return {
            "dry_input_kg": 1.0,
            "product_mass_kg": self.product_mass_kg(),
            "co2_uptake_original_kg": self.material.co2_uptake_kg,
            "co2_uptake_effective_kg": self.effective_co2_uptake_kg(),
            "co2_makeup_kg": self.co2_makeup_kg(),
            "co2_lost_kg": self.co2_lost_kg(),
            "co2_loss_fraction": self.process.co2_loss_fraction,
            "water_charged_kg": self.water_charged_kg(),
            "initial_cake_water_kg": self.initial_cake_water_kg(),
            "final_product_water_kg": self.final_product_water_kg(),
            "filtrate_water_kg": self.filtrate_water_kg(),
            "water_recycled_kg": self.water_recycled_kg(),
            "water_unrecycled_kg": self.water_unrecycled_kg(),
            "freshwater_makeup_kg": self.freshwater_makeup_kg(),
            "water_input_kg": self.freshwater_makeup_kg(),
            "water_recycle_ratio": self.process.water_recycle_ratio,
            "water_loss_kg": self.process.water_loss_kg,
            "water_purge_kg": self.water_purge_kg(),
            "wastewater_kg": self.wastewater_kg(),
            "water_loop_residual_kg": (
                self.water_charged_kg()
                - self.water_recycled_kg()
                - self.wastewater_kg()
                - self.evaporated_water_kg()
                - self.final_product_water_kg()
            ),
            "external_water_residual_kg": (
                self.freshwater_makeup_kg()
                - self.wastewater_kg()
                - self.evaporated_water_kg()
                - self.final_product_water_kg()
                - self.process.water_loss_kg
            ),
            "liquid_to_solid_ratio": self.liquid_to_solid_ratio(),
            "slurry_mass_kg": self.slurry_mass_kg(),
            "mixture_density_kg_per_m3": self.mixture_density_kg_per_m3(),
            "feed_batch_kg": self.feed_batch_kg(),
            "batch_loading_kg_per_m3": (
                self.process.batch_loading_kg_per_m3 or 0.0
            ),
            "active_slurry_volume_m3": self.active_slurry_volume_m3(),
            "headspace_volume_m3": self.headspace_volume_m3(),
            "gas_liquid_height_m": self.gas_liquid_height_m(),
            "gas_slurry_density_kg_per_m3": self.gas_slurry_density_kg_per_m3(),
            "gas_pressure_drop_pa": self.gas_pressure_drop_pa(),
            "gas_efficiency": self.process.gas_efficiency,
            "chamber_control_kwh_per_m3_h": (
                self.process.chamber_control_kwh_per_m3_h
            ),
            "gas_circulation_kwh": gas_circulation_kwh,
            "gas_handling_kwh": gas_circulation_kwh,
            "pressurization_kwh": pressurization_kwh,
            "pressurization_headspace_kwh": self.pressurization_components_kwh()["headspace"],
            "pressurization_makeup_kwh": self.pressurization_components_kwh()["makeup"],
            "pressurization_override_kwh": self.pressurization_components_kwh()["override"],
            "compression_kwh": pressurization_kwh,
            "mixing_kwh": mixing_kwh,
            "sensible_heating_kj": self.sensible_heating_kj(),
            "hold_loss_kj": self.hold_loss_kj(),
            "reaction_heat_credit_manual_kj": self.process.reaction_heat_credit_kj,
            "reaction_heat_credit_from_uptake_kj": (
                self.reaction_heat_credit_from_uptake_kj()
            ),
            "reaction_heat_credit_kj": self.total_reaction_heat_credit_kj(),
            "reaction_phase": self.process.reaction_phase or "",
            "reaction_heat_source": self.reaction_heat_source(),
            "reaction_heat_input_kj_per_mol_co2": (
                self.process.reaction_heat_kj_per_mol_co2
            ),
            "reaction_heat_kj_per_mol_co2": (
                self.resolved_reaction_heat_kj_per_mol_co2()
            ),
            "reaction_heat_utilization_factor": (
                self.process.reaction_heat_utilization_factor
            ),
            "co2_molar_mass_kg_per_mol": self.process.co2_molar_mass_kg_per_mol,
            "net_heating_kj": self.net_heating_kj(),
            "heating_kwh": heating_kwh,
            "drying_kwh": drying_kwh,
            "evaporated_water_kg": self.evaporated_water_kg(),
            **separation,
        }

    def inventory_per_kg_product(self) -> Dict[str, float]:
        inv = self.inventory_per_kg_dry_input()
        product_mass = inv["product_mass_kg"]
        normalized = {
            f"{key}_per_kg_product": value / product_mass
            for key, value in inv.items()
            if key != "product_mass_kg"
        }
        normalized["product_mass_kg_per_internal_basis"] = product_mass
        return normalized

    def full_report(self) -> Dict[str, Dict[str, float]]:
        inv = self.inventory_per_kg_dry_input()
        return {
            "route": {
                "carbonation_route": self.route.carbonation_route,
            },
            "mass_balance": {
                "dry_input_kg": inv["dry_input_kg"],
                "co2_uptake_effective_kg": inv["co2_uptake_effective_kg"],
                "product_mass_kg": inv["product_mass_kg"],
            },
            "water": {
                "water_charged_kg": inv["water_charged_kg"],
                "freshwater_makeup_kg": inv["freshwater_makeup_kg"],
                "water_recycle_ratio": inv["water_recycle_ratio"],
                "filtrate_water_kg": inv["filtrate_water_kg"],
                "water_recycled_kg": inv["water_recycled_kg"],
                "initial_cake_water_kg": inv["initial_cake_water_kg"],
                "evaporated_water_kg": inv["evaporated_water_kg"],
                "final_product_water_kg": inv["final_product_water_kg"],
                "water_loss_kg": inv["water_loss_kg"],
                "water_purge_kg": inv["water_purge_kg"],
                "wastewater_kg": inv["wastewater_kg"],
                "water_loop_residual_kg": inv["water_loop_residual_kg"],
                "external_water_residual_kg": inv["external_water_residual_kg"],
            },
            "co2": {
                "co2_makeup_kg": inv["co2_makeup_kg"],
                "co2_uptake_effective_kg": inv["co2_uptake_effective_kg"],
                "co2_loss_fraction": inv["co2_loss_fraction"],
            },
            "unit_operations": {
                "gas_circulation_kwh": inv["gas_circulation_kwh"],
                "pressurization_kwh": inv["pressurization_kwh"],
                "mixing_kwh": inv["mixing_kwh"],
                "sensible_heating_kj": inv["sensible_heating_kj"],
                "hold_loss_kj": inv["hold_loss_kj"],
                "reaction_phase": inv["reaction_phase"],
                "reaction_heat_source": inv["reaction_heat_source"],
                "reaction_heat_kj_per_mol_co2": inv["reaction_heat_kj_per_mol_co2"],
                "reaction_heat_credit_kj": inv["reaction_heat_credit_kj"],
                "net_heating_kj": inv["net_heating_kj"],
                "heating_kwh": inv["heating_kwh"],
                "clarifier_kwh": inv["clarifier_kwh"],
                "centrifuge_kwh": inv["centrifuge_kwh"],
                "filtration_kwh": inv["filtration_kwh"],
                "drying_kwh": inv["drying_kwh"],
            },
            "inventory_per_kg_product": self.inventory_per_kg_product(),
        }
