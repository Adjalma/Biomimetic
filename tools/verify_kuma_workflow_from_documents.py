"""Evaluate technical state identification and writing from fictional ET/PPU exports."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

import torch

from kuma_native.gps_contract import gps_document_sha256
from kuma_native.gps_item_guidance import item_guidance_basis
from kuma_native.gps_workflow import audit_gps_workflow
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_document_extraction import SERVICES, fixture
from tools.kuma_gps_pilot import item_guidance
from tools.train_gps_workflow_writer import Case, FACTS, NAMES, WORDING, evaluate
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


FAMILIES = (
    ('tipos de impressão', 'o acondicionamento de punções', 'ficha das gavetas'),
    ('negativos de ensaio', 'a indexação de fichas', 'registro dos negativos'),
    ('instrumentos de oficina', 'a limpeza das bases', 'lista dos suportes'),
    ('selos de exposição', 'a embalagem dos selos', 'termo de inspeção dos selos'),
)


def exports(index, family, activity, proof):
    et, ppu, _ = fixture('linha', SERVICES[0])
    et['id'], ppu['id'] = f'et-ficticia-{index}', f'ppu-ficticia-{index}'
    independent, measurable, pending, incorporated, unknown = (f'{index}.{i:02d}' for i in range(1, 6))
    scope = {item: f'Item {item}: Serviço: {service} de {family}; Unidade: lote; Quantidade: {count}'
             for item, service, count in ((independent, 'inventário', 3), (measurable, 'conferência', 4),
                                          (pending, 'revisão', 5))}
    et['content']['sections'][5]['content'] = '\n'.join((*scope.values(), f'{activity.capitalize()} está incorporada ao item {independent}.'))
    et['content']['sections'][10]['content'] = '\n'.join((
        f'Medição do item {independent}: Unidade: lote; Evento: entrega; Evidência: relação dos lotes; Aceite: validação',
        f'Medição do item {measurable}: Unidade: lote; Evento: entrega; Evidência: {proof}; Aceite: validação',
        f'Medição do item {pending}: Unidade: lote; Evento: entrega; Evidência: a confirmar; Aceite: validação',
    ))
    ppu['content']['ppu_items'] = [
        {'itemNumber': item, 'estimatedQuantity': quantity, 'unit': 'lote', 'sourceSection6Excerpt': scope[item]}
        for item, quantity in ((pending, 5), (independent, 3), (measurable, 4))
    ] + [{'itemNumber': incorporated, 'description': activity[2:], 'estimatedQuantity': 3, 'unit': 'lote'},
         {'itemNumber': unknown, 'description': 'movimentação externa', 'estimatedQuantity': 2, 'unit': 'lote'}]
    return et, ppu, {
        independent: ('independent', {'I': independent, 'Q': '3 lotes'}),
        measurable: ('measurable', {'I': measurable, 'E': proof}),
        pending: ('acceptance_pending', {'I': pending}),
        incorporated: ('incorporated', {'I': independent, 'S': activity[2:]}),
        unknown: ('review', {}),
    }


def version(document):
    return {'expected_id': document['id'], 'expected_updated_at': document['updated_at'],
            'expected_document_sha256': gps_document_sha256(document), 'source': document['id'] + '.json'}


def guarded_exports(index, family, activity, proof):
    et, ppu, expected = exports(index, family, activity, proof)
    proposals = {row['itemNumber']: row for row in ppu['content']['ppu_items']}
    independent, measurable, pending, incorporated, unknown = (f'{index}.{i:02d}' for i in range(1, 6))
    proposals[independent]['sourceSection6Excerpt'] = proposals[measurable]['sourceSection6Excerpt']
    proposals[measurable]['sourceSection6Excerpt'] = proposals[pending]['sourceSection6Excerpt']
    section = et['content']['sections'][10]
    section['content'] = section['content'].replace(f'Medição do item {pending}: Unidade: lote;',
                                                    f'Medição do item {pending}: Unidade: hora;')
    et['content']['sections'].append({'number': '6.1', 'content':
        f'{activity.capitalize()} está incorporada ao item {measurable}.'})
    for item in (independent, measurable, pending, incorporated):
        expected[item] = ('review', {})
    return et, ppu, expected


def verify_activity_parent(runtime):
    family, activity, proof = FAMILIES[0]
    et, ppu, _ = exports(1, family, activity, proof)
    request = {'kind': 'item_guidance', 'item': '1.04', 'topic': 'scope'}

    def ask(source, plan):
        documents = {doc['id']: (doc, doc['id'] + '.json') for doc in (source, plan)}
        revisions = {role: {'document_id': doc['id'], 'updated_at': doc['updated_at'],
                            'document_sha256': gps_document_sha256(doc)}
                     for role, doc in (('et', source), ('ppu', plan))}
        return item_guidance(runtime, documents.__getitem__, {**request, **revisions})

    results = {'verified_parent': ask(et, ppu)}
    without_parent = deepcopy(ppu)
    without_parent['content']['ppu_items'] = [row for row in without_parent['content']['ppu_items']
                                            if row['itemNumber'] != '1.01']
    results['missing_parent'] = ask(et, without_parent)
    wrong_quantity = deepcopy(ppu)
    parent = next(row for row in wrong_quantity['content']['ppu_items'] if row['itemNumber'] == '1.01')
    parent['estimatedQuantity'] = 9
    results['parent_quantity_conflict'] = ask(et, wrong_quantity)
    wrong_measurement = deepcopy(et)
    section = wrong_measurement['content']['sections'][10]
    section['content'] = section['content'].replace('Medição do item 1.01: Unidade: lote;',
                                                    'Medição do item 1.01: Unidade: hora;')
    results['parent_measurement_conflict'] = ask(wrong_measurement, ppu)
    verified = results['verified_parent']
    checked = {'verified_parent': verified['status'] == 'answered' and verified['guidance_state'] == 'incorporated'}
    for name, code in (('missing_parent', 'missing_ppu_item'), ('parent_quantity_conflict', 'quantity_conflict'),
                       ('parent_measurement_conflict', 'measurement_unit_conflict')):
        result = results[name]
        checked[name] = (result['status'] == 'review' and result.get('guidance_state') == 'review'
                         and '1.01' in result['answer'] and 'evidence' not in result
                         and any(row['code'] == code and row['item'] == '1.01' for row in result.get('findings', [])))
    return {'results': results, 'checks': checked, 'passed': sum(checked.values())}


def run(profile, output, *, guards=False, pilot=False):
    settings = read(profile)
    runtime = UnifiedKuma.from_profile(profile, settings)
    cases, measurements = [], []
    for index, (family, activity, proof) in enumerate(FAMILIES, 1):
        make_exports = guarded_exports if guards else exports
        et, ppu, expected = make_exports(index, family, activity, proof)
        documents = {doc['id']: (doc, doc['id'] + '.json') for doc in (et, ppu)}
        request_documents = {role: {'document_id': doc['id'], 'updated_at': doc['updated_at'],
                                    'document_sha256': gps_document_sha256(doc)}
                             for role, doc in (('et', et), ('ppu', ppu))}
        audit = audit_gps_workflow(et, ppu, et_version=version(et), ppu_version=version(ppu))
        for row in audit['items']:
            item = row['item']
            target, verified_values = expected[item]
            kind = 'scope' if item.endswith(('.01', '.04', '.05')) else 'measurement'
            proposal = next(entry for entry in ppu['content']['ppu_items'] if entry['itemNumber'] == item)
            found, values, evidence = item_guidance_basis(row, [f for f in audit['findings'] if f['item'] == item],
                                                          topic=kind, activity=proposal.get('description', ''), audit=audit)
            key = f'{index}-{item}'
            measurements.append({'key': key, 'item': item, 'family': family, 'request': kind, 'expected': target,
                                 'state': found, 'values': values, 'state_exact': (found, values) == (target, verified_values),
                                 'evidence': evidence})
            if pilot:
                reply = item_guidance(runtime, documents.__getitem__, {**request_documents, 'item': item, 'topic': kind})
                expected_status = 'review' if target in ('review', 'acceptance_pending') else 'answered'
                measurements[-1].update(pilot=reply, pilot_exact=(reply.get('guidance_state') == target
                    and reply['status'] == expected_status and (bool(reply.get('findings')) if target == 'review'
                        else all(value in reply['answer'] for value in verified_values.values()) and bool(reply.get('evidence')))))
            elif found != 'review':
                group = NAMES.index(found)
                prompt = f'Revisão de {family}.\n{FACTS[group][0]}\nRedija a orientação técnica.\nResposta:'
                cases.append(Case(key, family, group, prompt, WORDING[group][0], values))
    outputs = runtime.write(cases, evaluate, NAMES)['answers'] if cases else {}
    for row in measurements:
        row['answer'] = row['pilot']['answer'] if pilot else outputs.get(row['key'], {}).get('answer')
        row['end_to_end_exact'] = row['state_exact'] and (row['pilot_exact'] if pilot else (
            row['answer'] is None if row['expected'] == 'review' else row['answer'] is not None))
    report = {'complete': True, 'checkpoint_sha256': settings['checkpoint_sha256'], 'families': len(FAMILIES),
              'scope': 'held technical controls' if guards else 'technical orientations with evidence', 'pilot': pilot,
              'state_exact': sum(row['state_exact'] for row in measurements),
              'end_to_end_exact': sum(row['end_to_end_exact'] for row in measurements), 'cases': measurements}
    if pilot and not guards:
        report['activity_parent'] = verify_activity_parent(runtime)
        report['complete'] = all(report['activity_parent']['checks'].values())
        print('Activity parent', report['activity_parent']['passed'], '/', len(report['activity_parent']['checks']), flush=True)
    write_report(output, report)
    print(report['state_exact'], report['end_to_end_exact'], '/', len(measurements), flush=True)


def main():
    parser = ArgumentParser(description=__doc__)
    for argument in ('profile', 'output'):
        parser.add_argument(argument, type=Path)
    parser.add_argument('--guards', action='store_true', help='Evaluate conflicting or insufficient evidence')
    parser.add_argument('--pilot', action='store_true', help='Send item guidance requests through the pilot entry point')
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))


if __name__ == '__main__':
    main()
