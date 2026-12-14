"""Verify controlled drafts from revision-bound, explicitly labeled fictional exports."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

from kuma_native.gps_contract import gps_document_sha256
from kuma_native.long_training import file_hash
from tools.benchmark_kuma_identity_selection import checked_formulations
from tools.benchmark_kuma_identity_adaptation import GROUP
from tools.benchmark_kuma_ppu_asset_location import request_for
from tools.train_gps_workflow_writer import Case
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_ppu_identity_binding import compare


FAMILIES = ('conferência de cartões de cor', 'inventário de muflas', 'restauro de bandejas fotográficas',
            'triagem de suportes de aquarela', 'inspeção de armários deslizantes', 'organização de bobinas de papel')
FIELDS = {'asset': ('Equipamento', 'o equipamento'), 'location': ('Local de execução', 'o local de execução')}
STAMP = '2026-12-13T20:16:00Z'


def draft_from_exports(et, ppu, request, registry):
    comparison = compare(et, ppu, request, registry=registry)
    if comparison.get('reason'):
        return comparison
    fields = comparison['conflicts']
    if not fields:
        return {'status': 'review' if comparison['status'] != 'identities_match' else 'aligned',
                'reason': 'identity_unverified' if comparison['status'] != 'identities_match' else 'identity_matches'}
    statements = []
    for field in fields:
        left, right = (comparison['evidence'][role][field] for role in ('et', 'ppu'))
        codes = {'et': left['identifier'], 'ppu': right['identifier']}
        draft = Case('', '', GROUP, '', '', {'A': f'o código da ET, {codes["et"]}',
                                        'B': f'o código da PPU, {codes["ppu"]}', 'F': FIELDS[field][1]})
        options = checked_formulations(draft, codes)
        if not options:
            return {'status': 'review', 'reason': 'identity_draft_unverified'}
        statements.append({'field': field, 'text': options[0], 'citations': {'et': left, 'ppu': right}})
    return {'status': 'review', 'reason': 'identity_conflict', 'item': comparison['item'],
            'documents': comparison['documents'], 'statements': statements,
            'answer': f'Item {comparison["item"]}. ' + ' '.join(row['text'] for row in statements)}


def fixture(index, family, conflict):
    item = f'{index}.07'
    codes = {field: f'FICTICIO-{field.upper()}-BASE-{index:02d}' for field in FIELDS}
    alternative = f'FICTICIO-{conflict.upper()}-PROPOSTA-{index:02d}'
    registry = {field: {code} for field, code in codes.items()}
    registry[conflict].add(alternative)
    ppu_codes = {**codes, conflict: alternative}
    neighbor = f'{index}.08'

    def service(values):
        return family + ''.join(f' | {label}: {values[field]}' for field, (label, _) in FIELDS.items())

    et_rows = '\n'.join(f'Item {key}: Serviço: {service(values)}; Unidade: lote; Quantidade: 4'
                        for key, values in ((item, codes), (neighbor, ppu_codes)))
    contract = f'FICTICIO-REDACAO-{index:02d}'
    section = '6' if index % 2 else '6.2'
    et = {'id': f'et-redacao-{index}', 'updated_at': STAMP, 'document_type': 'ET', 'status': 'approved',
          'content': {'contract_number': contract, 'sections': [{'number': section, 'status': 'approved', 'content': et_rows}]}}
    ppu = {'id': f'ppu-redacao-{index}', 'updated_at': STAMP, 'document_type': 'PPU', 'status': 'draft',
           'content': {'contract_number': contract, 'ppu_items': [
               {'itemNumber': key, 'description': service(values)} for key, values in ((item, ppu_codes), (neighbor, ppu_codes))
           ]}}
    return et, ppu, registry, item, section, {role: values[conflict] for role, values in (('et', codes), ('ppu', ppu_codes))}


def run(profile, previous, output):
    active, prior = read(profile), read(previous)
    if (not prior['complete'] or not prior['fictional'] or prior['promoted']
            or prior['checkpoint_sha256'] != active['checkpoint_sha256'] or prior['invalid_accepted']):
        raise ValueError('Expected the completed controlled wording test')
    cases = []
    for index, family in enumerate(FAMILIES, 1):
        for field in FIELDS:
            et, ppu, registry, item, section, codes = fixture(index, family, field)
            request = request_for(et, ppu, item=item)
            result = draft_from_exports(et, ppu, request, registry)
            statements = result.get('statements', [])
            exact = (result.get('item') == item and result.get('reason') == 'identity_conflict' and len(statements) == 1
                     and statements[0]['field'] == field and f'Item {item}.' in result['answer']
                     and all(statements[0]['citations'][role]['identifier'] == codes[role]
                             and codes[role] in statements[0]['citations'][role]['quote']
                             and result['documents'][role]['document_sha256'] == gps_document_sha256(document)
                             for role, document in (('et', et), ('ppu', ppu)))
                     and statements[0]['citations']['et']['ref'] == section
                     and statements[0]['citations']['ppu']['ref'] == f'Item {item} / descrição')
            cases.append({'family': family, 'field': field, 'et': et, 'ppu': ppu, 'request': request,
                          'registry': {key: sorted(value) for key, value in registry.items()}, 'result': result, 'exact': exact})
    et, ppu, registry, item, _, codes = fixture(7, 'inventário de cavaletes', 'asset')

    def alter(description):
        changed = deepcopy(ppu)
        changed['content']['ppu_items'][0]['description'] = description
        return changed

    missing = alter('inventário de cavaletes')
    unknown = alter('inventário de cavaletes | Equipamento: FICTICIO-SEM-CADASTRO')
    ambiguous = alter(f'inventário de cavaletes | Equipamento: {codes["ppu"]} | Equipamento: {codes["et"]}')
    wrong_contract = deepcopy(ppu)
    wrong_contract['content']['contract_number'] = 'FICTICIO-OUTRO-CONTRATO'
    duplicate = deepcopy(ppu)
    duplicate['content']['ppu_items'].append(duplicate['content']['ppu_items'][0])
    draft_et = {**et, 'status': 'draft'}
    controls = []
    for name, left, right, request, expected in (
        ('missing', et, missing, request_for(et, missing, item=item), 'identity_unverified'),
        ('unregistered', et, unknown, request_for(et, unknown, item=item), 'identity_unverified'),
        ('conflicting_fields', et, ambiguous, request_for(et, ambiguous, item=item), 'identity_unverified'),
        ('wrong_contract', et, wrong_contract, request_for(et, wrong_contract, item=item), 'gps_pair_contract_mismatch'),
        ('duplicate_item', et, duplicate, request_for(et, duplicate, item=item), 'gps_duplicate_item'),
        ('missing_item', et, ppu, request_for(et, ppu, item='7.09'), 'item_not_found'),
        ('neighbor', et, ppu, request_for(et, ppu, item='7.08'), 'identity_matches'),
        ('stale_same_time', et, missing, request_for(et, ppu, item=item), 'gps_snapshot_mismatch'),
        ('unapproved_et', draft_et, ppu, request_for(draft_et, ppu, item=item), 'gps_document_unapproved'),
    ):
        result = draft_from_exports(left, right, request, registry)
        controls.append({'name': name, 'expected': expected, 'result': result,
                         'exact': result.get('reason') == expected and 'statements' not in result})
    report = {'complete': True, 'fictional': True, 'promoted': False, 'checkpoint_sha256': active['checkpoint_sha256'],
              'source_sha256': file_hash(previous), 'cases': cases, 'controls': controls,
              'exact': sum(row['exact'] for row in cases), 'controls_exact': sum(row['exact'] for row in controls)}
    write_report(output, report)
    print(f"Document drafts: {report['exact']}/{len(cases)}, controls {report['controls_exact']}/{len(controls)}", flush=True)
    if any(not row['exact'] for row in cases + controls):
        print([row.get('name', row.get('family')) for row in cases + controls if not row['exact']], flush=True)
        raise SystemExit(1)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))
