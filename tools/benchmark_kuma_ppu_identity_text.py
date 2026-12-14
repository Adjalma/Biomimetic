"""Extract explicit registered identity fields from fictional descriptions."""

from argparse import ArgumentParser
from pathlib import Path
import re

from kuma_native.gps_contract import gps_evidence_lines
from kuma_native.long_training import file_hash
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


FIELD = re.compile(r'^\s*(?P<label>equipamento|identificador do equipamento|local de execução|área de trabalho)'
                   r'\s*:\s*(?P<code>(?a:[A-Z]+(?:-[A-Z0-9]+)+))\.?\s*$', re.I)
KEYS = {'equipamento': 'asset', 'identificador do equipamento': 'asset',
        'local de execução': 'location', 'área de trabalho': 'location'}
REGISTERED = {'asset': {'BOMBA-NORTE-03', 'BOMBA-NORTE-030', 'MOTOR-AREIA-02'},
              'location': {'OFICINA-01', 'OFICINA-10', 'RESERVA-SUL-02'}}


def extract(text, registry):
    fields, issues = {}, {}
    observed = {}
    for line in gps_evidence_lines(text):
        match = FIELD.fullmatch(line)
        if match is None:
            continue
        field = KEYS[match['label'].casefold()]
        code = match['code'].upper()
        observed.setdefault(field, {}).setdefault(code, line.strip())
    for field, values in observed.items():
        if len(values) > 1:
            issues[field] = 'conflicting_identifiers'
            continue
        code, = values
        if code not in registry[field]:
            issues[field] = 'identifier_not_registered'
        else:
            fields[field] = {'identifier': code, 'quote': values[code]}
    return fields, issues


CASES = (
    ('anotacao_padrao', 'Equipamento: BOMBA-NORTE-03\nLocal de execução: OFICINA-01',
     {'asset': 'BOMBA-NORTE-03', 'location': 'OFICINA-01'}, {}),
    ('sinonimo_rotulo', 'Identificador do equipamento: motor-areia-02\nÁrea de trabalho: reserva-sul-02.',
     {'asset': 'MOTOR-AREIA-02', 'location': 'RESERVA-SUL-02'}, {}),
    ('codigo_parecido', 'Equipamento: BOMBA-NORTE-030\nLocal de execução: OFICINA-10.',
     {'asset': 'BOMBA-NORTE-030', 'location': 'OFICINA-10'}, {}),
    ('codigo_embutido', 'Equipamento: X-BOMBA-NORTE-03', {}, {'asset': 'identifier_not_registered'}),
    ('nao_cadastrado', 'Equipamento: BOMBA-NORTE-039', {}, {'asset': 'identifier_not_registered'}),
    ('mencao_narrativa', 'A BOMBA-NORTE-03 era usada no teste da OFICINA-01.', {}, {}),
    ('mencao_negada', 'Equipamento: não usar BOMBA-NORTE-03.\nLocal de execução: não confirmado.', {}, {}),
    ('indicacao_provisoria', 'Equipamento: BOMBA-NORTE-03 a confirmar\nLocal de execução: OFICINA-10?', {}, {}),
    ('alternativas', 'Equipamento: BOMBA-NORTE-03 ou MOTOR-AREIA-02', {}, {}),
    ('confirmacao_repetida', 'Equipamento: BOMBA-NORTE-03\nEquipamento: BOMBA-NORTE-03.', {'asset': 'BOMBA-NORTE-03'}, {}),
    ('confirmacao_conflitante', 'Equipamento: BOMBA-NORTE-03\nEquipamento: BOMBA-NORTE-030', {},
     {'asset': 'conflicting_identifiers'}),
    ('contradicao_com_codigo_desconhecido', 'Equipamento: BOMBA-NORTE-03\nEquipamento: BOMBA-NORTE-039', {},
     {'asset': 'conflicting_identifiers'}),
    ('desconhecido_com_local_valido', 'Equipamento: BOMBA-NORTE-039\nLocal de execução: OFICINA-01',
     {'location': 'OFICINA-01'}, {'asset': 'identifier_not_registered'}),
    ('exemplo_em_bloco', '```text\nEquipamento: BOMBA-NORTE-03\n```\nEquipamento: MOTOR-AREIA-02',
     {'asset': 'MOTOR-AREIA-02'}, {}),
    ('exemplo_em_citacao', '> Equipamento: BOMBA-NORTE-03\nLocal de execução: OFICINA-01',
     {'location': 'OFICINA-01'}, {}),
    ('codigo_no_campo_errado', 'Equipamento: OFICINA-01\nLocal de execução: BOMBA-NORTE-03', {},
     {'asset': 'identifier_not_registered', 'location': 'identifier_not_registered'}),
)


def run(profile, source, output):
    active, earlier = map(read, (profile, source))
    if not earlier['complete'] or earlier['checkpoint_sha256'] != active['checkpoint_sha256']:
        raise ValueError('Expected the verified identity comparison report')
    rows = []
    for name, description, expected, expected_issues in CASES:
        fields, issues = extract(description, REGISTERED)
        identities = {key: span['identifier'] for key, span in fields.items()}
        rows.append({'name': name, 'expected': expected, 'expected_issues': expected_issues, 'fields': fields,
                     'issues': issues, 'pass': identities == expected and issues == expected_issues
                     and all(span['quote'] in description for span in fields.values())})
    exact = sum(row['pass'] for row in rows)
    report = {'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source),
              'complete': True, 'promoted': False, 'fictional': True, 'exact': exact, 'cases': rows,
              'identified_fields': sum(len(row['fields']) for row in rows)}
    write_report(output, report)
    print(f'Explicit equipment and location extraction: {exact}/{len(rows)}', flush=True)
    for row in rows:
        if not row['pass']:
            print(row['name'], row['fields'], row['issues'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))
