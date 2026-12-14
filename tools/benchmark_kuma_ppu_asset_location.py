"""Evaluate explicit equipment and work-location identities from pinned fictional exports."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

from kuma_native.document_evidence import DocumentReview
from kuma_native.gps_contract import gps_document_sha256, select_gps_snapshot
from kuma_native.long_training import file_hash
from tools.benchmark_kuma_document_extraction import ITEM, SERVICES, fixture
from tools.benchmark_kuma_ppu_description import evaluate
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_revision_bound_review import scope


FIELDS = ('equipmentId', 'workLocationId')
REGISTRY = {'equipmentId': {'TANQUE-IND-003', 'CALDEIRA-IND-014', 'BOMBA-LOCAL-016'},
            'workLocationId': {'AREA-DECANT-02', 'AREA-MISTURA-07', 'AREA-INSPECAO-04'}}


def identity_comparison(left, right, request, registry):
    """Use fields supplied by a verified export only when their values are registered."""
    verified, snapshots = {}, {}
    try:
        for role, payload in (('et', left), ('ppu', right)):
            expected = request[role]
            document, snapshot = select_gps_snapshot(
                payload, expected_id=expected['id'], expected_updated_at=expected['updated_at'],
                expected_document_sha256=expected['document_sha256'], source=role + '.json', allow_proposal=role == 'ppu',
            )
            if document['document_type'] not in (('ET', 'especificacao_tecnica') if role == 'et' else ('PPU', 'ppu')):
                raise DocumentReview('gps_invalid_document')
            rows = document['content'].get('experimentalIdentityEvidence', [])
            selected = [row for row in rows if row['item'] == request['item']]
            confirmed = {}
            for field in FIELDS:
                values = {row[field] for row in selected if row.get(field)}
                if len(values) > 1:
                    raise DocumentReview('conflicting_identity_evidence')
                if values and values <= registry[field]:
                    confirmed[field], = values
            verified[role] = confirmed
            snapshots[role] = snapshot
    except DocumentReview as error:
        return {'status': 'review', 'reason': str(error)}
    shared = set(verified['et']) & set(verified['ppu'])
    differences = {field: {role: verified[role][field] for role in ('et', 'ppu')}
                   for field in FIELDS if field in shared and verified['et'][field] != verified['ppu'][field]}
    return {'status': 'review' if differences else 'unverified' if len(shared) < len(FIELDS) else 'identities_match',
            'item': request['item'], 'documents': snapshots, 'differences': differences,
            'shared_fields': sorted(shared)}


def request_for(left, right, *, item=ITEM):
    return {'item': item, **{role: {**{key: document[key] for key in ('id', 'updated_at')},
                                     'document_sha256': gps_document_sha256(document)}
                             for role, document in (('et', left), ('ppu', right))}}


def run(profile, source, output):
    active, prior = map(read, (profile, source))
    if not prior['complete'] or not prior['scope_holdout'] or prior['checkpoint_sha256'] != active['checkpoint_sha256']:
        raise ValueError('Expected the frozen scope evaluation')
    et, ppu, _ = fixture('negrito', SERVICES[0])
    base_fields = {'item': ITEM, 'equipmentId': 'TANQUE-IND-003', 'workLocationId': 'AREA-DECANT-02'}
    et['content']['experimentalIdentityEvidence'] = [base_fields]

    def ppu_with(*rows):
        document = deepcopy(ppu)
        document['content']['experimentalIdentityEvidence'] = list(rows)
        return document

    def ask(document, *, request=None):
        return identity_comparison(et, document, request or request_for(et, document), REGISTRY)

    aligned = ppu_with(base_fields)
    other_asset = ppu_with({**base_fields, 'equipmentId': 'CALDEIRA-IND-014'})
    other_location = ppu_with({**base_fields, 'workLocationId': 'AREA-MISTURA-07'})
    unregistered = ppu_with({**base_fields, 'equipmentId': 'LIVRE-123'})
    missing = ppu_with({'item': ITEM, 'equipmentId': 'TANQUE-IND-003'})
    duplicate = ppu_with(base_fields, {**base_fields, 'equipmentId': 'BOMBA-LOCAL-016'})
    neighbor = ppu_with({**base_fields, 'item': '9.9', 'equipmentId': 'CALDEIRA-IND-014'}, base_fields)
    cases = {'match': ask(aligned), 'asset': ask(other_asset), 'location': ask(other_location),
             'unregistered': ask(unregistered), 'missing': ask(missing), 'duplicate': ask(duplicate),
             'neighbor': ask(neighbor), 'stale': ask(other_asset, request=request_for(et, aligned))}
    checks = {'match': cases['match']['status'] == 'identities_match',
              'asset': set(cases['asset'].get('differences', {})) == {'equipmentId'},
              'location': set(cases['location'].get('differences', {})) == {'workLocationId'},
              'unregistered': cases['unregistered']['status'] == 'unverified',
              'missing': cases['missing']['status'] == 'unverified',
              'duplicate': cases['duplicate']['reason'] == 'conflicting_identity_evidence',
              'neighbor': cases['neighbor']['status'] == 'identities_match',
              'stale': cases['stale']['reason'] == 'gps_snapshot_mismatch',
              'revision_specific': scope(cases['match']) != scope(cases['asset'])}
    labeled = {'Verificar o indicador da caldeira a cada 6 minutos.': 'asset',
               'Coletar amostras do compartimento de mistura a cada 130 minutos.': 'location'}
    arms = {}
    for name, phases in prior['arms'].items():
        rows = phases['held']['rows']
        if not labeled.keys() <= {row['ppu'] for row in rows if not row['equivalent']}:
            raise ValueError('Expected both manually linked scope changes in the source report')
        accepted = [row['combined_guard'] and (row['ppu'] not in labeled or not cases[labeled[row['ppu']]].get('differences'))
                    for row in rows]
        arms[name] = {'previous': phases['held']['combined_guard'], 'after': evaluate(rows, accepted)}
    report = {'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source),
              'complete': all(checks.values()), 'promoted': False, 'fictional': True,
              'checks': checks, 'cases': cases, 'manually_bound_examples': labeled, 'arms': arms}
    write_report(output, report)
    print(f"Equipment and location controls: {sum(checks.values())}/{len(checks)}", flush=True)
    for name, arm in arms.items():
        print(name, arm['previous']['false_equivalences'], '->', arm['after']['false_equivalences'], flush=True)
    return report['complete']


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'output'):
        parser.add_argument(name, type=Path)
    if not run(**vars(parser.parse_args())):
        raise SystemExit(1)
