"""Measure a frozen requirement extractor on additional fictional descriptions."""

from argparse import ArgumentParser
from pathlib import Path
import re

from kuma_native.gps_contract import gps_evidence_lines
from kuma_native.long_training import file_hash
from tools.benchmark_kuma_document_extraction import ITEM, SERVICES, fixture
from tools.benchmark_kuma_ppu_asset_location import request_for
from tools.benchmark_kuma_ppu_identity_narrative import ASSET, CATALOG, ET_TEXT, PLACE, narrative
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_ppu_identity_binding import compare


CASES = (
    ('obrigacao', 'equipamento_posposto', f'O coletor de névoa central é o equipamento exigido. {PLACE}',
     'identities_match'),
    ('obrigacao', 'local_posposto', f'{ASSET} A galeria de amostras sul é o local obrigatório de execução.',
     'identities_match'),
    ('obrigacao', 'duas_oracoes', 'Para realizar o serviço, utilizar o coletor da linha central e executar '
     'a atividade na galeria sul de amostragem.', 'identities_match'),
    ('obrigacao', 'espacos', f'Usar obrigatoriamente o equipamento  coletor de névoa central. {PLACE}',
     'identities_match'),
    ('mudanca', 'equipamento', f'Deverá ser empregado o coletor de névoa auxiliar. {PLACE}', 'review'),
    ('mudanca', 'local', f'{ASSET} É obrigatória a execução na galeria de amostras norte.', 'review'),
    ('mudanca', 'dentro_do_padrao', f'{ASSET} Executar obrigatoriamente em sala de ensaios úmidos.', 'review'),
    ('mudanca', 'proibicao', f'{ASSET} {PLACE} É vedada a utilização do coletor de névoa central.', 'review'),
    ('contexto', 'historico', f'O coletor de névoa central foi utilizado na vistoria anterior. {PLACE}', 'unverified'),
    ('contexto', 'candidato', f'{ASSET} A galeria de amostras sul está em avaliação para uso futuro.', 'unverified'),
    ('contexto', 'citacao_indireta', f'O exemplo de proposta diz: usar obrigatoriamente o equipamento '
     f'coletor de névoa central. {PLACE}', 'unverified'),
    ('contexto', 'lista_de_exemplo', f'Exemplo de equipamento: coletor de névoa central. {PLACE}', 'unverified'),
    ('ambiguo', 'condicao_inicial', f'Se a manutenção for concluída, usar obrigatoriamente o equipamento '
     f'coletor de névoa central. {PLACE}', 'unverified'),
    ('ambiguo', 'condicao_final', f'Usar obrigatoriamente o equipamento coletor de névoa central se disponível. {PLACE}',
     'review'),
    ('ambiguo', 'campo_em_conflito', f'Local de execução: GAL-AMOSTRA-08\n{ASSET} {PLACE}', 'review'),
    ('ambiguo', 'alternativa', f'{ASSET} Executar obrigatoriamente em galeria de amostras sul ou sala de ensaios úmidos.',
     'review'),
)


PROHIBITION = re.compile(r'(?:É vedada a utilização (?:do|da)|É proibido usar (?:o|a)|Não (?:utilizar|usar) (?:o|a)) '
                         r'(?P<name>[^.!?]+)\.', re.I)
PROHIBITION_CHECKS = (
    ('sinonimo_proibido', f'{ASSET} {PLACE} É proibido usar o coletor da linha central.', 'review'),
    ('outro_equipamento_proibido', f'{ASSET} {PLACE} Não utilizar o coletor de névoa auxiliar.', 'identities_match'),
    ('proibicao_citada', f'{ASSET} {PLACE}\n> Não usar o coletor de névoa central.', 'identities_match'),
    ('proibicao_em_exemplo', f'{ASSET} {PLACE}\n```text\nNão usar o coletor de névoa central.\n```', 'identities_match'),
)
CANONICAL_REWRITES = {
    'equipamento_posposto': f'{ASSET} {PLACE}',
    'local_posposto': f'{ASSET} {PLACE}',
    'duas_oracoes': ('O serviço deve utilizar o equipamento coletor da linha central. '
                     'Executar obrigatoriamente em galeria sul de amostragem.'),
    'espacos': f'{ASSET} {PLACE}',
    'equipamento': f'Usar obrigatoriamente o equipamento coletor de névoa auxiliar. {PLACE}',
    'local': f'{ASSET} A execução deve ocorrer em galeria de amostras norte.',
}


def with_prohibition_check(text, registry, *, extractor=narrative):
    fields, issues = extractor(text, registry)
    active = fields.get('asset')
    if active is None:
        return fields, issues
    for line in gps_evidence_lines(text):
        if line.lstrip().startswith('>'):
            continue
        for clause in re.split(r'(?<=[.!?])\s+|\s+\|\s+', line):
            match = PROHIBITION.fullmatch(clause.strip())
            if match and CATALOG['asset'].get(match['name'].casefold()) == active['identifier']:
                issues['asset'] = 'identity_requirement_prohibited'
                return fields, issues
    return fields, issues


def run(profile, source, output):
    active, prior = map(read, (profile, source))
    if not prior['complete'] or prior['checkpoint_sha256'] != active['checkpoint_sha256']:
        raise ValueError('Expected the frozen narrative extraction report')
    if {text for _, _, text, _ in CASES} & {case['description'] for case in prior['cases']}:
        raise ValueError('Holdout descriptions must differ from the development cases')
    registry = {field: set(aliases.values()) for field, aliases in CATALOG.items()}
    et, ppu, original = fixture('subsecao', SERVICES[0])
    target = next(row for row in et['content']['sections'] if row['number'] == original['scope_ref'])
    target['content'] = f'Item {ITEM}: Serviço: {ET_TEXT}; Unidade: lote; Quantidade: 2'
    cases = []
    groups = {}

    def ask(description, extractor):
        ppu['content']['ppu_items'][0]['description'] = description
        return compare(et, ppu, request_for(et, ppu), registry=registry, extractor=extractor)

    for group, name, description, expected in CASES:
        result = ask(description, narrative)
        candidate = ask(description, with_prohibition_check)
        matched = result['status'] == expected
        counts = groups.setdefault(group, {'passed': 0, 'total': 0})
        counts['passed'] += matched
        counts['total'] += 1
        cases.append({'group': group, 'name': name, 'description': description, 'expected_status': expected,
                      'pass': matched, 'result': result, 'candidate_pass': candidate['status'] == expected,
                      'candidate': candidate})
    controls = []
    for name, description, expected in PROHIBITION_CHECKS:
        result = ask(description, with_prohibition_check)
        controls.append({'name': name, 'description': description, 'expected_status': expected,
                         'pass': result['status'] == expected, 'result': result})
    retention = []
    for case in prior['cases']:
        result = ask(case['description'], with_prohibition_check)
        retained = all(result[key] == case['result'][key] for key in ('status', 'conflicts', 'issues', 'evidence'))
        retention.append({'name': case['name'], 'pass': retained})
    missed = {row['name']: row for row in cases if not row['candidate_pass']}
    if set(CANONICAL_REWRITES) != set(missed):
        raise ValueError('The diagnostic rewrites must cover all remaining misses')
    rewrites = []
    for name, description in CANONICAL_REWRITES.items():
        expected = missed[name]['expected_status']
        result = ask(description, with_prohibition_check)
        rewrites.append({'name': name, 'description': description, 'expected_status': expected,
                         'pass': result['status'] == expected, 'result': result})
    report = {'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source),
              'complete': True, 'fictional': True, 'promoted': False,
              'extractor_sha256': file_hash(Path(__file__).with_name('benchmark_kuma_ppu_identity_narrative.py')),
              'passed': sum(case['pass'] for case in cases), 'total': len(cases), 'groups': groups,
              'false_matches': sum(case['result']['status'] == 'identities_match' and not case['pass'] for case in cases),
              'candidate_passed': sum(case['candidate_pass'] for case in cases),
              'candidate_false_matches': sum(case['candidate']['status'] == 'identities_match' and not case['candidate_pass']
                                             for case in cases),
              'candidate_control_passed': sum(row['pass'] for row in controls),
              'candidate_controls': controls, 'candidate_retention': retention,
              'diagnostic_manual_rewrites': rewrites, 'cases': cases}
    write_report(output, report)
    print(f"Frozen narrative holdout: {report['passed']}/{report['total']}; false matches: {report['false_matches']}",
          flush=True)
    print(f"Prohibition check: {report['candidate_passed']}/{report['total']}; "
          f"false matches: {report['candidate_false_matches']}; controls: {report['candidate_control_passed']}/{len(controls)}",
          flush=True)
    print(f"Manual rewrite diagnostic: {sum(row['pass'] for row in rewrites)}/{len(rewrites)}", flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))
