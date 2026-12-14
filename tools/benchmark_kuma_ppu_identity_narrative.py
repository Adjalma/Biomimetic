"""Evaluate identity evidence in affirmative requirements from fictional ET and PPU items."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path
import re

from kuma_native.gps_contract import gps_evidence_lines
from kuma_native.long_training import file_hash
from tools.benchmark_kuma_document_extraction import ITEM, SERVICES, fixture
from tools.benchmark_kuma_ppu_asset_location import request_for
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_ppu_identity_binding import compare, from_service


CATALOG = {
    'asset': {
        'coletor de névoa central': 'COL-NEVOA-01',
        'coletor da linha central': 'COL-NEVOA-01',
        'coletor de névoa auxiliar': 'COL-NEVOA-02',
        'recirculador do laboratório': 'REC-LAB-09',
    },
    'location': {
        'galeria de amostras sul': 'GAL-AMOSTRA-07',
        'galeria sul de amostragem': 'GAL-AMOSTRA-07',
        'galeria de amostras norte': 'GAL-AMOSTRA-08',
        'sala de ensaios úmidos': 'SALA-ENSAIO-10',
    },
}
REQUIREMENTS = {
    'asset': re.compile(r'(?:Usar obrigatoriamente o equipamento|O serviço deve utilizar o equipamento) (?P<name>[^.!?]+)\.', re.I),
    'location': re.compile(r'(?:A execução deve ocorrer em|Executar obrigatoriamente em) (?P<name>[^.!?]+)\.', re.I),
}


def narrative(text, registry):
    evidence_lines = [line for line in gps_evidence_lines(text) if not line.lstrip().startswith('>')]
    fields, issues = from_service('\n'.join(evidence_lines), registry)
    for line in evidence_lines:
        for clause in re.split(r'(?<=[.!?])\s+|\s+\|\s+', line):
            quote = clause.strip()
            for field, requirement in REQUIREMENTS.items():
                match = requirement.fullmatch(quote)
                if match is None or field in issues:
                    continue
                identifier = CATALOG[field].get(match['name'].casefold())
                if identifier not in registry[field]:
                    issues[field] = 'unresolved_identity_requirement'
                elif field in fields and fields[field]['identifier'] != identifier:
                    issues[field] = 'conflicting_identifiers'
                else:
                    fields.setdefault(field, {'identifier': identifier, 'quote': quote})
    return {field: evidence for field, evidence in fields.items() if field not in issues}, issues


ASSET = 'Usar obrigatoriamente o equipamento coletor de névoa central.'
PLACE = 'A execução deve ocorrer em galeria de amostras sul.'
ET_TEXT = f'Registrar o resultado da inspeção. {ASSET} {PLACE}'
ALIAS = ('Anotar o resultado da inspeção. O serviço deve utilizar o equipamento coletor da linha central. '
         'Executar obrigatoriamente em galeria sul de amostragem.')


def run(profile, source, output):
    active, prior = map(read, (profile, source))
    if not prior['complete'] or prior['checkpoint_sha256'] != active['checkpoint_sha256']:
        raise ValueError('Expected the verified item and revision binding report')
    registry = {field: set(aliases.values()) for field, aliases in CATALOG.items()}
    et, ppu, original = fixture('subsecao', SERVICES[0])
    target = next(row for row in et['content']['sections'] if row['number'] == original['scope_ref'])
    target['content'] = (f'Item {ITEM}: Serviço: {ET_TEXT}; Unidade: lote; Quantidade: 2\n'
                         'Item 2.05: Serviço: Usar obrigatoriamente o equipamento recirculador do laboratório.; '
                         'Unidade: lote; Quantidade: 1')
    ppu['content']['ppu_items'].append({'itemNumber': '2.05', 'description':
                                       'Usar obrigatoriamente o equipamento recirculador do laboratório.'})
    cases = (
        ('paraphrase', ALIAS, 'identities_match', [], {}),
        ('asset_swap', ALIAS.replace('coletor da linha central', 'coletor de névoa auxiliar'), 'review', ['asset'], {}),
        ('location_swap', ALIAS.replace('galeria sul de amostragem', 'galeria de amostras norte'), 'review', ['location'], {}),
        ('both_swapped', 'Usar obrigatoriamente o equipamento recirculador do laboratório. '
         'A execução deve ocorrer em sala de ensaios úmidos.', 'review', ['asset', 'location'], {}),
        ('context_only', 'O coletor de névoa auxiliar fica ao lado da galeria de amostras norte.', 'unverified', [], {}),
        ('negation', f'Não usar obrigatoriamente o equipamento coletor de névoa auxiliar. {PLACE}', 'unverified', [], {}),
        ('tentative', f'{ASSET} A execução talvez ocorra em galeria de amostras norte.', 'unverified', [], {}),
        ('quotation', f'> {ASSET}\n{PLACE}', 'unverified', [], {}),
        ('quoted_explicit_field', f'> Exemplo | Equipamento: COL-NEVOA-02\n{PLACE}', 'unverified', [], {}),
        ('fenced_example', f'```text\n{ASSET}\n```\n{PLACE}', 'unverified', [], {}),
        ('unknown_asset', f'Usar obrigatoriamente o equipamento coletor lateral. {PLACE}', 'review', [],
         {'asset': 'unresolved_identity_requirement'}),
        ('alternative_location', f'{ASSET} A execução deve ocorrer em galeria de amostras sul ou galeria de amostras norte.',
         'review', [], {'location': 'unresolved_identity_requirement'}),
        ('conflicting_asset', f'{ALIAS} Usar obrigatoriamente o equipamento coletor de névoa auxiliar.',
         'review', [], {'asset': 'conflicting_identifiers'}),
        ('mixed_format_match', f'Equipamento: COL-NEVOA-01\n{PLACE}', 'identities_match', [], {}),
        ('mixed_format_conflict', f'Equipamento: COL-NEVOA-02\n{ASSET} {PLACE}',
         'review', [], {'asset': 'conflicting_identifiers'}),
    )
    outputs = []
    for name, description, status, conflicts, issues in cases:
        candidate = deepcopy(ppu)
        candidate['content']['ppu_items'][0]['description'] = description
        request = request_for(et, candidate)
        baseline = compare(et, candidate, request, registry=registry)
        result = compare(et, candidate, request, registry=registry, extractor=narrative)
        cited = all(span['quote'] in (ET_TEXT if role == 'et' else description)
                    for role, fields in result['evidence'].items() for span in fields.values())
        checks = (result['status'] == status, result['conflicts'] == conflicts, result['issues']['ppu'] == issues, cited)
        outputs.append({'name': name, 'description': description, 'expected_status': status,
                        'baseline_status': baseline['status'], 'result': result, 'pass': all(checks)})

    changed = deepcopy(ppu)
    changed['content']['ppu_items'][0]['description'] = ALIAS
    stale = compare(et, changed, request_for(et, ppu), registry=registry, extractor=narrative)
    snapshot_guard = stale == {'status': 'review', 'reason': 'gps_snapshot_mismatch'}
    report = {'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source),
              'fictional': True, 'promoted': False, 'et_description': ET_TEXT,
              'passed': sum(row['pass'] for row in outputs) + snapshot_guard, 'total': len(outputs) + 1,
              'snapshot_guard': snapshot_guard, 'cases': outputs}
    report['complete'] = report['passed'] == report['total']
    write_report(output, report)
    print(f"Narrative identity evidence: {report['passed']}/{report['total']}", flush=True)
    return report['complete']


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'output'):
        parser.add_argument(name, type=Path)
    if not run(**vars(parser.parse_args())):
        raise SystemExit(1)
