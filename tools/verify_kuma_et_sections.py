"""Check section routing and supporting excerpts against a fictional ET."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

import torch

from kuma_native.contract_intent import explicit_gps_contract_route
from kuma_native.gps_contract import gps_document_sha256, read_gps_export
from kuma_native.gps_pilot import GpsPilot
from kuma_native.unified import UnifiedKuma
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


QUESTIONS = {
    '1': ('Por que o serviço foi solicitado nesta ET?', 'Qual necessidade justifica a demanda na ET?'),
    '2': ('Qual é o objeto da ET?', 'O que está incluído no escopo desta ET?'),
    '3': ('Quais documentos de referência esta ET informa?', 'Qual revisão do procedimento consta na ET?'),
    '4': ('Quais termos a ET define?', 'O que a ET diz nas definições?'),
    '5': ('Onde será executado o serviço?', 'Qual é o local de execução da ET?'),
    '6': ('Quais atividades estão previstas na ET?', 'Qual a quantidade prevista para o item 1.2?'),
    '7': ('Quais são os requisitos técnicos desta ET?', 'Que requisitos técnicos a ET exige para as entregas?'),
    '8': ('Qual é a composição da equipe prevista na ET?', 'Quais funções a ET exige na equipe?'),
    '9': ('Qual é o prazo de execução da ET?', 'Qual duração foi estabelecida para a prestação?'),
    '10': ('A ET permite subcontratação?', 'Que condições de subcontratação a ET estabelece?'),
    '11': ('Qual é o critério de medição do item 1.1?', 'Como será medido o item 1.2?'),
    '12': ('Quais são as obrigações da contratada nesta ET?', 'O que a contratada deve entregar segundo a ET?'),
    '13': ('Quais são as obrigações da Petrobras nesta ET?', 'O que cabe à Petrobras conforme a ET?'),
}

REPLICATION = {
    '1': ('Qual é o motivo da contratação segundo a ET?', 'Que problema levou à abertura da demanda na ET?'),
    '2': ('O que a ET manda contratar?', 'Qual entrega faz parte do objeto desta especificação técnica?'),
    '3': ('Que norma de referência a especificação técnica indica?', 'Qual revisão da norma está indicada na ET?'),
    '4': ('Que termos são definidos na ET?', 'Como a ET define estojo de guarda?'),
    '5': ('Em que local será prestado o serviço?', 'Onde a equipe deve se apresentar?'),
    '6': ('Que tarefas fazem parte da execução segundo a ET?', 'Quantos lotes a ET prevê para o item 4.01?'),
    '7': ('Quais exigências técnicas constam na ET?', 'Que padrão técnico de entrega a ET estabelece?'),
    '8': ('Quais profissionais a ET exige na equipe?', 'Quem precisa compor a equipe segundo a ET?'),
    '9': ('Em quanto tempo o serviço tem de ser concluído?', 'Qual é o período de execução registrado na ET?'),
    '10': ('É possível subcontratar parte do serviço segundo a ET?', 'Que limite a ET estabelece para subcontratação?'),
    '11': ('Como será medido o item 4.01?', 'Qual evidência de aceite está prevista para o item 4.2?'),
    '12': ('Que responsabilidades cabem à contratada segundo a ET?', 'Qual entrega fica a cargo da contratada pela ET?'),
    '13': ('Que responsabilidades cabem à Petrobras segundo a ET?', 'O que a Petrobras deve disponibilizar segundo a ET?'),
}


def replication_fixture():
    texts = (
        'É preciso organizar as matrizes tipográficas fictícias para reduzir o manuseio durante a consulta.',
        'Conferir as matrizes de ensaio e preparar o catálogo de estojos. A fabricação de matrizes fica fora do objeto.',
        'Seguir a norma interna fictícia MT-22, revisão 6, adotada para esta demanda.',
        'Estojo de guarda é a caixa numerada destinada às matrizes de um lote.',
        'Local de execução: Reserva técnica fictícia do Pavilhão Âmbar',
        'Item 4.01: Serviço: conferência de matrizes; Unidade: lote; Quantidade: 6\n'
        'Item 4.2: Serviço: preparação do catálogo; Unidade: relatório; Quantidade: 3',
        'O catálogo deve ser entregue em PDF/A com índice pesquisável por caixa.',
        'Designar um técnico de guarda e um catalogador que tenha experiência com acervos tipográficos.',
        'Prazo de execução: 21 dias úteis a partir da liberação do local',
        'A subcontratação da conferência das matrizes é vedada. A diagramação pode ser subcontratada com autorização escrita.',
        'Medição do item 4.01: Unidade: lote; Evento: conferência concluída; Evidência: planilha de caixas; Aceite: vistoria da fiscalização\n'
        'Medição do item 4.2: Unidade: relatório; Evento: protocolo do catálogo; Evidência: recibo do protocolo; Aceite: validação do índice',
        'A contratada deve entregar o catálogo e registrar toda movimentação de caixas.',
        'A Petrobras deve disponibilizar a reserva técnica e indicar o responsável pela vistoria.',
    )
    return {'id': 'et-ficticia-matrizes-tipograficas', 'updated_at': '2026-12-13T16:00:00Z',
            'document_type': 'ET', 'status': 'approved', 'content': {
                'contract_number': 'FICTICIO-MATRIZES',
                'sections': [{'number': str(i), 'status': 'complete', 'content': text} for i, text in enumerate(texts, 1)],
            }}


def run(profile, fixture, output, *, replicate=False):
    settings = read(profile)
    original = replication_fixture() if replicate else read_gps_export(fixture)
    source = original['id'] + '.json' if replicate else fixture.name
    runtime = UnifiedKuma.from_profile(profile, settings)
    conversation = runtime.open_chat(evidence_parts=({}, {}, []))
    conversation.intent_resolver = explicit_gps_contract_route

    def ask(doc, question, *, followup=None):
        return GpsPilot(conversation, lambda _: (doc, source)).answer(
            doc['id'], doc['updated_at'], question, followup=followup,
            expected_document_sha256=gps_document_sha256(doc))

    sections = {row['number']: row['content'] for row in original['content']['sections']}
    cases = []
    for section, questions in (REPLICATION if replicate else QUESTIONS).items():
        for question in questions:
            result = ask(original, question)
            evidence = result.get('evidence', {})
            exact = result['status'] == 'answered' and bool(evidence) and all(
                span['source'] == source and span['ref'] == section and span['quote'] in sections[section]
                for span in evidence.values())
            cases.append({'section': section, 'question': question, 'exact': exact, 'result': result})

    pending = deepcopy(original)
    pending['content']['sections'][7]['status'] = 'draft'
    priced = deepcopy(original)
    priced['content']['sections'][6]['content'] = 'O orçamento fictício é de R$ 50,00.'
    other = deepcopy(original)
    other['document_type'] = 'PPU'
    controls = []
    for doc, question, reason in (
        (pending, 'Qual é a composição da equipe prevista na ET?', 'evidence_missing'),
        (priced, 'Quais são os requisitos técnicos desta ET?', 'evidence_missing'),
        (other, 'Qual é o objeto da ET?', 'evidence_missing'),
        (original, 'Qual é o objeto da ET e quais são os requisitos técnicos?', 'ambiguous_question_scope'),
        (original, 'A fiscalização já autorizou a subcontratação na prática?', 'execution_evidence_required'),
    ):
        result = ask(doc, question)
        controls.append({'question': question, 'expected': reason, 'result': result,
                         'exact': result.get('reason') == reason and 'evidence' not in result})
    passed = sum(row['exact'] for row in cases)
    guarded = sum(row['exact'] for row in controls)
    report = {'checkpoint_sha256': settings['checkpoint_sha256'], 'passed': passed, 'cases': cases,
              'controls_passed': guarded, 'controls': controls, 'fixture': original}
    if replicate:
        question = 'Na ET, qual é o significado de estojo de guarda?'
        term = ask(original, question)
        missing = ask(original, 'O que significa estojo térmico na ET?')
        disputed = deepcopy(original)
        disputed['content']['sections'].append({'number': '4.3', 'status': 'complete',
                                                'content': 'Estojo de guarda é o recipiente de transporte.'})
        conflict = ask(disputed, question)
        report['definitions'] = {
            'exact': term.get('evidence', {}).get('4', {}).get('quote') == sections['4'],
            'missing': missing.get('reason') == 'evidence_missing' and 'evidence' not in missing,
            'ambiguous': conflict.get('reason') == 'gps_et_definition_ambiguous' and 'evidence' not in conflict,
            'term': term, 'missing_result': missing, 'ambiguous_result': conflict,
        }
        definition_conflict = conflict
        references = deepcopy(original)
        references['content']['sections'].extend((
            {'number': '3.1', 'status': 'complete', 'content': 'Procedimento MT-220, revisão 12.'},
            {'number': '3.2', 'status': 'draft', 'content': 'Norma MT-22, revisão 7.'},
            {'number': '3.3', 'status': 'complete', 'content': 'Norma MT-24, revisão a confirmar.'},
        ))
        question = 'Qual revisão da norma MT-22 está indicada na ET?'
        exact = ask(references, question)
        unconfirmed = ask(references, 'Qual revisão da norma MT-24 está indicada na ET?')
        absent = ask(references, 'Qual revisão da norma MT-99 está indicada na ET?')
        outside = ask(references, 'Qual é a revisão mais recente no catálogo da norma MT-22 citada na ET?')
        references['content']['sections'].append({'number': '3.4', 'status': 'complete',
                                                  'content': 'Norma MT-22, revisão 8.'})
        conflict = ask(references, question)
        scoped = ask(references, 'Qual revisão da norma MT-22 está indicada na seção 3.4?')
        checks = {
            'correct_code': exact.get('evidence', {}).get('3', {}).get('quote') == sections['3'],
            'missing_code': absent.get('reason') == 'evidence_missing' and 'evidence' not in absent,
            'pending_revision': unconfirmed.get('reason') == 'evidence_missing' and 'evidence' not in unconfirmed,
            'outside_catalog': outside.get('reason') == 'uncertain_question' and 'evidence' not in outside,
            'ambiguous_revision': conflict.get('reason') == 'gps_et_reference_revision_ambiguous' and 'evidence' not in conflict,
            'scoped_revision': scoped.get('evidence', {}).get('3.4', {}).get('quote') == 'Norma MT-22, revisão 8.',
        }
        report['reference_revisions'] = {'checks': checks, 'passed': sum(checks.values()),
                                         'results': [exact, absent, unconfirmed, outside, conflict, scoped]}
        review_checks = {
            'definition_references': [span['ref'] for span in definition_conflict.get('conflicting_references', [])]
            == ['4', '4.3'],
            'definition_prompt': 'seções 4 e 4.3' in definition_conflict['answer'],
            'revision_references': [span['ref'] for span in conflict.get('conflicting_references', [])] == ['3', '3.4'],
            'revision_prompt': 'seções 3 e 3.4' in conflict['answer'],
        }
        report['conflict_clarification'] = {'checks': review_checks, 'passed': sum(review_checks.values())}
        revision_focus = conflict['followup']
        definition_focus = definition_conflict['followup']
        stale = deepcopy(references)
        stale['content']['sections'][-1]['content'] = 'Norma MT-22, revisão 9.'
        replies = {
            'selected_subsection': ask(references, '3.4', followup=revision_focus),
            'selected_parent': ask(references, '3', followup=revision_focus),
            'outside_options': ask(references, '3.2', followup=revision_focus),
            'stale_content': ask(stale, '3.4', followup=revision_focus),
            'selected_definition': ask(disputed, 'na seção 4.3', followup=definition_focus),
            'topic_switch': ask(references, 'Qual é o objeto da ET?', followup=revision_focus),
        }
        accepted = {
            'selected_subsection': replies['selected_subsection'].get('evidence', {}).get('3.4', {}).get('quote')
            == 'Norma MT-22, revisão 8.',
            'selected_parent': set(replies['selected_parent'].get('evidence', {})) == {'3'},
            'outside_options': replies['outside_options'].get('followup') == revision_focus
            and replies['outside_options'].get('reason') == conflict['reason'],
            'stale_content': replies['stale_content'].get('reason') == 'gps_snapshot_mismatch',
            'selected_definition': replies['selected_definition'].get('evidence', {}).get('4.3', {}).get('quote')
            == 'Estojo de guarda é o recipiente de transporte.',
            'topic_switch': set(replies['topic_switch'].get('evidence', {})) == {'2'}
            and 'followup' not in replies['topic_switch'],
        }
        report['conflict_followups'] = {'passed': sum(accepted.values()), 'checks': accepted, 'replies': replies}
    write_report(output, report)
    print(f'ET: {passed}/{len(cases)}. Controls: {guarded}/{len(controls)}.', flush=True)


def main():
    parser = ArgumentParser(description=__doc__)
    for argument in ('profile', 'fixture', 'output'):
        parser.add_argument(argument, type=Path)
    parser.add_argument('--replicate', action='store_true', help='Use the second fictional ET and unseen questions')
    torch.set_num_threads(2)
    run(**vars(parser.parse_args()))


if __name__ == '__main__':
    main()
