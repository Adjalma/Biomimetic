"""Replay a fictional GPS demand with explicit evidence and a simulated human review."""

import json
import re
from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path
from time import perf_counter

from kuma_native.document_evidence import DocumentReview
from kuma_native.gps_contract import gps_document_sha256
from kuma_native.gps_interview import next_interview_question
from kuma_native.gps_interview_checkpoint import save_interview_checkpoint
from kuma_native.gps_interview_et_draft import draft_et_from_interview
from kuma_native.gps_ppu_draft import draft_gps_ppu
from kuma_native.gps_workflow import audit_gps_workflow


REQUEST = ('Preciso contratar treinamento presencial no Centro Alfa, com conclusão em 60 dias úteis após a ordem de serviço. '
           'Serão 8 turmas de Excel de 16 horas, 6 turmas de Power BI de 20 horas e 4 turmas de SQL de 16 horas. '
           'Material, avaliação e certificados fazem parte das turmas. O transporte dos participantes fica fora. '
           'O aceite exige lista de presença assinada, avaliação registrada e certificados entregues. '
           'Prepare a Especificação Técnica e a Planilha de Preços Unitários e confira as duas.')
REPLIES = {
    'intro': 'A contratação atende à necessidade de capacitar a equipe na análise de dados.',
    'references': 'Aplica-se o Plano Interno de Capacitação Alfa, revisão 2, disponibilizado aos fornecedores.',
    'definitions': 'Turma é o grupo de participantes que recebe o conteúdo integral de um dos três cursos.',
    'requirements': 'Cada curso deve incluir exercícios práticos e material digital acessível.',
    'team': 'Os instrutores devem comprovar experiência no conteúdo do curso que ministrarem.',
    'subcontracting': 'A subcontratação das atividades de instrução não é permitida.',
    'contractor_obligations': 'A contratada deve fornecer instrutores, material, avaliações e certificados.',
    'petrobras_obligations': 'A contratante deve fornecer a sala e informar a lista de participantes.',
}
STAMP = '2026-12-18T12:00:00Z'
IDENTITY = 'gps-ficticio-capacitacao'


def version(document):
    return {'expected_id': document['id'], 'expected_updated_at': document['updated_at'],
            'expected_document_sha256': gps_document_sha256(document), 'source': document['id']}


def seed_from_request(request):
    """Fixture-only transcription using literal wording and regexes from this case."""
    quantities = re.findall(r'(\d+) turmas de ([\w ]+?) de (\d+) horas', request)
    common = {
        'objectDescription': '. '.join(request.split('. ')[:4]) + '.',
        'serviceLocation': re.search(r'no (Centro Alfa)', request)[1],
        'serviceDuration': re.search(r'em (\d+ dias úteis após a ordem de serviço)', request)[1],
    }
    proof = re.search(r'O aceite exige ([^.]+)', request)[1]
    activities = []
    criteria = []
    for i, (quantity, course, hours) in enumerate(quantities, 1):
        activities.append(f'Item 6.{i}: Serviço: treinamento presencial em {course}, {hours} horas por turma; '
                          f'Unidade: TURMA; Quantidade: {quantity}')
        activities.append(f'Exclusão do item 6.{i}: transporte dos participantes')
        criteria.append(f'Medição do item 6.{i}: Unidade: TURMA; Evento: conclusão da turma; '
                        f'Evidência: {proof}; Aceite: apresentação dos três comprovantes informados')
    common['activities'] = '\n'.join([*activities, 'Material, avaliação e certificados integram as respectivas turmas.'])
    common['measurement'] = '\n'.join(criteria)
    return common, quantities


def run(output):
    output.mkdir(parents=True, exist_ok=True)
    started = perf_counter()
    phase = started
    common, quantities = seed_from_request(REQUEST)
    fields = {field: {'confirmed': {'value': value, 'source': 'pedido fictício transcrito e confirmado'}}
              for field, value in common.items()}
    state = {'fields': fields, 'checklist': [*common, *REPLIES]}
    turns = []
    for _ in REPLIES:
        decision = next_interview_question(fields, state['checklist'])['action']
        field = decision['field']
        assert decision['action'] == 'request_missing' and field not in fields
        fields[field] = {'confirmed': {'value': REPLIES[field], 'source': 'resposta fictícia confirmada'}}
        turns.append({'field': field, 'question': decision['question'], 'answer': REPLIES[field]})
    assert next_interview_question(fields, state['checklist'])['action']['action'] == 'ready_for_review'
    path = output / 'entrevista.json'
    receipt = save_interview_checkpoint(path, state, interview_id=IDENTITY, revision=1)
    times = {'transcricao_fixture_e_entrevista': round((perf_counter()-phase)*1000, 2)}
    phase = perf_counter()
    et = draft_et_from_interview(path, interview_id=IDENTITY, revision=1, expected_sha256=receipt['sha256'],
                                 et_id=f'{IDENTITY}-et', et_updated_at=STAMP, contract_number='FICT-001',
                                 include_all_sections=True)
    assert not et['pending'] and len(et['provenance']) == len(et['document']['content']['sections']) == 13
    times['minuta_et'] = round((perf_counter()-phase)*1000, 2)
    phase = perf_counter()
    original = et['document']
    try:
        draft_gps_ppu(original, et_version=version(original), ppu_id='fict-ppu', ppu_updated_at=STAMP)
    except DocumentReview as error:
        assert str(error) == 'gps_document_unapproved'
    else:
        raise AssertionError('A PPU aceitou uma ET sem revisão')
    approved = deepcopy(original)
    approved['status'] = 'approved'
    for section in approved['content']['sections']:
        section['status'] = 'approved'
    ppu = draft_gps_ppu(approved, et_version=version(approved), ppu_id='fict-ppu', ppu_updated_at=STAMP)
    lines = ppu['document']['content']['ppu_items']
    assert len(lines) == len(quantities) == 3 and not ppu['pending']
    for i, (row, (quantity, course, hours)) in enumerate(zip(lines, quantities, strict=True), 1):
        assert (row['itemNumber'], row['quantity'], row['unit']) == (f'6.{i}', quantity, 'turmas')
        assert course in row['description'] and f'{hours} horas' in row['description']
        assert row['sourceSection6Excerpt'] in approved['content']['sections'][5]['content'].splitlines()
    classes = sum(int(item[0]) for item in quantities)
    hours = sum(int(item[0])*int(item[2]) for item in quantities)
    assert (classes, hours) == (18, 312)
    times['revisao_simulada_e_ppu'] = round((perf_counter()-phase)*1000, 2)
    phase = perf_counter()

    def audit(proposal):
        return audit_gps_workflow(approved, proposal, et_version=version(approved),
                                  ppu_version=version(proposal['document']))

    clean = audit(ppu)
    assert clean['status'] == 'checks_passed' and not clean['findings'] and len(clean['sections_present']) == 13
    assert all(item['status'] == 'matched_quantity' and item['measurement']['acceptance']['ref'] == '11'
               for item in clean['items'])
    times['auditoria_tecnica'] = round((perf_counter()-phase)*1000, 2)
    phase = perf_counter()
    altered = deepcopy(ppu)
    altered['document']['content']['ppu_items'][1]['quantity'] = '7'
    review = audit(altered)
    finding, = review['findings']
    assert review['status'] == 'review' and (finding['code'], finding['item']) == ('quantity_conflict', '6.2')
    assert review['items'][0] == clean['items'][0] and review['items'][2] == clean['items'][2]
    times['auditoria_controle_erro'] = round((perf_counter()-phase)*1000, 2)
    total = round((perf_counter()-started)*1000, 2)
    report = {'request': REQUEST, 'transcription': 'script específico do cenário, sem inferência',
              'approval': 'simulada', 'turns': turns, 'sections_with_evidence': len(et['provenance']),
              'ppu_linked_rows': len(lines), 'classes': classes, 'class_hours': hours,
              'technical_audit_findings': len(clean['findings']), 'control': finding, 'ms': times, 'total_ms': total}
    for name, content in (('et', et), ('et-revisada-simulada', approved), ('ppu', ppu),
                          ('auditoria', clean), ('jornada', report)):
        (output/f'{name}.json').write_text(json.dumps(content, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    run(parser.parse_args().output)
