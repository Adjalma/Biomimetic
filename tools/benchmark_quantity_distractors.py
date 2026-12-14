"""Measure whether a quantity writer can select the requested item among two verified records."""
import argparse
from dataclasses import dataclass, replace
import json
from pathlib import Path

import torch

from kuma_native.grounded_reply import exact_reply_prefix, render_reply
from kuma_native.long_training import file_hash
from kuma_native.procedure_evidence import WORDING
from tools.benchmark_quantity_branching import learn, measure, new_writer
from tools.benchmark_quantity_curriculum import ACTION, load_parent, validation_cases
from tools.train_conditioned_procedures import cache
from tools.train_procedure_decoder_meta import restore, state
from tools.train_procedure_staircase import write_report


MARKERS = (('I', 'E', 'P'), ('J', 'F', 'R'))
TRAIN_LAYOUTS = (
    'Planilha de conferência de {subject}.\n{first}\n{second}\n'
    'Para o item [{requested}], que ajuste de quantidade deve ser lançado na PPU?',
    'Leia duas linhas verificadas em {subject}:\n{first}\n{second}\n'
    'A equipe está resolvendo a divergência em [{requested}]. Redija a orientação somente dessa linha.',
    'A ET e a PPU de {subject} foram conferidas.\n{first}\n{second}\n'
    'Devolva a instrução de ajuste que corresponde ao identificador [{requested}].',
)
TEST_LAYOUTS = (
    'Quadro de devolução de {subject}.\nO fiscal especificou a linha [{requested}].\n'
    'Dados localizados após a escolha da linha\n{first}\n{second}\n'
    'Que correção deve constar da PPU para a linha selecionada?',
    'Na revisão de {subject}, o pedido se refere ao código [{requested}].\n'
    '{first}\n{second}\nRegistre o ajuste para o código indicado.',
)
UNFAMILIAR = (
    'Memorial de saneamento de {subject}\n{first}\n{second}\n'
    'Pendência que vou encaminhar agora: [{requested}]. Qual deve ser a devolutiva?',
    'Fila de revisão da planilha de {subject}. A ordem dos registros pode variar.\n'
    '{first}\n{second}\nResponda à pendência marcada com [{requested}].',
)


def relabel(text, marker_keys):
    for old, new in zip(MARKERS[0], marker_keys, strict=True):
        text = text.replace(f'[{old}]', f'[{new}]')
    return text


ANSWERS = tuple(tuple(relabel(text, keys) for text in WORDING[ACTION]) for keys in MARKERS)
ACCEPTED = tuple({text.casefold() for text in options} for options in ANSWERS)


@dataclass(frozen=True)
class RequestedItem:
    input: object
    single: object
    selected: int


def paired_cases(seed, split, count, layouts, *, order_offset=0):
    primary = validation_cases(seed, split, count)
    extra = validation_cases(seed + 1000, split, count)
    results = []
    for index, (left, right) in enumerate(zip(primary, extra, strict=True)):
        selected = index % 2
        item = (left, right)[selected]
        requested, et, ppu = MARKERS[selected]
        rows = [f'Item [{identifier}] | Quantidade ET [{reference}] | Quantidade PPU [{proposal}].'
                for identifier, reference, proposal in MARKERS]
        if (index//2 + order_offset) % 2:
            rows.reverse()
        prompt = layouts[index % len(layouts)].format(subject=item.family, first=rows[0], second=rows[1],
                                                       requested=requested) + '\nResposta:'
        fields = {key: item.values[plain] for key, plain in zip((requested, et, ppu), MARKERS[0], strict=True)}
        sample = replace(item, prompt=prompt, target=ANSWERS[selected][(index//2) % 2], values=fields)
        single = replace(item, prompt=(
            f'Revisão de uma PPU de {item.family}.\n'
            'A fonte original informa [E] e a planilha registra [P], em desacordo no item [I].\n'
            'Oriente a equipe com os dados das fontes.\nResposta:'
        ))
        results.append(RequestedItem(sample, single, selected))
    return results


@torch.inference_mode()
def evaluate(model, writer, pairs):
    model.norm = writer
    possible = exact_reply_prefix(ANSWERS[0] + ANSWERS[1])
    records = []
    with writer.activate(ACTION):
        for start in range(0, len(pairs), 12):
            group = pairs[start:start+12]
            drafts = model.generate_many([case.input.prompt for case in group], 150,
                                         valid_utf8=True, prefix_ok=possible)
            for pair, draft in zip(group, drafts, strict=True):
                key = draft.strip().casefold()
                accepted = render_reply(draft, pair.input.values) if key in ACCEPTED[pair.selected] else None
                records.append({'item': pair.single.values['I'], 'requested_marker': MARKERS[pair.selected][0],
                                'outcome': 'verified' if accepted else (
                                    'wrong_item' if key in ACCEPTED[1-pair.selected] else 'review'
                                ), 'answer': accepted, 'draft': draft})
    return records


def count(records):
    return {name: sum(row['outcome'] == name for row in records) for name in ('verified', 'wrong_item', 'review')}


def run(args):
    args.output.mkdir(parents=True, exist_ok=True)
    model, reference, hashes = load_parent(args)
    payload = torch.load(args.validated, weights_only=True, map_location='cpu')
    basis = file_hash(args.initial)
    if (payload['base_sha256'], payload['adapter_sha256'], payload['parent_writer_sha256'], payload['route']) != (
        *hashes, basis, ACTION
    ):
        raise ValueError('The selected old writer does not match the frozen dependencies')
    stable = new_writer(reference, payload['inserted_width'], model)
    stable.load_state_dict(payload['state'], strict=True)
    stable.requires_grad_(False)
    support = [paired_cases(7900000 + index*10000, 'train', 24, (layout,), order_offset=index)
               for index, layout in enumerate(TRAIN_LAYOUTS)]
    test = paired_cases(7940000, 'test', 24, TEST_LAYOUTS, order_offset=1)
    new_support = paired_cases(7950000, 'validation', 4, UNFAMILIAR)
    new_test = paired_cases(7960000, 'test', 12, UNFAMILIAR, order_offset=1)
    retained = validation_cases(7630000, 'test', 12)
    prepared = [cache(model, [pair.input for pair in rows], 'cpu') for rows in support]
    protected_features = cache(model, validation_cases(7970000, 'train', 4), 'cpu')
    adaptation = cache(model, [pair.input for pair in new_support], 'cpu') + protected_features
    protected = measure(model, stable, retained)
    baseline = evaluate(model, stable, test)
    baseline_unfamiliar = evaluate(model, stable, new_test)
    decomposed = measure(model, stable, [row.single for row in test])
    report = {'scope': 'Fictional paired quantity facts, two possible roles and unseen request forms.',
              'base_sha256': hashes[0], 'validated_parent_sha256': file_hash(args.validated),
              'training_examples': sum(map(len, support)), 'main_reserve': len(test), 'new_family_reserve': len(new_test),
              'reference': {'two_items': baseline, 'new_family': baseline_unfamiliar,
                            'target_only': decomposed, 'protected': protected},
              'arms': {}}
    destination = args.output/'report.json'
    write_report(destination, report)
    print('BASELINE', count(baseline), count(baseline_unfamiliar),
          'target-only', sum(bool(row['accepted']) for row in decomposed.values()), flush=True)
    for method in ('sequential', 'reptile'):
        writer = new_writer(stable, 32, model)
        training = learn(model, writer, prepared, episodic=method == 'reptile', rounds=args.rounds)
        measured = evaluate(model, writer, test)
        unfamiliar = evaluate(model, writer, new_test)
        before_update = measure(model, writer, retained)
        parameters = [weight for weight in writer.parameters() if weight.requires_grad]
        origin = state(parameters)
        learn(model, writer, [adaptation], episodic=False, rounds=2)
        adapted = evaluate(model, writer, new_test)
        after_update = measure(model, writer, retained)
        restore(parameters, origin)
        path = args.output/f'{method}.pt'
        torch.save({'parent_sha256': report['validated_parent_sha256'], 'width': 32,
                    'residual': {key: value for key, value in writer.state_dict().items()
                                 if not key.startswith('parent.')}}, path)
        report['arms'][method] = {
            'training': training, 'checkpoint_sha256': file_hash(path), 'two_items': measured,
            'new_family_before': unfamiliar, 'new_family_after_four': adapted,
            'protected_before': before_update, 'protected_after_four': after_update,
            'counts': {'two_items': count(measured), 'new_family_before': count(unfamiliar),
                       'new_family_after_four': count(adapted),
                       'protected_before': sum(bool(row['accepted']) for row in before_update.values()),
                       'protected_after_four': sum(bool(row['accepted']) for row in after_update.values())},
        }
        write_report(destination, report)
        print(method, report['arms'][method]['counts'], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('parent', 'adapter', 'initial', 'validated', 'output'):
        parser.add_argument(option, type=Path)
    parser.add_argument('--rounds', type=int, default=10)
    parser.add_argument('--threads', type=int, default=2)
    args = parser.parse_args()
    if min(args.rounds, args.threads) < 1:
        parser.error('Choose positive rounds and thread count')
    torch.set_num_threads(args.threads)
    run(args)
