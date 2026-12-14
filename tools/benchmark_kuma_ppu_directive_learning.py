"""Compare few-shot adaptation to fictional contract directives with Kuma's frozen encoder."""

from argparse import ArgumentParser
from pathlib import Path
from random import Random

import torch
from torch.nn import functional as F

from kuma_native.contract_conversation import question_vector
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


LABELS = ('obligation', 'prohibition', 'context')
TRAIN = {
    'bombas': ('É obrigatório monitorar a bomba leste.', 'É proibido acionar a bomba oeste.',
               'A bomba oeste foi acionada ontem.', 'Use sempre o medidor da bomba leste.',
               'Não utilizar a bomba oeste durante o ensaio.', 'A bomba leste veio da oficina.'),
    'arquivo': ('O serviço deve preservar as pastas no armário azul.', 'Não guardar as fitas na gaveta vermelha.',
                'O armário azul consta do inventário.', 'Guardar obrigatoriamente as fitas em caixa neutra.',
                'Fica vedado descartar as etiquetas do arquivo.', 'As etiquetas foram refeitas na última revisão.'),
    'câmara': ('A filmagem deverá ocorrer na sala norte.', 'É vedada a filmagem da antecâmara.',
               'A sala norte tem dois acessos.', 'O suporte de parede é o equipamento exigido.',
               'É proibido montar a câmera no tripé antigo.', 'O tripé antigo ficou na sala de ensaio.'),
    'balança': ('É obrigatória a aferição em bancada nivelada.', 'Não aferir as massas no corredor.',
                'O corredor abrigou a balança no ano passado.', 'Deverá ser empregado o padrão de cinco quilos.',
                'A balança portátil não pode ser usada neste serviço.', 'A balança portátil foi entregue na terça.'),
    'filtro': ('O serviço exige o filtro padrão da linha um.', 'O filtro provisório não deve ser instalado.',
               'O filtro provisório chegou com a remessa.', 'O técnico deverá registrar a troca na ficha de inspeção.',
               'Não registrar a troca na ficha de teste.', 'A ficha de teste tem três colunas.'),
}
RETENTION = {
    'telhado': ('É obrigatório fotografar cada calha.', 'É proibido pisar no painel translúcido.',
                'O painel translúcido foi trocado no ano passado.'),
    'biblioteca': ('O serviço deve usar a mesa de restauro.', 'Não guardar os mapas no armário antigo.',
                   'O armário antigo consta do catálogo.'),
}
SUPPORT = {
    'amostras': ('A execução deve ocorrer no galpão sul.', 'Fica proibida a coleta no galpão norte.',
                 'O galpão norte possui uma bancada de pedra.'),
    'luminárias': ('Empregar obrigatoriamente o testador da oficina central.', 'Não realizar o ensaio no corredor.',
                   'O ensaio de ontem ocorreu no corredor.'),
    'embalagem': ('A caixa rígida é de uso obrigatório.', 'É vedada a reutilização do lacre aberto.',
                  'O lacre antigo costuma deixar uma marca azul.'),
}
QUERY = {
    'amostras': ('Somente a bancada do galpão sul atende ao requisito de coleta.',
                 'Em hipótese alguma recolher amostras no galpão norte.', 'A coleta passada ocorreu no galpão norte.',
                 'Para realizar o serviço, usar a peneira de aço do galpão sul.',
                 'Sob nenhuma circunstância utilizar a peneira de madeira.', 'A peneira de madeira ficou no almoxarifado.'),
    'luminárias': ('A realização do ensaio se restringe à oficina central.',
                   'Excluir o corredor dos locais autorizados para o ensaio.', 'O corredor foi vistoriado antes do ensaio.',
                   'O serviço fica condicionado ao uso do testador portátil.',
                   'O testador portátil não será admitido na conferência final.', 'O testador portátil tem um cabo verde.'),
    'embalagem': ('A embalagem terá de ser fechada com lacre numerado.', 'O lacre aberto está fora das opções autorizadas neste lote.',
                  'O último lote usou lacres de cor azul.', 'É indispensável acomodar as peças em caixa rígida.',
                  'A caixa cedida pela fiscalização fica excluída da operação.', 'A caixa cedida pela fiscalização chegou vazia.'),
}


def update(weight, task, steps, *, replay=None, replay_weight=0.):
    features, labels = task
    for _ in range(steps):
        with torch.enable_grad():
            current = weight.detach().requires_grad_(True)
            loss = F.cross_entropy(features @ current, labels)
            if replay is not None:
                old_features, old_labels = replay
                previous = F.cross_entropy(old_features @ current, old_labels)
                loss = loss.lerp(previous, replay_weight)
            gradient, = torch.autograd.grad(loss, current)
        weight = weight - 1.5 * gradient
    return weight


def train(tasks, width, *, reptile):
    weight = torch.zeros((width, len(LABELS)))
    for epoch in range(24):
        order = Random(231 + epoch).sample(list(tasks), len(tasks))
        if reptile:
            endpoints = [update(weight, tasks[name], 4) for name in order]
            weight = weight.lerp(torch.stack(endpoints).mean(0), .7)
        else:
            for name in order:
                weight = update(weight, tasks[name], 4)
    return weight


def run(profile, output, *, replay_report=None):
    active = read(profile)
    partitions = (TRAIN, RETENTION, SUPPORT, QUERY)
    texts = [text for partition in partitions for family in partition.values() for text in family]
    if len(texts) != len(set(texts)) or set(QUERY) != set(SUPPORT) or set(TRAIN) & set(QUERY):
        raise ValueError('Training, support, query and retention sentences must be distinct')
    encoder = UnifiedKuma.from_profile(profile, active).view('encoder')
    vectors = {}
    with encoder.lock, encoder.model.active(encoder.role), torch.inference_mode():
        for text in texts:
            mean = F.normalize(question_vector(encoder.model, text).chunk(2)[0], dim=0).cpu()
            vectors[text] = torch.cat((mean, mean.new_ones(1)))

    def batch(texts):
        return torch.stack([vectors[text] for text in texts]), torch.arange(len(texts)) % len(LABELS)

    batches = {name: batch(texts) for name, texts in TRAIN.items()}
    replay_texts = tuple(text for examples in TRAIN.values() for text in examples[:len(LABELS)])
    replay = batch(replay_texts) if replay_report is not None else None
    results = {}
    replay_results = {}
    for method in ('sequential', 'reptile'):
        weights = train(batches, len(vectors[texts[0]]), reptile=method == 'reptile')
        path = output.with_name(f'diretivas-{method}.pt')
        torch.save(weights, path)
        adapted = {name: update(weights, batch(examples), 4) for name, examples in SUPPORT.items()}
        metrics = {}
        for split, families in (('query', QUERY), ('retention', RETENTION)):
            rows = []
            for family, examples in families.items():
                for index, sentence in enumerate(examples):
                    expected = LABELS[index % len(LABELS)]
                    vector = vectors[sentence]
                    predictions = {origin: LABELS[int((vector @ state).argmax())]
                                   for origin, state in {'base': weights, **adapted}.items()}
                    rows.append({'family': family, 'sentence': sentence, 'expected': expected, 'predictions': predictions})
            summary = {origin: sum(row['predictions'][origin] == row['expected'] for row in rows)
                       for origin in ('base', *adapted)}
            if split == 'query':
                summary['within'] = sum(row['predictions'][row['family']] == row['expected'] for row in rows)
                summary['cross'] = sum(row['predictions'][origin] == row['expected']
                                       for row in rows for origin in adapted if origin != row['family'])
            metrics[split] = {'total': len(rows), 'correct': summary, 'rows': rows}
        results[method] = {'weights': {'path': path.name, 'sha256': file_hash(path)}, 'metrics': metrics}
        print(method, {key: value['correct'] for key, value in metrics.items()}, flush=True)
        if replay is not None:
            replay_results[method] = compare_replay(weights, batch, vectors, replay, metrics)
    write_report(output, {'complete': True, 'promoted': False, 'fictional': True,
                          'checkpoint_sha256': active['checkpoint_sha256'], 'labels': LABELS,
                          'trainable_parameters': len(vectors[texts[0]]) * len(LABELS),
                          'training_updates_per_method': len(TRAIN) * 24 * 4, 'local_updates': 4,
                          'train': TRAIN, 'support': SUPPORT, 'results': results})
    if replay_report is not None:
        write_report(replay_report, {'complete': True, 'promoted': False, 'fictional': True,
                                    'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(output),
                                    'replay_cases': dict(zip(replay_texts, LABELS * len(TRAIN), strict=True)),
                                    'results': replay_results})


def compare_replay(weights, batch, vectors, replay, metrics):
    results = {}
    for fraction in (.125, .25, .5):
        adapted = {family: update(weights, batch(examples), 4, replay=replay, replay_weight=fraction)
                   for family, examples in SUPPORT.items()}
        query = metrics['query']['rows']
        retained = metrics['retention']['rows']
        rows = []
        for split, cases in (('query', query), ('retention', retained)):
            for case in cases:
                predictions = {family: LABELS[int((vectors[case['sentence']] @ state).argmax())]
                               for family, state in adapted.items()}
                rows.append({'split': split, 'sentence': case['sentence'], 'family': case['family'],
                             'expected': case['expected'], 'predictions': predictions})
        held, previous = rows[:len(query)], rows[len(query):]
        within = sum(row['predictions'][row['family']] == row['expected'] for row in held)
        cross = sum(answer == row['expected'] for row in held for family, answer in row['predictions'].items()
                    if family != row['family'])
        retention = {family: sum(row['predictions'][family] == row['expected'] for row in previous) for family in adapted}
        results[str(fraction)] = {'within': within, 'cross': cross, 'retention': retention, 'rows': rows}
    print('Replay:', {fraction: {key: value for key, value in scores.items() if key != 'rows'}
                      for fraction, scores in results.items()}, flush=True)
    return results


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('profile', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--replay-report', type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
