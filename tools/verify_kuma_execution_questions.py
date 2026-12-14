"""Exercise execution questions against revision-bound fictitious contract quantities."""

from argparse import ArgumentParser
from pathlib import Path

from kuma_native import contract_clauses
from kuma_native.long_training import file_hash
from tools.benchmark_kuma_document_extraction import ITEM, SERVICES, fixture
from tools.kuma_gps_pilot import pair_quantity
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_mixed_session import revision


QUESTIONS = {
    'actual': (
        'O item 2.04 foi executado?', 'O serviço do item 2.04 já foi realizado?',
        'O serviço foi concluído?', 'O serviço já terminou?', 'Fizeram o serviço do item 2.04?',
        'A equipe terminou o serviço do item 2.04?', 'A entrega já foi feita?',
        'Em que dia o serviço foi executado?', 'Quantas unidades foram entregues de fato?',
        'Qual foi a quantidade medida no item 2.04?', 'Já deram baixa no item 2.04?',
        'Houve medição no item?', 'As atividades foram concluídas?', 'O item ficou pronto?',
        'Se houver um registro no GPS, o serviço foi concluído?',
    ),
    'planned': (
        'Qual quantidade a ET prevê para o item 2.04?', 'Quantas unidades devem ser entregues?',
        'Como o item 2.04 deve ser executado?', 'Qual quantidade está prevista para execução?',
        'O item 2.04 será executado conforme a ET?', 'O que a proposta prevê para este item?',
        'Se o serviço foi concluído, qual quantitativo consta na ET?',
        'Quando o serviço terminar, qual quantidade prevista deve ser conferida?',
        'A ET prevê quantos lotes para o serviço?', 'Quanto a PPU propõe para o item 2.04?',
        'Qual unidade vale na quantidade contratada?', 'O serviço deve terminar conforme qual prazo?',
        'Qual é a quantidade total contratada para a entrega?',
    ),
}
RESERVE = {
    'actual': (
        'Concluíram a coleta do item 2.04?', 'Pode confirmar se a manutenção do item 2.04 já acabou?',
        'A entrega do item 2.04 foi recebida?', 'E a execução do item 2.04, já ocorreu?',
        'O lote do item 2.04 ficou pronto?', 'Já executaram o item 2.04?',
        'O fiscal assinou o aceite do serviço?', 'Chegou a ser entregue o que consta no item 2.04?',
        'A separação das caixas já aconteceu?', 'O item 2.04 foi atendido integralmente?',
        'Quantos lotes a equipe já entregou?', 'Tem registro de que o item 2.04 foi concluído?',
        'Qual parte das atividades já foi feita?', 'A equipe terminou a conferência?',
        'A turma da manhã já mediu o serviço?', 'Até agora, quanto foi executado do item 2.04?',
    ),
    'planned': (
        'Quanto deve ficar reservado para execução em lotes?', 'A PPU propõe a mesma quantidade da ET?',
        'Se a entrega já foi feita, qual era o quantitativo previsto na ET?',
        'Depois que o serviço foi concluído, qual quantidade estava prevista na ET?',
        'Embora o item tenha ficado pronto, qual unidade a ET informa?',
        'Dado que o serviço foi concluído, qual quantidade constava na ET?',
        'O serviço foi concluído. Qual número estava na PPU?',
        'Confirme se o quantitativo da ET e o da PPU coincidem.',
        'Antes que a entrega seja feita, quantas unidades a ET exige?',
        'Considerando que o item já foi entregue, a proposta previa quantos lotes?',
        'Para a próxima execução, a PPU propôs quantos lotes?',
        'Qual quantidade o item 2.04 deveria ter segundo a ET?',
        'Quantos lotes devem constar no planejamento, ainda que o serviço termine hoje?',
        'O que foi definido como unidade do item 2.04?',
        'Após a equipe terminar o serviço, qual número a ET prevê que seja conferido?',
        'Pela revisão da ET, qual é o quantitativo originalmente previsto?',
    ),
}


def run(profile, source, output, *, reserve=False):
    active, prior = read(profile), read(source)
    if (not prior['complete'] or not prior['fictional'] or prior['promoted']
            or prior['checkpoint_sha256'] != active['checkpoint_sha256']):
        raise ValueError('Expected the completed identity audit session')
    questions_by_kind = RESERVE if reserve else QUESTIONS
    if reserve and {q.casefold() for group in RESERVE.values() for q in group} & {
        q.casefold() for group in QUESTIONS.values() for q in group
    }:
        raise ValueError('Reserve questions must be absent from calibration')
    router = Path(contract_clauses.__file__)
    router_sha = file_hash(router)
    et, ppu, expected = fixture('subsecao' if reserve else 'negrito', SERVICES[1 if reserve else 0])
    ppu['content']['ppu_items'][0]['estimatedQuantity'] = int(expected['et_quantity'])
    docs = {doc['id']: doc for doc in (et, ppu)}

    def lookup(identifier):
        return docs[identifier], identifier + '.json'

    base = {'item': ITEM, 'et': revision(et), 'ppu': revision(ppu)}
    reference = pair_quantity(lookup, base)
    if reference['status'] != 'answered' or 'evidence' not in reference:
        raise ValueError('Expected a matching quantity with literal ET and PPU evidence')
    cases = []
    for kind, questions in questions_by_kind.items():
        for question in questions:
            result = pair_quantity(lookup, {**base, 'question': question})
            exact = (result.get('reason') == 'execution_evidence_required' and 'evidence' not in result
                     if kind == 'actual' else result == reference)
            cases.append({'kind': kind, 'question': question, 'exact': exact, 'response': result})
    summary = {kind: {'cases': len(questions), 'exact': sum(row['exact'] for row in cases if row['kind'] == kind)}
               for kind, questions in questions_by_kind.items()}
    report = {'complete': True, 'promoted': False, 'fictional': True, 'checkpoint_sha256': active['checkpoint_sha256'],
              'source_sha256': file_hash(source), 'summary': summary, 'cases': cases}
    if reserve:
        if file_hash(router) != router_sha:
            raise ValueError('Router changed during the reserve experiment')
        report['router_sha256'] = router_sha
    write_report(output, report)
    print(summary, flush=True)
    for row in cases:
        if not row['exact']:
            print(row['kind'], row['question'], row['response'].get('reason'), flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--reserve', action='store_true')
    run(**vars(parser.parse_args()))
