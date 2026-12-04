"""Check release integrity and local runtime sources without downloading data."""
import argparse
import hashlib
import importlib
import json
from pathlib import Path
import sys


def digest(path):
    result=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):
            result.update(block)
    return result.hexdigest()


def case_output_path(name):
    """Country runs and runtime caches are not part of the reusable generator."""
    parts=name.replace('\\','/').split('/')
    if len(parts)<2:
        return False
    top=parts[0].lower()
    return (top in {'examples','data','data_all','model_inputs'}
            or top.startswith(('outputs','sve_','data_')))


def check(root, dependencies=True):
    root=Path(root).resolve()
    sys.path.insert(0,str(root))
    manifest=json.loads((root/'PACKAGE_MANIFEST.json').read_text(encoding='utf-8'))
    for name,record in manifest['files'].items():
        if case_output_path(name):
            raise ValueError('Generated country outputs were included in the release: '+name)
        path=root/name
        if name=='power/hydro/precomputed/runoff_shapes_2020.npz':
            from preparation_assets import validate_hydro_profiles
            validate_hydro_profiles(path)
        if path.is_file():
            from preparation_assets import check_lfs_pointer
            check_lfs_pointer(path)
        if not path.resolve().is_relative_to(root) or not path.is_file() or digest(path)!=record['sha256']:
            raise ValueError('Missing or modified release file: '+name)
    for name in ['data_preparation_config.json','h2res_gui_config.json','.env','.cdsapirc']:
        if (root/name).exists():
            print('Local user settings found (not part of the released file inventory): '+name)
    from model_input_bundle import OTHER_WORKBOOKS, TECH_WORKBOOKS
    from preparation_options import bundled_model_reference
    reference=bundled_model_reference(root)
    required=set(TECH_WORKBOOKS) | set(OTHER_WORKBOOKS) | {'generators.csv','electricity_demand.csv','renewable_availability.csv','hydro_inflows.csv'}
    reference_files = 0
    for path in sorted(root.glob('model_reference_*')):
        ref=json.loads((path/'manifest.json').read_text(encoding='utf-8'))
        missing=required-set(ref['files'])
        if missing:
            raise ValueError(f'{path.name} reference inventory lacks {sorted(missing)}')
        for name,record in ref['files'].items():
            if digest(path/'data'/name)!=record['sha256']:
                raise ValueError(f'{path.name} has a modified reference file: {name}')
        if path == reference:
            reference_files = len(ref['files'])
    if not reference_files:
        raise ValueError('Packaged default model reference is missing')
    modules=['generate_all_sector_inputs','h2res_input_gui','model_input_bundle','model_variants',
             'refactored_input_export','refactored_input_checks','refactored_case_loader','preparation_assets','openmeteo_quota',
             'power_input_links','power_asset_inventory','native_input_checks','regional_network_inputs','policy_input_links',
             'industry.complex_regional_inputs',
             'industry.generate_complex_industry_inputs','industry.facility_sources',
             'industry.regional_allocation','heating.paper_calculator','heating.paper_weather',
             'transport.script.osm_infrastructure','transport.script.activity_units',
             'transport.script.rail_fleet','transport.script.marine_inputs']
    modules += ['power.demand.generate_electricity_demand_standalone','power.demand.sector_profiles']
    for name in modules:
        module=importlib.import_module(name)
        if not Path(module.__file__).resolve().is_relative_to(root):
            raise ValueError('Module loaded from outside this package: '+name)
    if dependencies:
        from preparation_dependencies import missing_dependencies,selected_dependencies
        missing=missing_dependencies(selected_dependencies(['power','industry','transport','heating']))
        if missing:
            raise ValueError('Missing preparation packages: '+', '.join(item['package'] for item in missing))
    from power.demand.sector_profiles import library
    household, branches, profile_manifest = library(root/'power/demand/profile_library')
    if household.empty or branches.empty or len(profile_manifest['files']) != 2:
        raise ValueError('The regional-electricity representative-profile library is incomplete')
    return dict(ready=True,release_files=len(manifest['files']),reference_files=reference_files,
                default_reference=reference.name,
                local_modules=len(modules),all_sector_dependencies_checked=dependencies,
                electricity_profile_library_verified=True,
                generated_country_outputs_included=False,model_executed=False,data_downloaded=False)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1])
    parser.add_argument('--skip-dependencies',action='store_true')
    args=parser.parse_args()
    print(json.dumps(check(args.root,not args.skip_dependencies),indent=2))
