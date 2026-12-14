"""Evaluate archived directive classifiers with replay on fresh fictional families."""

from argparse import ArgumentParser
from pathlib import Path

import torch
from torch.nn import functional as F

from kuma_native.contract_conversation import question_vector
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_ppu_directive_learning import LABELS, update
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


SUPPORT = {
    'vidraria': ('A limpeza deverá usar a cuba dois.', 'É proibido apoiar os frascos no peitoril.',
                'A cuba dois recebeu uma válvula nova.'),
    'portões': ('Lubrificar obrigatoriamente cada dobradiça do portão leste.', 'O solvente antigo não pode ser aplicado.',
                'O portão leste foi ajustado na sexta.'),
    'jardim': ('O serviço exige a peneira de malha fina.', 'Não armazenar o adubo no anexo baixo.',
               'O anexo baixo tem piso de cimento.'),
}
QUERY = {
    'vidraria': ('A cuba dois fica definida como posto exclusivo para a lavagem.',
                'O peitoril está excluído das superfícies autorizadas para os frascos.',
                'Os frascos apareceram no peitoril na inspeção anterior.',
                'Para etiquetar a vidraria, utilizar o selador de bancada.',
                'Sob nenhuma condição empregar o selador portátil na vidraria.',
                'O selador portátil está em inventário desde março.'),
    'portões': ('A manutenção fica condicionada à aplicação do lubrificante mineral.',
                'É vedado aplicar lubrificante no cabo de comando.', 'O cabo de comando possui uma capa azul.',
                'Somente o cavalete de ferro atende às exigências do ajuste.',
                'Retirar o cavalete de madeira da lista de apoios permitidos.',
                'O cavalete de madeira ainda ocupa um canto da oficina.'),
    'jardim': ('A cobertura terá de ser distribuída com o espalhador estreito.',
               'Em hipótese alguma levar as sobras ao depósito de sementes.',
               'O depósito de sementes foi pintado em outubro.',
               'É indispensável passar a terra pela peneira metálica.',
               'A peneira rasgada fica excluída dos equipamentos disponíveis para o serviço.',
               'Uma peneira rasgada apareceu no relatório de vistoria.'),
}


def run(profile, training, replay, output):
    active, trained, replayed = map(read, (profile, training, replay))
    if (any(not study['complete'] or study['promoted'] or study['checkpoint_sha256'] != active['checkpoint_sha256']
            for study in (trained, replayed)) or replayed['source_sha256'] != file_hash(training)):
        raise ValueError('Expected both archived directive studies')
    archived = next(iter(trained['results'].values()))['metrics']
    prior_text = {text for families in (trained['train'], trained['support']) for texts in families.values() for text in texts}
    prior_text.update(row['sentence'] for split in archived.values() for row in split['rows'])
    fresh = [text for families in (SUPPORT, QUERY) for texts in families.values() for text in texts]
    if (len(set(fresh)) != len(fresh) or prior_text.intersection(fresh) or set(SUPPORT) != set(QUERY)
            or set(SUPPORT) & (trained['train'].keys() | trained['support'].keys())):
        raise ValueError('Fresh families and sentences must be distinct from prior evaluations')
    old = replayed['replay_cases']
    retained = archived['retention']['rows']
    encoder = UnifiedKuma.from_profile(profile, active).view('encoder')
    vectors = {}
    with encoder.lock, encoder.model.active(encoder.role), torch.inference_mode():
        for text in [*fresh, *old, *(row['sentence'] for row in retained)]:
            mean = F.normalize(question_vector(encoder.model, text).chunk(2)[0], dim=0).cpu()
            vectors[text] = torch.cat((mean, mean.new_ones(1)))

    def batch(texts, labels):
        return torch.stack([vectors[text] for text in texts]), torch.tensor([LABELS.index(label) for label in labels])

    support = {name: batch(texts, LABELS) for name, texts in SUPPORT.items()}
    replay_batch = batch(old, old.values())
    query = [{'family': family, 'sentence': text, 'expected': LABELS[index % len(LABELS)]}
             for family, texts in QUERY.items() for index, text in enumerate(texts)]
    results = {}
    for method, record in trained['results'].items():
        source = training.with_name(record['weights']['path'])
        if file_hash(source) != record['weights']['sha256']:
            raise ValueError(f'Archived {method} weights changed')
        weights = torch.load(source, map_location='cpu', weights_only=True)
        states = {'base': weights}
        for family, examples in support.items():
            states[f'{family}/none'] = update(weights, examples, 4)
            states[f'{family}/replay'] = update(weights, examples, 4, replay=replay_batch, replay_weight=.25)
        cases = {}
        for split, rows in (('query', query), ('retention', retained)):
            cases[split] = [{**{key: row[key] for key in ('family', 'sentence', 'expected')},
                             'predictions': {name: LABELS[int((vectors[row['sentence']] @ state).argmax())]
                                             for name, state in states.items()}} for row in rows]
        if any(before['predictions']['base'] != after['predictions']['base']
               for before, after in zip(record['metrics']['retention']['rows'], cases['retention'], strict=True)):
            raise ValueError('The reference retention decisions changed')
        metrics = {}
        for variant in ('base', 'none', 'replay'):
            predictions = [(row, family, row['predictions']['base' if variant == 'base' else f'{family}/{variant}'])
                           for row in cases['query'] for family in support]
            metrics[variant] = {
                'within': sum(answer == row['expected'] for row, family, answer in predictions if row['family'] == family),
                'cross': sum(answer == row['expected'] for row, family, answer in predictions if row['family'] != family),
                'retention': sum(row['predictions']['base' if variant == 'base' else f'{family}/{variant}'] == row['expected']
                                 for row in cases['retention'] for family in support),
                'missed_prohibitions': sum(row['expected'] == 'prohibition' and answer != 'prohibition'
                                            for row, family, answer in predictions if row['family'] == family),
            }
        results[method] = {'metrics': metrics, 'cases': cases}
        print(method, metrics, flush=True)
    write_report(output, {'complete': True, 'promoted': False, 'fictional': True,
                          'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(replay),
                          'replay_fraction': .25, 'local_updates': 4, 'support': SUPPORT,
                          'totals': {'within': len(query), 'cross': len(query) * (len(support) - 1),
                                     'retention': len(retained) * len(support)}, 'results': results})


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'training', 'replay', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
