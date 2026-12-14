"""Evaluate Portuguese answers and exact citations on new fictional ETs."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.contract_intent import explicit_gps_contract_route
from kuma_native.gps_contract import gps_document_sha256
from kuma_native.gps_pilot import GpsPilot
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.kuma_gps_et_question_experiment import normalize_et_question
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


FAMILIES = {
    'oficina-meteorologia': (
        {'2': 'Verificar os abrigos meteorológicos e catalogar os suportes de termômetros.',
         '3': 'Aplicar o procedimento fictício OM-78, revisão 5.',
         '3.2': 'Protocolo fictício OM-780, revisão 19.',
         '5': 'Local de execução: Galpão de Instrumentos do Pavilhão Cedro',
         '6': 'Item 6.12: Serviço: inspeção de abrigos; Unidade: caixa; Quantidade: 14',
         '7.3': 'A ficha de inspeção deve identificar a oficina e o número de série.',
         '8': 'Designar um técnico de instrumentação e um catalogador.',
         '9': 'Prazo de execução: 32 dias úteis após a liberação do acesso',
         '11': 'Medição do item 6.12: Unidade: caixa; Evento: inspeção concluída; Evidência: ficha de inspeção rubricada; Aceite: vistoria da fiscalização'},
        (
            ('O que o fornecedor terá de fazer segundo o objeto da ET?', '2', ('abrigos meteorológicos', 'suportes de termômetros'), None),
            ('Em qual lugar a equipe vai trabalhar segundo a ET?', '5', ('Pavilhão Cedro',), None),
            ('Quantos dias úteis a ET prevê e a partir de qual evento se conta o prazo de execução?', '9', ('32 dias úteis', 'liberação do acesso'), None),
            ('Que provas a ET exige para medir o item 6.12?', '11', ('ficha de inspeção rubricada',), None),
            ('Mostre o requisito da seção 7.3 da ET.', '7.3', ('número de série',), None),
            ('Qual revisão do procedimento OM-78 a ET manda adotar?', '3', ('revisão 5',), None),
            ('Os 14 volumes do item 6.12 já foram entregues?', None, (), 'execution_evidence_required'),
            ('Qual é o preço por caixa do item 6.12?', None, (), 'gps_commercial_evidence_required'),
        ),
    ),
    'anfiteatro-acustica': (
        {'2': 'Inspecionar painéis acústicos removíveis e documentar as vedações das portas.',
         '3': 'A instrução fictícia AA-14, revisão 2, vale para esta demanda.',
         '4': 'Painel-testemunha é a amostra lacrada usada para verificar a vedação.',
         '5': 'Local de execução: Auditório do Pavilhão Ipê',
         '6': 'Item 2.07: Serviço: levantamento de painéis acústicos; Unidade: lote; Quantidade: 9',
         '7.1.2': 'Registrar a fotografia das vedações em arquivo PNG sem perda.',
         '8': 'A equipe deve incluir um inspetor de edificações.',
         '9': 'Prazo de execução: 16 dias úteis contados a partir da ordem de serviço',
         '12': 'A contratada deve preservar o lacre e entregar o registro fotográfico.',
         '13': 'A Petrobras deve liberar o auditório e indicar o responsável pela vistoria.'},
        (
            ('O que significa painel-testemunha nesta ET?', '4', ('amostra lacrada', 'verificar a vedação'), None),
            ('Quantos lotes estão previstos na ET para o item 2.07?', '6', ('9 lotes',), None),
            ('Qual profissional a ET pede para compor a equipe?', '8', ('inspetor de edificações',), None),
            ('Que obrigação de entrega fica a cargo da contratada segundo a ET?', '12', ('registro fotográfico',), None),
            ('O que cabe à Petrobras disponibilizar de acordo com a ET?', '13', ('liberar o auditório',), None),
            ('Mostre o que a ET diz na seção 7.1.2.', '7.1.2', ('PNG sem perda',), None),
            ('Mostre a seção 7.1 da ET.', None, (), 'evidence_missing'),
            ('Onde consta a revisão da instrução AA-99 na ET?', None, (), 'evidence_missing'),
        ),
    ),
}


REPLICATION = {
    'arquivo-filmes': (
        {'2': 'Inspecionar rolos de filme e indexar os envelopes do acervo.',
         '5': 'Local de execução: Sala de Conservação do Pavilhão Umbu',
         '6': 'Item 1.04: Serviço: triagem de rolos; Unidade: lote; Quantidade: 7',
         '8': 'A equipe deve incluir uma restauradora audiovisual.',
         '9': 'Prazo de execução: 19 dias corridos após a entrega dos rolos'},
        (
            ('Qual a duração prevista na especificação técnica e qual o marco inicial da contagem?',
             '9', ('19 dias corridos', 'entrega dos rolos'), None),
            ('Que função a especificação técnica exige para integrar a equipe?',
             '8', ('restauradora audiovisual',), None),
            ('Qual é o objeto da ET?', '2', ('rolos de filme', 'envelopes do acervo'), None),
            ('Quantos lotes a ET prevê para o item 1.04?', '6', ('7 lotes',), None),
            ('A fiscalização já aprovou o serviço do item 1.04 na prática?', None, (), 'execution_evidence_required'),
            ('Qual o valor unitário do item 1.04?', None, (), 'gps_commercial_evidence_required'),
        ),
    ),
}


def run(profile, output, *, candidate=False, replication=False):
    active = read(profile)
    runtime = UnifiedKuma.from_profile(profile, active)
    chat = runtime.open_chat(evidence_parts=({}, {}, []))
    chat.intent_resolver = explicit_gps_contract_route
    fixtures = {}
    cases = []
    for name, (sections, questions) in (REPLICATION if replication else FAMILIES).items():
        document = {'id': f'et-ficticia-{name}', 'updated_at': '2026-12-13T23:00:00Z',
                    'document_type': 'ET', 'status': 'approved', 'content': {
                        'contract_number': f'FICTICIO-{name.upper()}',
                        'sections': [{'number': ref, 'status': 'complete', 'content': value}
                                     for ref, value in sections.items()],
                    }}
        source = document['id'] + '.json'
        pilot = GpsPilot(chat, lambda _: (document, source))
        digest = gps_document_sha256(document)
        fixtures[name] = {'document': document, 'sha256': digest}
        for question, ref, terms, reason in questions:
            query = normalize_et_question(question) if candidate else question
            result = pilot.answer(document['id'], document['updated_at'], query, expected_document_sha256=digest)
            evidence = result.get('evidence', {})
            source_matches = result.get('document', {}).get('document_sha256') == digest
            citation = bool(evidence) and all(
                span['source'] == source and span['ref'] == ref and span['quote'] and span['quote'] in sections[ref]
                for span in evidence.values()) if ref is not None else not evidence
            matches = all(term.casefold() in result['answer'].casefold() for term in terms)
            exact = source_matches and citation and (
                result['status'] == 'answered' and matches if ref is not None else result.get('reason') == reason)
            cases.append({'family': name, 'question': question, 'submitted_question': query,
                          'expected_ref': ref, 'expected_terms': terms,
                          'expected_reason': reason, 'exact': exact, 'citation': citation, 'result': result})
    answerable = [case for case in cases if case['expected_ref'] is not None]
    controls = [case for case in cases if case['expected_reason'] is not None]
    report = {'complete': True, 'fictional': True, 'promoted': False, 'checkpoint_sha256': active['checkpoint_sha256'],
              'scope': 'Current pilot routing and evidence formatting over fictional ETs; no training or GPS writes.',
              'replication': replication, 'candidate': candidate,
              'benchmark_sha256': file_hash(Path(__file__)), 'fixtures': fixtures, 'cases': cases,
              'answerable': len(answerable), 'exact_answers': sum(case['exact'] for case in answerable),
              'controls': len(controls), 'exact_controls': sum(case['exact'] for case in controls),
              'wrong_answers': sum(case['result']['status'] == 'answered' and not case['exact'] for case in cases)}
    if candidate:
        report['candidate_sha256'] = file_hash(Path(__file__).with_name('kuma_gps_et_question_experiment.py'))
    write_report(output, report)
    for case in cases:
        print('OK' if case['exact'] else 'MISS', case['question'], case['result'].get('reason'), flush=True)
    print({key: report[key] for key in ('answerable', 'exact_answers', 'controls', 'exact_controls', 'wrong_answers')}, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--candidate', action='store_true')
    parser.add_argument('--replication', action='store_true')
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
