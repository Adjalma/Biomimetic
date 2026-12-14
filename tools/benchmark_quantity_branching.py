"""Compare shared and specialized quantity repairs descending from a verified writer."""
import argparse
from dataclasses import replace
import json
from pathlib import Path
import random

import torch

from kuma_native.grounded_reply import exact_reply_prefix, render_reply
from kuma_native.long_training import file_hash
from kuma_native.procedure_evidence import WORDING
from kuma_native.procedure_growth import ProcedureGrowth
from kuma_native.promotion import compare_results
from tools.benchmark_quantity_curriculum import ACTION, load_parent, validation_cases
from tools.train_conditioned_procedures import action_update, cache
from tools.train_procedure_decoder_meta import restore, state
from tools.train_procedure_staircase import write_report


TASKS = {
    'saneamento': (
        (
            'Solicitação para saneamento de {subject}.\nEspecificação confirma [E].\n'
            'Quadro da empresa registra [P] para o item [I].\nEmita a orientação para ajustar a PPU.',
            'Devolução para saneamento no item [I]. A ficha de {subject} confirma [E] na ET. '
            'Na proposta consta [P]. Qual a correção que devemos registrar?',
            'Na planilha sob saneamento, a contratada preencheu [P] em [I]. '
            'A especificação de {subject} estabelece [E]. Como corrigir?',
        ),
        (
            'Saneamento da planilha técnica de {subject}. Primeiro registro documentado\n'
            'A ET aprovada estabelece [E]. A proposta incluiu [P].\n'
            'Localize a correção do item [I] e informe os valores encontrados.',
            'Pedido de saneamento.\nIdentificador [I].\nA especificação de {subject} fixa [E]. '
            'Na proposta recebida foi lançado [P].\nO que deve ser ajustado no lançamento?',
            'A equipe de revisão do item [I] marcou divergência para saneamento. '
            'A planilha mostra [P]; o memorial de {subject} confirma [E].\nEscreva a devolutiva técnica.',
        ),
    ),
    'quadro_comparativo': (
        (
            'Item [I], {subject}.\nQUADRO DA PROPONENTE | [P]\n'
            'BASE DE ESPECIFICAÇÃO | [E]\nQual valor deve substituir o registrado na proposta?',
            'Compare os registros de {subject} no item [I].\n'
            'Especificação = [E].\nQuantidade apresentada na PPU = [P].\nQual é o ajuste?',
            'Quadro de verificação do item [I].\nReferência técnica de {subject}: [E].\n'
            'Proposta preenchida: [P].\nEncaminhe a inconsistência para correção.',
        ),
        (
            'QUADRO DE COMPATIBILIZAÇÃO\nLinha [I] | {subject}\n'
            'Proposta registrada: [P]\nQuantidade prescrita na ET: [E]\nIndique a alteração em linguagem natural.',
            'Item de {subject} [I]\nBASE DOCUMENTAL | [E]\nENVIO DA EMPRESA | [P]\n'
            'Qual instrução resolve a diferença na PPU?',
            'Verificação de divergência quantitativa\nITEM [I]\n'
            'Valor proposto [P] | valor da especificação de {subject} [E]\nO que muda na planilha?',
        ),
    ),
    'parecer': (
        (
            'Parecer de conferência de {subject}. Para [I], o quantitativo aprovado soma [E]. '
            'O quantitativo lançado na proposta é [P]. Redija o passo de revisão.',
            'Em diligência sobre o item [I] de {subject}, ficou comprovado que a ET indica [E] '
            'enquanto a linha enviada pela contratada declara [P]. Qual é o próximo passo?',
            'O fiscal requisita nota sobre divergência no item [I]. O documento de {subject} confirma [E] '
            'e a PPU marca [P]. Indique o ajuste sem misturar as origens.',
        ),
        (
            'Trecho de parecer técnico sobre {subject}. No item [I], o memorial certifica [E], '
            'mas a planilha apresentada pelo licitante aponta [P]. Registre a orientação de revisão.',
            'Diligência concluída para o item [I]. A vistoria documental de {subject} confirmou [E] '
            'na ET. A PPU fornecida indica [P]. Qual providência precisa constar do parecer?',
            'Parecer documentado: no item [I] de {subject}, o total protocolado pela proponente foi [P], '
            'mas o instrumento técnico confirma [E]. Escreva a exigência de correção.',
        ),
    ),
    'matriz_de_validacao': (
        (
            'Rastreio da validação do item [I]. Conhecido -> [E] na ET de {subject}; '
            'registrado -> [P] na PPU. Que lançamento corrigir?',
            'Relato de validação de {subject}: número da ET [E], número da PPU [P], item [I]. '
            'Produza a instrução de ajuste.',
        ),
        (
            'Resultado dos controles sobre {subject}\nRef. [I] | etapa aceitação de proposta\n'
            'A proposta atribuiu [P]. O documento de requisitos determina [E].\n'
            'Informe de forma executável o que deve mudar.',
            'Roteiro de validação cruzada. Item [I], {subject}. '
            'Na PPU ficou [P], longe do total [E] que a ET confirma. O que deve ser corrigido?',
            'Matriz de validação de {subject}\nChave do item [I]\n'
            'Quantidade normatizada: [E]. Quantidade lançada pela proposta: [P]. '
            'Escreva a orientação para ajustar a proposta.',
        ),
    ),
}


def cases(task, partition, seed, count):
    layouts = TASKS[task][partition]
    return [replace(case, prompt=layouts[index % len(layouts)].format(subject=case.family) + '\nResposta:')
            for index, case in enumerate(validation_cases(seed, 'train' if partition == 0 else 'test', count))]


def learn(model, writer, batches, *, episodic, rounds):
    parameters = [weight for weight in writer.parameters() if weight.requires_grad]
    rng = random.Random(2240)
    losses = []
    for _ in range(rounds):
        origin = state(parameters)
        endpoints = []
        for batch in rng.sample(batches, len(batches)):
            if episodic:
                restore(parameters, origin)
            optimizer = torch.optim.AdamW(parameters, lr=.0025)
            for _ in range(2):
                losses.append(action_update(writer, model, optimizer, (ACTION, batch), 'cpu'))
            if episodic:
                endpoints.append(state(parameters))
        if episodic:
            restore(parameters, [start.lerp(torch.stack(end).mean(0), .75)
                                 for start, end in zip(origin, zip(*endpoints, strict=True), strict=True)])
    return {'updates': len(losses), 'mean_loss': sum(losses) / len(losses)}


@torch.inference_mode()
def measure(model, writer, examples):
    model.norm = writer
    accepted_prefix = exact_reply_prefix(WORDING[ACTION])
    exact = {text.casefold() for text in WORDING[ACTION]}
    outputs = {}
    with writer.activate(ACTION):
        for start in range(0, len(examples), 12):
            batch = examples[start:start+12]
            drafts = model.generate_many([row.prompt for row in batch], 145, valid_utf8=True,
                                        prefix_ok=accepted_prefix)
            for row, draft in zip(batch, drafts, strict=True):
                correct = draft.strip().casefold() in exact
                outputs[row.values['I']] = {'accepted': render_reply(draft, row.values) if correct else None,
                                            'draft': draft}
    return outputs


def compare(before, after):
    expected = {key: 'verified' if row['accepted'] is not None else 'review' for key, row in before.items()}
    changed = {key: 'verified' if row['accepted'] is not None else 'review' for key, row in after.items()}
    rescued = {key: expected[key] if expected[key] == 'verified' else changed[key] for key in before}
    verified = [key for key,value in expected.items() if value == 'verified']
    identical = sum(before[key]['accepted'] == after[key]['accepted'] for key in verified)
    return {'unrestricted': compare_results(expected, changed, historical_outputs_preserved=identical == len(verified)),
            'verified_fallback': compare_results(expected, rescued, historical_outputs_preserved=True),
            'previous_wording_identical_before_fallback': identical}


def new_writer(parent, width, model):
    torch.manual_seed(4421)
    return ProcedureGrowth(parent, model.cfg.width, width, (ACTION,)).eval()


def run(args):
    args.output.mkdir(parents=True, exist_ok=True)
    model, stable, checksums = load_parent(args)
    payload = torch.load(args.validated, weights_only=True, map_location='cpu')
    if (payload['base_sha256'], payload['adapter_sha256'], payload['parent_writer_sha256'], payload['route']) != (
        *checksums, file_hash(args.initial), ACTION
    ):
        raise ValueError('The validated writer must share the frozen model, adapter and reference')
    parent = new_writer(stable, payload['inserted_width'], model)
    parent.load_state_dict(payload['state'], strict=True)
    parent.requires_grad_(False)
    tasks = tuple(TASKS)[:-1]
    unfamiliar = tuple(TASKS)[-1]
    replay = cache(model, validation_cases(7830000, 'train', 4), 'cpu')
    train = {name: cache(model, cases(name, 0, 7800000 + 100*idx, 8), 'cpu') + replay
             for idx, name in enumerate(tasks)}
    reserve = {name: cases(name, 1, 7810000 + 100*idx, 9) for idx, name in enumerate(TASKS)}
    reserve['previous'] = validation_cases(7630000, 'test', 12)
    correction = cache(model, cases(unfamiliar, 0, 7820000, 4), 'cpu') + replay
    report = {'baseline_sha256': file_hash(args.validated), 'base_sha256': checksums[0],
              'train_tasks': list(tasks), 'new_task': unfamiliar, 'support_per_training_task': 8,
              'replay_examples': 4, 'matched_trainable_parameters': 3*model.cfg.width*36,
              'reserve_counts': {name: len(rows) for name, rows in reserve.items()}, 'arms': {}}
    reference = {name: measure(model, parent, rows) for name, rows in reserve.items()}
    report['reference'] = reference
    destination = args.output/'report.json'
    write_report(destination, report)
    for method in ('sequential', 'reptile', 'split'):
        outputs, training = {}, {}
        if method == 'split':
            writers = {name: new_writer(parent, 12, model) for name in tasks}
            for name, writer in writers.items():
                training[name] = learn(model, writer, [train[name]], episodic=False, rounds=args.rounds)
            for name, examples in reserve.items():
                outputs[name] = measure(model, writers.get(name, parent), examples)
        else:
            writer = new_writer(parent, 36, model)
            training['shared'] = learn(model, writer, list(train.values()), episodic=method == 'reptile',
                                       rounds=args.rounds)
            outputs = {name: measure(model, writer, rows) for name, rows in reserve.items()}
            writers = {'shared': writer}
        transfers = {}
        if method != 'split':
            weights = [value for value in writer.parameters() if value.requires_grad]
            original = state(weights)
            transfers['before'] = outputs[unfamiliar]
            learn(model, writer, [correction], episodic=False, rounds=2)
            transfers['after_four'] = measure(model, writer, reserve[unfamiliar])
            transfers['protected_after'] = measure(model, writer, reserve['previous'])
            restore(weights, original)
        summaries = {name: compare(reference[name], rows) for name, rows in outputs.items()}
        checkpoint = args.output/f'{method}.pt'
        torch.save({'basis': report['baseline_sha256'], 'width': 12 if method == 'split' else 36,
                    'branches': {name: {key: tensor for key, tensor in module.state_dict().items()
                                        if not key.startswith('parent.')}
                                 for name, module in writers.items()}}, checkpoint)
        report['arms'][method] = {'training': training, 'outcomes': summaries, 'reserved': outputs,
                                  'few_shot_transfer': transfers, 'checkpoint_sha256': file_hash(checkpoint)}
        write_report(destination, report)
        print(method, {name: row['verified_fallback']['candidate_correct'] for name, row in summaries.items()},
              flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('parent', 'adapter', 'initial', 'validated', 'output'):
        parser.add_argument(option, type=Path)
    parser.add_argument('--rounds', type=int, default=8)
    parser.add_argument('--threads', type=int, default=2)
    args = parser.parse_args()
    if min(args.rounds, args.threads) < 1:
        parser.error('Choose positive rounds and thread count')
    torch.set_num_threads(args.threads)
    run(args)
