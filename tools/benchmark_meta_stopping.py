"""Select a balanced adaptation budget on calibration and test it on a new ET/PPU layout."""
import argparse
from copy import deepcopy
from itertools import product
from pathlib import Path

import torch
from torch.nn import functional as F

from kuma_native.long_training import file_hash
from tools.benchmark_growth_meta import merge_adapters
from tools.benchmark_raw_action_meta import collect, encode, tensorize, train, update
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_staircase import write_report


OPTIONS = ((0, 0.), *product((4, 8), (0.12, 0.30, 0.55)))


def alternative_layout(families):
    return {
        family: [(action, prompt.replace('Conferência de', 'Objeto da revisão técnica:')
                  .replace('No registro da ET:', 'Na especificação técnica recebida:')
                  .replace(' na folha PPU.', ' no registro da planilha técnica.')
                  .replace(', total ', ', quantitativo declarado '))
                 for action, prompt in cases]
        for family, cases in families.items()
    }


def adapt(initial, support, config):
    dose, rate = config
    model = deepcopy(initial)
    for start in range(0, dose, 4):
        update(model, tensorize(support[start:start+4]), lr=rate)
    return model


@torch.no_grad()
def score(model, query):
    features, labels = tensorize(query)
    result = model(features)
    return int((result.argmax(1) == labels).sum()), len(labels), float(F.cross_entropy(result, labels))


def cross_validated(initial, support, prior):
    # Both halves have all four actions. Use one complete case for each check.
    options = [(0, 0.)] + [(4, rate) for rate in (0.12, 0.30, 0.55)]
    halves = (support[:4], support[4:])

    def evaluate(config):
        metrics = [score(adapt(initial, given, config), checked)
                   for given, checked in (halves, halves[::-1])]
        distance = abs(config[1] - prior[1])
        return sum(row[0] for row in metrics), -sum(row[2] for row in metrics), -distance, -config[0]

    return max(options, key=evaluate)


def outcome(initial, tasks, config, *, adaptive=False):
    result = {}
    for family, rows in tasks.items():
        support, query = rows[:8], rows[8:]
        chosen = cross_validated(initial, support, config) if adaptive else config
        hit, total, loss = score(adapt(initial, support, chosen), query)
        result[family] = {'correct': hit, 'total': total, 'loss': loss, 'adaptation': list(chosen)}
    return result


def totals(results):
    return sum(row['correct'] for row in results.values()), sum(row['total'] for row in results.values()), \
        sum(row['loss'] for row in results.values())


def run(parent, adapter, output, *, device, rounds):
    output.mkdir(parents=True)
    model = merge_adapters(load_adapted(parent, adapter)).requires_grad_(False).to(device).eval()
    train_rows = encode(model, collect(5410000, 'train', 4), device, batch_size=16)
    print('META STOPPING TRAIN', sum(map(len, train_rows.values())), flush=True)
    calibrate = encode(model, collect(5420000, 'validation', 6), device, batch_size=16)
    held_out = alternative_layout(collect(5430000, 'test', 10))
    test = encode(model, held_out, device, batch_size=16)
    report = {'base_sha256': file_hash(parent), 'adapter_sha256': file_hash(adapter),
              'train_cases': sum(map(len, train_rows.values())), 'device': device,
              'scope': 'Different fictional ET/PPU layout. At most eight labels, in balanced groups of four.',
              'seeds': []}
    for seed in (117, 149, 181):
        trained = train(train_rows, seed, rounds)
        arms = {}
        for name, head in trained.items():
            options = [(config, outcome(head, calibrate, config)) for config in OPTIONS]

            def selection(entry):
                config, ratings = entry
                correct, _, loss = totals(ratings)
                return correct, -loss, -config[0]

            selected, metrics = max(options, key=selection)
            policies = {'without_adaptation': outcome(head, test, (0, 0.)),
                        'fixed_four': outcome(head, test, (4, 0.30)),
                        'fixed_eight': outcome(head, test, (8, 0.30)),
                        'calibrated': outcome(head, test, selected),
                        'support_cross_validation': outcome(head, test, selected, adaptive=True)}
            arms[name] = {'calibrated_option': selected, 'calibration': metrics, 'reserved': policies}
            print('META STOPPING', seed, name, selected, {key: totals(rows)[:2] for key, rows in policies.items()},
                  flush=True)
        report['seeds'].append({'seed': seed, 'arms': arms})
        write_report(output/'report.json', report)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('parent', 'adapter', 'output'):
        parser.add_argument(arg, type=Path)
    parser.add_argument('--rounds', type=int, default=100)
    parser.add_argument('--device', choices=('cpu','cuda'), default='cpu')
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error('Training budget must be positive')
    torch.set_num_threads(4 if args.device == 'cpu' else 2)
    run(args.parent, args.adapter, args.output, device=args.device, rounds=args.rounds)
