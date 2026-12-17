"""Carbon ledgers use synthetic backgrounds, without changing physical cases."""
import copy
import math
import unittest

from boundary_helpers import boundary_material, current_settings, synthetic_background
from src.calculation import run_calculation
from src.recipes import calculation as calc
from src.recipes.carbon_accounting import (
    C0_ONCE, LEGACY, NO_CREDIT, SOURCE_ONCE, SOURCE_CREDIT_FLOW,
    CARBON_ACCOUNTING_VERSION, carbon_rows, normalize_carbon_accounting, uses_source_credit,
)


def policy(mode):
    config = dict(mode=mode)
    if mode in (C0_ONCE, SOURCE_ONCE):
        config.update(credit_owner='this_route', counterfactual='source_release_without_capture')
    if mode == SOURCE_ONCE:
        config.update(source_product_accounting='reference_emissions_unchanged', supply_credit='not_included')
    return config


def process(name, order, **parameters):
    return dict(process_name=name, process_order=order, parameters=[
        dict(parameter_code=key, value=value) for key, value in parameters.items()])


def route(mode, fu=1):
    return dict(material=boundary_material(), functional_unit_kg=fu,
                lca_settings=current_settings(co2_source='C0', carbon_accounting=policy(mode)),
                processes=[process('Carbonation', 1, carbonation_model='general_operating_v2',
                    co2_uptake_kg=.1, t_reaction_h=2,
                    condition_inputs=dict(water_mode='dry', gas_mode='none'))])


class CarbonAccountingTests(unittest.TestCase):
    def test_explicit_c0_requires_source_owner_and_counterfactual(self):
        self.assertEqual(normalize_carbon_accounting({}), policy(LEGACY))
        for source in ('C1', 'C2'):
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, 'requires CO2 source C0'):
                normalize_carbon_accounting(dict(co2_source=source, carbon_accounting=policy(C0_ONCE)))
        for key in ('credit_owner', 'counterfactual'):
            invalid = policy(C0_ONCE)
            del invalid[key]
            with self.subTest(key=key), self.assertRaises(ValueError):
                normalize_carbon_accounting(dict(co2_source='C0', carbon_accounting=invalid))
        with self.assertRaises(ValueError):
            normalize_carbon_accounting(dict(carbon_accounting=dict(mode=NO_CREDIT, credit_owner='this_route')))

    def test_mass_balance_and_release_alias_cannot_add_a_second_term(self):
        flows = dict(co2_makeup_kg=.2, co2_stored_kg=.18, co2_emitted_kg=.02,
                     co2_makeup_loss_kg=.02)
        c0 = carbon_rows(flows, policy(C0_ONCE))
        self.assertEqual({row['flow'] for row in c0}, {'co2_emitted_kg', SOURCE_CREDIT_FLOW})
        self.assertAlmostEqual(math.fsum(row['gwp'] for row in c0), -.18)
        self.assertAlmostEqual(math.fsum(row['gwp'] for row in carbon_rows(flows, policy(NO_CREDIT))), .02)
        self.assertAlmostEqual(math.fsum(row['gwp'] for row in carbon_rows(flows, policy(LEGACY))), -.16)
        self.assertEqual(carbon_rows(flows, policy(SOURCE_ONCE)), c0)
        for mode in (C0_ONCE, SOURCE_ONCE, NO_CREDIT):
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, 'fresh CO2 = retained'):
                carbon_rows(dict(flows, co2_makeup_kg=.3), policy(mode))
        for value in (float('nan'), float('inf'), -1, True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                carbon_rows(dict(flows, co2_emitted_kg=value), policy(C0_ONCE))

    def test_three_modes_keep_physics_and_supply_and_reconcile_credits(self):
        with synthetic_background():
            results = {mode: calc.characterize_scm(route(mode)) for mode in (LEGACY, NO_CREDIT, C0_ONCE)}
            implicit = route(LEGACY)
            del implicit['lca_settings']['carbon_accounting']
            missing = calc.characterize_scm(implicit)
        self.assertEqual(missing['gwp_kg_co2e_kg'], results[LEGACY]['gwp_kg_co2e_kg'])
        self.assertNotIn('carbon_accounting', implicit['lca_settings'])
        physical = results[C0_ONCE]['foreground']['summary']['totals']
        for mode, result in results.items():
            self.assertEqual(result['foreground']['summary']['totals'], physical)
            self.assertEqual(result['co2_supply_factor'], results[LEGACY]['co2_supply_factor'])
            self.assertEqual(result['pathway']['lca_settings']['carbon_accounting'], policy(mode))
            self.assertAlmostEqual(result['gwp_kg_co2e_kg'],
                result['before_source_credit_gwp_kg_co2e_kg']
                + result['source_avoided_credit_gwp_kg_co2e_kg']
                + result['legacy_retention_credit_gwp_kg_co2e_kg'])
        base = results[NO_CREDIT]['gwp_kg_co2e_kg']
        self.assertAlmostEqual(results[C0_ONCE]['gwp_kg_co2e_kg'], base - physical['co2_makeup_kg'])
        self.assertAlmostEqual(results[LEGACY]['gwp_kg_co2e_kg'], base - physical['co2_stored_kg'])
        self.assertAlmostEqual(results[C0_ONCE]['gwp_kg_co2e_kg'] - results[LEGACY]['gwp_kg_co2e_kg'],
                               -physical['co2_emitted_kg'])

    def test_thermal_feedstock_emission_is_positive_without_capture_credit(self):
        thermal = process('Thermal activation', 1, activation_temperature_C=550, holding_time_h=1,
                          tga_intervals_table=[dict(name='feedstock carbonate loss', start_C=400,
                              end_C=550, loss_fraction=.05, h2o_share=0, co2_share=1)])
        with synthetic_background():
            for mode in (LEGACY, NO_CREDIT, C0_ONCE, SOURCE_ONCE):
                payload = route(mode)
                payload['processes'] = [thermal]
                standalone = calc.characterize_scm(payload)
                self.assertGreater(standalone['physical_co2_released_kg'], 0)
                self.assertEqual(standalone['source_avoided_credit_gwp_kg_co2e_kg'], 0)
                self.assertEqual(standalone['physical_co2_makeup_kg'], 0)
                self.assertGreater(standalone['gwp_kg_co2e_kg'], 0)
                carbonation = route(mode)['processes'][0]
                carbonation['process_order'] = 2
                payload['processes'] = [thermal, carbonation]
                combined = calc.characterize_scm(payload)
                thermal_rows = combined['process_contributions'][0]['contributions']
                self.assertGreater(next(row['gwp'] for row in thermal_rows if row['flow'] == 'co2_emitted_kg'), 0)
                self.assertEqual(sum(row['gwp'] for row in thermal_rows if row['flow'] == SOURCE_CREDIT_FLOW), 0)
                if uses_source_credit(policy(mode)):
                    terms = combined['lcia_recording']['carbon_accounting_terms']
                    self.assertEqual(len(terms), 1)
                    self.assertEqual(terms[0]['source_exchange_id'], 'op-2:co2_makeup_kg')

    def test_credit_is_separate_and_physically_unmodified_in_recording(self):
        payload = route(C0_ONCE, fu=4)
        raw = run_calculation(payload).records
        with synthetic_background():
            actual = calc.calculate_scm_lca(payload)
        self.assertEqual(actual['records']['A'], raw['A'])
        self.assertEqual(actual['records']['B'], raw['B'])
        self.assertEqual(actual['records']['C']['exchanges'], raw['C']['exchanges'])
        resolution = actual['records']['C']['lcia_resolution']
        terms = resolution['carbon_accounting_terms']
        self.assertEqual(len(terms), 1)
        self.assertEqual(terms[0]['sign'], -1)
        self.assertEqual(terms[0]['credit_owner'], 'this_route')
        self.assertEqual(terms[0]['counterfactual'], 'source_release_without_capture')
        self.assertAlmostEqual(terms[0]['quantity'], actual['lca']['physical_co2_makeup_kg'] / 4)
        for rows, key in ((resolution['exchanges'], 'flow_key'), (resolution['provider_links'], 'flow_key')):
            self.assertNotIn(SOURCE_CREDIT_FLOW, {row[key] for row in rows})
        self.assertNotIn('co2_stored_kg', {row['flow_key'] for row in resolution['provider_links']})
        self.assertEqual(resolution['physical_co2_functional_unit_kg'], 1)

    def test_requested_fu_and_allocation_do_not_rescale_the_credit_twice(self):
        payload = route(C0_ONCE, fu=4)
        payload['processes'].append(process('Grinding', 2, F80_um=1000, P80_um=200,
            Wi_value=10, yield_fraction=.8, coproduct_fraction=1, allocation_method='mass'))
        original = copy.deepcopy(payload)
        with synthetic_background():
            snapshot = calc.characterize_scm(payload)
            result = calc.calculate_scm_lca(payload)
        self.assertEqual(payload, original)
        self.assertEqual(snapshot['physical_co2_functional_unit_kg'], 1)
        self.assertEqual(result['lca']['physical_co2_functional_unit_kg'], 4)
        for field in ('physical_co2_makeup_kg', 'physical_co2_released_kg', 'physical_co2_retained_kg'):
            self.assertAlmostEqual(result['lca'][field], snapshot[field] * 4)
        allocated_makeup = result['summary']['allocated_totals']['co2_makeup_kg']
        self.assertGreater(result['lca']['physical_co2_makeup_kg'], allocated_makeup)
        self.assertAlmostEqual(result['lca']['source_avoided_credit_gwp_kg_co2e_kg'] * 4, -allocated_makeup)
        self.assertAlmostEqual(result['lca']['gwp_kg_co2e'], snapshot['gwp_kg_co2e_kg'] * 4)
        self.assertAlmostEqual(sum(row['gwp'] for row in result['lca']['process_contributions']),
                               result['lca']['gwp_kg_co2e_kg'])

    def test_generic_source_credit_requires_all_four_declarations(self):
        expected = policy(SOURCE_ONCE)
        for source in ('C0', 'C1', 'C2'):
            settings = dict(co2_source=source, carbon_accounting=expected)
            self.assertEqual(normalize_carbon_accounting(settings), expected)
        for field in ('credit_owner', 'counterfactual', 'source_product_accounting', 'supply_credit'):
            for action in ('missing', 'contradictory'):
                config = copy.deepcopy(expected)
                if action == 'missing':
                    config.pop(field)
                else:
                    config[field] = 'already_included' if field == 'supply_credit' else 'unsupported'
                with self.subTest(field=field, action=action), self.assertRaises(ValueError):
                    normalize_carbon_accounting(dict(co2_source='C1', carbon_accounting=config))
        with self.assertRaisesRegex(ValueError, 'requires CO2 source C0, C1 or C2'):
            normalize_carbon_accounting(dict(co2_source='DAC', carbon_accounting=expected))

    def test_generic_formula_is_identical_across_sources_without_changing_supplies(self):
        with synthetic_background():
            for source in ('C0', 'C1', 'C2'):
                generic = route(SOURCE_ONCE, fu=3)
                generic['lca_settings']['co2_source'] = source
                no_credit = copy.deepcopy(generic)
                no_credit['lca_settings']['carbon_accounting'] = policy(NO_CREDIT)
                actual = calc.calculate_scm_lca(generic)
                baseline = calc.calculate_scm_lca(no_credit)
                with self.subTest(source=source):
                    self.assertTrue(actual['ok'], actual.get('errors'))
                    self.assertEqual(actual['summary']['totals'], baseline['summary']['totals'])
                    ledger = actual['lca']
                    self.assertEqual(ledger['co2_source'], source)
                    self.assertEqual(ledger['co2_source_inventory'], baseline['lca']['co2_source_inventory'])
                    self.assertEqual(ledger['co2_supply_factor'], baseline['lca']['co2_supply_factor'])
                    self.assertEqual(ledger['carbon_accounting_version'], 'carbon-accounting-v2')
                    makeup = ledger['physical_co2_makeup_kg'] / 3
                    self.assertAlmostEqual(ledger['source_avoided_credit_gwp_kg_co2e_kg'], -makeup)
                    self.assertEqual(ledger['legacy_retention_credit_gwp_kg_co2e_kg'], 0)
                    self.assertAlmostEqual(ledger['gwp_kg_co2e_kg'], baseline['lca']['gwp_kg_co2e_kg'] - makeup)
                    self.assertAlmostEqual(ledger['gwp_kg_co2e'], ledger['gwp_kg_co2e_kg'] * 3)
                    self.assertAlmostEqual(sum(row['gwp'] for row in ledger['contributions']), ledger['gwp_kg_co2e_kg'])
                    self.assertNotIn('co2_stored_kg', {row['flow'] for row in ledger['contributions']})
                    terms = actual['records']['C']['lcia_resolution']['carbon_accounting_terms']
                    self.assertEqual(len(terms), 1)
                    self.assertEqual(terms[0]['co2_source'], source)
                    self.assertEqual(terms[0]['carbon_accounting'], policy(SOURCE_ONCE))
                    self.assertEqual(terms[0]['carbon_accounting_version'], CARBON_ACCOUNTING_VERSION)
                    self.assertAlmostEqual(terms[0]['quantity'], makeup)
                    assumption = next(note for note in ledger['assumptions'] if 'Common industrial point-source' in note)
                    self.assertIn(f'({source})', assumption)
                    for wording in ('reference-emission account', 'supply inventory contains no',
                                    'this route receives', 'not verified market avoided emissions'):
                        self.assertIn(wording, assumption)

    def test_generic_c0_preserves_the_historical_c0_value_without_relabelling_inputs(self):
        historical = route(C0_ONCE)
        original = copy.deepcopy(historical)
        with synthetic_background():
            historical_result = calc.characterize_scm(historical)
            generic_result = calc.characterize_scm(route(SOURCE_ONCE))
        self.assertEqual(historical, original)
        self.assertEqual(historical_result['carbon_accounting'], policy(C0_ONCE))
        self.assertEqual(generic_result['carbon_accounting'], policy(SOURCE_ONCE))
        self.assertEqual(historical_result['gwp_kg_co2e_kg'], generic_result['gwp_kg_co2e_kg'])
        self.assertEqual(historical_result['foreground']['summary']['totals'],
                         generic_result['foreground']['summary']['totals'])
        self.assertEqual(historical_result['co2_source_inventory'], generic_result['co2_source_inventory'])

    def test_generic_declaration_survives_foreground_export_without_claiming_lcia(self):
        from src.calculation.recording import export_record_json
        import json
        payload = route(SOURCE_ONCE)
        payload['lca_settings']['co2_source'] = 'C2'
        record = run_calculation(payload).records
        exported = json.loads(export_record_json(record))
        self.assertEqual(exported['route']['lca_settings']['co2_source'], 'C2')
        self.assertEqual(exported['C']['carbon_accounting'], policy(SOURCE_ONCE))
        self.assertEqual(exported['C']['carbon_accounting_version'], CARBON_ACCOUNTING_VERSION)
        self.assertEqual(exported['C']['carbon_accounting_status'], 'declared_not_characterized')
        self.assertNotIn('carbon_accounting_terms', exported['C'])
        self.assertNotIn(SOURCE_CREDIT_FLOW, {row['flow_key'] for row in exported['C']['exchanges']})


if __name__ == '__main__':
    unittest.main()
