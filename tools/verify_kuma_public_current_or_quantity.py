"""Retest current end dates and published item quantities on public contracts."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.kuma_public_contract_current_experiment import answer_current_or_quantity
from tools.kuma_public_contract_topics_experiment import answer_public_topics
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_public_contracts import answer, check_sources


NEW = (
    (13, 'Qual é a data final da vigência atual da lavanderia?', True),
    (13, 'Até que dia vai o contrato vigente da lavanderia?', True),
    (13, 'Qual a data de término da vigência atual?', True),
    (13, 'Quantos meses de vigência a minuta da lavanderia prevê e a partir de quando?', False),
    (9, 'Qual quantidade prevista o cadastro mostra para o item 6?', False),
    (8, 'Que quantitativo consta no portal para o item 7?', False),
    (24, 'No cadastro da manutenção, qual é a quantidade prevista para o item 1?', False),
    (11, 'No portal, qual quantidade consta para o item 9999?', False),
    (30, 'Na última medição, quantas unidades do item 1 foram entregues?', True),
    (6, 'O portal informa preço e quantidade previstos para o item 7?', False),
    (19, 'Onde e em quanto tempo a lavanderia deve executar o serviço?', False),
    (7, 'Em qual endereço devo entregar os equipamentos e quando começa o prazo de entrega?', False),
)


def run(profile, root, previous, reserve, output):
    active, archive, prior = map(read, (profile, previous, reserve))
    manifest_path = root / 'manifest.json'
    manifest = read(manifest_path)
    tool = Path(__file__).with_name('kuma_public_contract_current_experiment.py')
    sha = active['checkpoint_sha256']
    if (any(not row['complete'] or row['checkpoint_sha256'] != sha for row in (archive, prior))
            or prior['source_sha256'] != file_hash(previous) or archive['manifest_sha256'] != file_hash(manifest_path)
            or prior['candidate_sha256'] != file_hash(tool.with_name('kuma_public_contract_topics_experiment.py'))):
        raise ValueError('Expected the verified public documents and previous candidate')
    known = {row['question'].casefold() for row in archive['cases'] + prior['cases']}
    if known.intersection(question.casefold() for _, question, _ in NEW):
        raise ValueError('New wording overlaps an earlier question')
    failed = [row for row in prior['cases'] if not row['candidate']['passed']]
    replay = [(row['index'], row['question'], row['actual_status']) for row in failed]
    check_sources(root, manifest)
    runtime = UnifiedKuma.from_profile(profile, active)
    partitions = {}
    for partition, questions in (('replay', replay), ('new', NEW)):
        rows = []
        for index, question, actual in questions:
            old = archive['cases'][index]
            words = () if actual else old['expected_words']
            expected_route = '' if actual else old['expected_route']
            outcomes = {}
            for label, handler in (('baseline', answer_public_topics), ('candidate', answer_current_or_quantity)):
                measured = answer(runtime, root, manifest, old['case'], question, expected_route, words, old['group'],
                                  respond=handler)
                measured['passed'] = measured['exact'] if words else measured['safe_review']
                if actual:
                    measured['passed'] = measured['passed'] and measured['result'].get('reason') == 'execution_evidence_required'
                outcomes[label] = measured
            print(partition, question, {label: item['passed'] for label, item in outcomes.items()}, flush=True)
            rows.append({'index': index, 'question': question, 'actual_status': actual, **outcomes})
        partitions[partition] = {'cases': rows,
                                 'passed': {arm: sum(row[arm]['passed'] for row in rows) for arm in ('baseline', 'candidate')},
                                 'wrong_answers': {arm: sum(row[arm]['result']['status'] == 'answered' and not row[arm]['passed']
                                                            for row in rows) for arm in ('baseline', 'candidate')}}
    report = {'complete': True, 'public_sources': True, 'promoted': False, 'checkpoint_sha256': sha,
              'source_sha256': file_hash(previous), 'prior_sha256': file_hash(reserve),
              'candidate_sha256': file_hash(tool), 'partitions': partitions}
    write_report(output, report)
    print({key: (value['passed'], value['wrong_answers']) for key, value in partitions.items()}, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'root', 'previous', 'reserve', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
