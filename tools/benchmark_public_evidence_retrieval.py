"""Check transfer of the fictional source ranker to numbered PNCP clauses."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import random

import torch

from kuma_native.contract_clauses import numbered_clauses
from kuma_native.long_training import file_hash
from kuma_native.research_sources import Passage, search
from tools.benchmark_evidence_retrieval_meta import Ranker, accuracy, encode_data
from tools.benchmark_growth_meta import merge_adapters
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_staircase import write_report


QUERIES = (
    ('ufsm-equipment', 'ufsm-equipment-0.txt', 5, '7.16', '10 (dez) dias úteis',
     ('Terminou a liquidação da despesa. Em quanto tempo sai o pagamento?',
      'Que prazo o órgão tem para pagar depois de encerrar a liquidação?')),
    ('ufsm-equipment', 'ufsm-equipment-0.txt', 3, '5.3', '12 (doze) meses',
     ('Quando o item do equipamento omite a garantia, qual cobertura deve prevalecer?',
      'Qual a garantia técnica mínima e a partir de quando ela corre?')),
    ('ufsm-equipment', 'ufsm-equipment-0.txt', 4, '7.1', 'no ato da entrega',
     ('Qual documento acompanha a primeira conferência dos bens na entrega?',
      'O que o fiscal exige no recebimento inicial, antes do definitivo?')),
    ('ufsm-equipment', 'ufsm-equipment-0.txt', 4, '7.3', 'qualidade e quantidade',
     ('Como a equipe confirma em definitivo que os materiais entregues estão certos?',
      'Que checagens e termo encerram o recebimento dos bens?')),
    ('ufsm-laundry', 'ufsm-laundry-minuta.txt', 2, '2.1', '24 (vinte e quatro) meses',
     ('Por quanto tempo o contrato inicial de lavanderia fica valendo a partir da assinatura?',
      'Onde começa a contar a duração da contratação de lavanderia?')),
    ('ufsm-laundry', 'ufsm-laundry-0.txt', 3, '7.1', 'pelos fiscais',
     ('Na lavanderia, o primeiro recebimento fica com quem e com qual registro?',
      'Que termo os fiscais fazem no aceite inicial do serviço?')),
    ('jfrj-maintenance', 'jfrj-maintenance-0.txt', 32, '7.4.1', '30 (trinta) dias',
     ('No contrato de manutenção, quando começa a contar o prazo da fatura mensal?',
      'Quanto tempo a administração tem para pagar após aceitar a medição em definitivo?')),
    ('jfrj-maintenance', 'jfrj-maintenance-0.txt', 31, '7.3.3', '10 (dez) dias corridos',
     ('Depois da etapa provisória, em quanto tempo a fiscalização fecha o aceite final?',
      'Qual a regra de contagem para encerrar a medição em definitivo?')),
    ('jfrj-maintenance', 'jfrj-maintenance-0.txt', 31, '7.3.1', 'medição mensal',
     ('Em que momento do ciclo mensal é feito o primeiro recebimento da manutenção?',
      'Qual é o marco previsto para o recebimento provisório de cada medição?')),
)


def build(public):
    official = json.loads((public/'manifest.json').read_text())
    datasets, sources = {}, {}
    for index, (notice, filename, page, clause, expected_words, questions) in enumerate(QUERIES):
        origin = public/filename
        uri = official[notice]['sources']['document']
        digest = file_hash(origin)
        original = official[notice]['files_sha256'].get(filename)
        if original is not None and original != digest:
            raise ValueError(f'Public attachment changed for {notice}')
        excerpts = [Passage('pncp', f'Anexo {notice}', f'{uri}#pagina-{p}-clausula-{ref}', p,
                            ' '.join(quote.split())) for p, ref, quote in numbered_clauses(origin.read_text())
                    if 30 <= len(quote) <= 1100]
        matching = [x for x in excerpts if x.line == page and x.reference.endswith(f'-clausula-{clause}')]
        if len(matching) != 1 or expected_words.casefold() not in matching[0].text.casefold():
            raise ValueError(f'Expected citation {clause} missing from {filename}')
        gold, = matching
        for version, question in enumerate(questions):
            others = [x for x in excerpts if x != gold and gold.text not in x.text]
            hard = [Passage(**result) for result in search(question, others, 5)]
            filler = [p for p in others if p not in hard and abs(p.line-page) <= 2]
            rng = random.Random(68991 + index*2 + version)
            sample = [gold, *hard, *rng.sample(filler, min(len(filler), 7-len(hard)))]
            rng.shuffle(sample)
            label = sample.index(gold)
            key = f'{notice}/{clause}/{version}'
            datasets[key] = (sample, [[(question, label)]])
            sources[key] = {'question': question, 'expected': asdict(gold), 'source_sha256': digest,
                            'candidates': [asdict(entry) for entry in sample], 'answer_verified': expected_words}
    return datasets, sources


def run(args):
    data, sources = build(args.public)
    archived = json.loads((args.archive/'report.json').read_text())
    hashes = file_hash(args.parent), file_hash(args.adapter)
    if hashes != (archived['base_sha256'], archived['adapter_sha256']):
        raise ValueError('Public transfer requires the same Kuma used to train the ranker')
    model = merge_adapters(load_adapted(args.parent, args.adapter)).requires_grad_(False).eval()
    vectors = encode_data(model, data)
    report = {'scope': 'Official PNCP clauses ranked without adapting on the test documents.',
              'base_sha256': hashes[0], 'adapter_sha256': hashes[1], 'cases': sources,
              'lexical': {}, 'arms': {}}
    for label, (entries, questions) in data.items():
        (question, target), = questions[0]
        chosen = search(question, entries, 1)
        report['lexical'][label] = bool(chosen and chosen[0]['reference'] == entries[target].reference)
    for name in archived['arms']:
        if not name.startswith('shared_'):
            continue
        path = args.archive/f'{name}.pt'
        checkpoint = torch.load(path, weights_only=True, map_location='cpu')
        if file_hash(path) != archived['arms'][name]['sha256']:
            raise ValueError(f'Ranker weights changed for {name}')
        ranker = Ranker(checkpoint['width'], checkpoint['channels'], checkpoint['separate_sources']).eval()
        ranker.load_state_dict(checkpoint['state'], strict=True)
        outcomes = {label: accuracy(ranker, rows[0]) for label, rows in vectors.items()}
        report['arms'][name] = {'correct': sum(row['correct'] for row in outcomes.values()),
                               'average_rank_inverse': sum(row['mrr'] for row in outcomes.values())/len(outcomes),
                               'by_question': outcomes, 'checkpoint_sha256': file_hash(path)}
        write_report(args.output, report)
    print('PUBLIC SOURCE TRANSFER', sum(report['lexical'].values()), len(sources),
          {key: item['correct'] for key, item in report['arms'].items()}, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('parent', 'adapter', 'archive', 'public', 'output'):
        parser.add_argument(option, type=Path)
    args = parser.parse_args()
    torch.set_num_threads(1)
    run(args)
