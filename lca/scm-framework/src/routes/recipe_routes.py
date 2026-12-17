from functools import wraps

from flask import jsonify, request
from src.recipes import background, examples, service
from src.recipes.calculation import calculate_scm_lca
from src.recipes.durability import DURABILITY_PROPERTIES
from src.recipes.electricity_scenarios import SCENARIOS
from src.recipes.performance import PERFORMANCE_PROPERTIES
from src.recipes.settings import recipe_input_defaults
from src.recipes.supporting_data.mixing import FOAM_ELECTRICITY_KWH, FOAM_MACHINE_UNIT


def recipe_endpoint(fn):
    @wraps(fn)
    def run(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except background.BackgroundUnavailable as exc:
            return jsonify(ok=False, error=str(exc)), 503
        except (ValueError, OverflowError) as exc:
            return jsonify(ok=False, error=str(exc)), 422
    return run


def body():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        raise ValueError('A JSON object is required')
    return payload


def register_recipe_routes(bp):
    @bp.get('/paper-examples')
    @bp.get('/paper-examples/<code>.json')
    def paper_examples(code=None):
        try:
            data = examples.library(code)
        except examples.ExamplesUnavailable:
            return jsonify(ok=False, error='The paper examples are unavailable for this local database.'), 503
        if data is None:
            return jsonify(ok=False, error='Paper example not found.'), 404
        if code is None:
            return jsonify(ok=True, **data)
        response = jsonify(data)
        response.headers['Content-Disposition'] = f'attachment; filename="{code}.json"'
        return response

    @bp.get('/lca-schema')
    @recipe_endpoint
    def lca_schema():
        try:
            return jsonify(background_available=True, **background.lca_catalogue())
        except background.BackgroundUnavailable as exc:
            # Scenario labels are model inputs. No providers or factors are
            # resolved when the local database is absent.
            return jsonify(background_available=False, reason=str(exc),
                           energy_scenarios=[dict(code=k, label=v['label']) for k, v in SCENARIOS.items()],
                           transport=[], wastewater=[], defaults={})

    @bp.post('/lca/calculate')
    @recipe_endpoint
    def lca_calculate():
        result = calculate_scm_lca(body())
        return jsonify(result), 200 if result['ok'] else 422

    @bp.get('/scm-history')
    @recipe_endpoint
    def scm_history():
        return jsonify(service.scm_history())

    @bp.post('/scm-items/from-project/<int:project_id>')
    @recipe_endpoint
    def scm_item_from_project(project_id):
        return jsonify(service.create_material_from_project(project_id, body())), 201

    @bp.get('/recipe-schema')
    @recipe_endpoint
    def recipe_schema():
        try:
            catalogue = background.catalogue()
            lca = background.lca_catalogue()
            providers = dict(**catalogue, background_available=True,
                preparation=background.preparation_status(), background_fingerprint=background.fingerprint(),
                concrete_references=background.concrete_references(),
                freight=lca['transport'], default_freight_code=lca['defaults']['transport_code'])
        except background.BackgroundUnavailable as exc:
            # Saved results and test data are readable independently of the
            # optional catalogue. Calculation endpoints still require it.
            providers = dict(background_available=False, reason=str(exc),
                providers={}, cements=[], preparation=dict(available=False),
                concrete_references=[], freight=[], default_freight_code=None)
        return jsonify(**providers,
            durability_properties=DURABILITY_PROPERTIES,
            performance_properties=PERFORMANCE_PROPERTIES,
            **recipe_input_defaults(),
            foam_inventory=dict(electricity_kwh=FOAM_ELECTRICITY_KWH, machine_unit=FOAM_MACHINE_UNIT),
            boundary='GWP100 screening only. Saved SCM and/or directly selected kilogram-based ecoinvent markets enter the recipe. Recipe owns SCM delivery, counted once; other ingredient delivery, unlisted admixtures, curing/use stage and end of life excluded.',
            performance='Matched compressive strength gives an age-specific GWP index. The paper index uses 28 days. '
                        'Compare only the same specimen class, age and test conditions.')

    @bp.get('/recipe-materials')
    @recipe_endpoint
    def recipe_materials():
        return jsonify(items=background.search_recipe_materials(request.args.get('q', '')))

    @bp.get('/scm-items')
    @recipe_endpoint
    def scm_items():
        return jsonify(items=service.list_materials())

    @bp.post('/scm-items')
    @recipe_endpoint
    def scm_item_create():
        return jsonify(service.create_material(body())), 201

    @bp.get('/scm-items/<item_id>')
    @recipe_endpoint
    def scm_item_get(item_id):
        record = service.get_material(item_id)
        return (jsonify(record), 200) if record else (jsonify(ok=False, error='SCM item not found'), 404)

    @bp.post('/recipes/calculate')
    @recipe_endpoint
    def recipe_calculate():
        return jsonify(service.calculate(body()))

    @bp.get('/recipes')
    @recipe_endpoint
    def recipes_list():
        return jsonify(items=service.list_recipes())

    @bp.post('/recipes/compare')
    @recipe_endpoint
    def recipe_compare():
        request_data = body()
        if set(request_data) != {'reference_id', 'alternative_id'}:
            raise ValueError('Select a reference and an alternative saved mix.')
        comparison = service.compare_saved_recipes(**request_data)
        if comparison is None:
            return jsonify(ok=False, error='Saved mix not found. Refresh the list and try again.'), 404
        note = examples.reported_note(**request_data)
        if note:
            comparison['reported_note'] = note
        return jsonify(comparison)

    @bp.post('/recipes')
    @recipe_endpoint
    def recipe_create():
        return jsonify(service.create_recipe(body())), 201

    @bp.get('/recipes/<recipe_id>')
    @recipe_endpoint
    def recipe_get(recipe_id):
        record = service.get_recipe(recipe_id)
        return (jsonify(record), 200) if record else (jsonify(ok=False, error='Recipe not found'), 404)
