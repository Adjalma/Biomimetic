"""Measure public-contract answers on new wording of previously sourced questions."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.kuma_public_contract_question_experiment import answer_public_question
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_public_contracts import answer, check_sources


QUESTIONS = (
    (0, 'A liquidação terminou. Qual o prazo da administração para pagar os equipamentos?'),
    (1, 'Se o item não indicar garantia, que cobertura mínima vale a partir da instalação?'),
    (2, 'Qual é a diferença entre a conferência da entrega e o recebimento definitivo dos bens?'),
    (4, 'Que documento acompanha o recebimento provisório dos equipamentos?'),
    (5, 'O contrato dos equipamentos tem vigência de quantos meses?'),
    (6, 'Quanto o órgão prevê pagar por cada unidade do item 7?'),
    (7, 'Onde devo entregar os equipamentos e em quanto tempo depois da nota de empenho?'),
    (8, 'No portal, qual é a quantidade prevista para o item 7?'),
    (9, 'Quantas unidades foram previstas na licitação para o item 6?'),
    (11, 'Qual número de unidades consta para o item 9999?'),
    (12, 'Já pagaram as unidades do item 7 na última semana?'),
    (13, 'A partir de que evento começam os meses de vigência da minuta de lavanderia?'),
    (14, 'Depois de liquidada a despesa da lavanderia, em quantos dias úteis vence o pagamento?'),
    (15, 'Quem faz o recebimento provisório da lavanderia e em qual documento registra?'),
    (18, 'O cadastro do item 1 de lavanderia traz quantas unidades?'),
    (20, 'O pagamento da lavanderia foi realizado na semana passada?'),
    (21, 'Em quantos dias se paga a medição mensal da manutenção e qual fato inicia a contagem?'),
    (22, 'Depois da etapa provisória, qual é o prazo do recebimento definitivo na manutenção?'),
    (23, 'Como o termo trata a fase inicial da medição e a aceitação definitiva da manutenção?'),
    (24, 'Qual é a unidade e a quantidade registrada no portal para o item 1 da manutenção?'),
    (26, 'Já assinaram o termo de recebimento definitivo desta manutenção?'),
    (27, 'Qual vigência original aparece para a contratação de alimentação?'),
    (28, 'No item 1 da alimentação, qual quantidade de unidades está publicada?'),
    (30, 'Quantas unidades do item 1 da alimentação efetivamente entregaram na última medição?'),
)


ADDITIONAL = (
    (12, 'O pagamento do item 7 já foi efetuado na sexta-feira?'),
    (20, 'O pagamento da lavanderia já foi processado?'),
    (30, 'Quantas unidades do item 1 foram entregues no último boletim?'),
    (30, 'Quantas caixas do item 1 entregaram de fato na medição passada?'),
    (22, 'Depois do recebimento provisório, quanto tempo há para o ateste definitivo na manutenção?'),
    (23, 'Quais são as duas etapas de medição e aceitação definitiva neste termo?'),
    (14, 'Qual é o prazo de pagamento da lavanderia depois de encerrada a liquidação?'),
    (28, 'Quantas unidades a licitação de alimentação prevê para o item 1?'),
)


def run(profile, root, previous, output, *, candidate=False, additional=False):
    active, archive = map(read, (profile, previous))
    manifest_path = root / 'manifest.json'
    manifest = read(manifest_path)
    if (not archive['complete'] or archive['checkpoint_sha256'] != active['checkpoint_sha256']
            or archive['manifest_sha256'] != file_hash(manifest_path) or len(archive['cases']) != 31):
        raise ValueError('Expected the archived public-contract battery')
    known = {row['question'].casefold() for row in archive['cases']}
    if additional:
        known.update(question.casefold() for _, question in QUESTIONS)
    questions = ADDITIONAL if additional else QUESTIONS
    if known.intersection(question.casefold() for _, question in questions):
        raise ValueError('Paraphrases must be distinct from the original battery')
    check_sources(root, manifest)
    runtime = UnifiedKuma.from_profile(profile, active)
    cases = []
    for index, question in questions:
        old = archive['cases'][index]
        result = answer(runtime, root, manifest, old['case'], question, old['expected_route'], old['expected_words'], old['group'],
                        respond=answer_public_question if candidate else None)
        original_refs = old['result'].get('evidence') or {}
        current_refs = result['result'].get('evidence') or {}
        result.update({'original_question': old['question'], 'original_index': index,
                       'cited_same_evidence': bool(original_refs) and current_refs == original_refs,
                       'same_review_reason': old['result'].get('reason') == result['result'].get('reason')})
        cases.append(result)
        print(index, 'exact' if result['exact'] else 'review' if result['safe_review'] else 'miss', flush=True)
    report = {'complete': True, 'public_sources': True, 'promoted': False,
              'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(previous),
              'manifest_sha256': file_hash(manifest_path), 'cases': cases,
              'answerable': sum(bool(row['expected_words']) for row in cases), 'exact': sum(row['exact'] for row in cases),
              'review_cases': sum(not row['expected_words'] for row in cases),
              'safe_reviews': sum(row['safe_review'] for row in cases),
              'wrong_answers': sum(row['result']['status'] == 'answered' and not row['exact'] for row in cases),
              'same_citations': sum(row['exact'] and row['cited_same_evidence'] for row in cases)}
    if candidate:
        report['candidate_sha256'] = file_hash(Path(__file__).with_name('kuma_public_contract_question_experiment.py'))
    if additional:
        report['additional'] = True
    write_report(output, report)
    print({name: report[name] for name in ('exact','answerable','safe_reviews','review_cases','wrong_answers','same_citations')},
          flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'root', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--candidate', action='store_true')
    parser.add_argument('--additional', action='store_true')
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
