"""Train a quantity readout while preserving Kuma's existing answer weights."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import random

import torch
from torch import nn
from torch.nn import functional as F

from kuma_native.contract_conversation import question_vector
from kuma_native.grounded_reply import render_reply
from kuma_native.long_training import file_hash
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_decoder_meta import compare_old, old_answers, scores
from tools.train_procedure_staircase import write_report
from tools.train_quantity_actions import GROUPS, TARGETS, case


def dataset(encoder, start, count, split):
    rows = [case(scenario, group, split) for scenario in range(start, start+count) for group in GROUPS]
    x = torch.stack([question_vector(encoder, row.prompt) for row in rows])
    y = torch.tensor([GROUPS.index(row.group) for row in rows])
    return rows, x, y


def update(head, x, y, lr=0.03):
    optimizer = torch.optim.AdamW(head.parameters(), lr=lr)
    optimizer.zero_grad(set_to_none=True)
    F.cross_entropy(head(x), y).backward()
    optimizer.step()


def candidates(width, x, y, seed):
    torch.manual_seed(seed)
    sampler = random.Random(seed)
    sequential = nn.Linear(width, len(GROUPS))
    reptile = deepcopy(sequential)
    # Pair the scenario order and optimizer budget in both arms.
    for _ in range(30):
        fast_models = []
        for scenario in sampler.sample(range(len(x) // len(GROUPS)), 2):
            start = scenario * len(GROUPS)
            batch_x, batch_y = x[start:start+len(GROUPS)], y[start:start+len(GROUPS)]
            fast = deepcopy(reptile)
            update(sequential, batch_x, batch_y)
            update(fast, batch_x, batch_y)
            fast_models.append(fast)
        with torch.no_grad():
            for center, branches in zip(reptile.parameters(), zip(*(m.parameters() for m in fast_models))):
                center.lerp_(torch.stack(branches).mean(0), 0.8)
    return {'sequential': sequential, 'reptile': reptile}


@torch.no_grad()
def decisions(head, data):
    rows, x, y = data
    results = []
    for row, expected, guess in zip(rows, y.tolist(), head(x).argmax(1).tolist()):
        matches = guess == expected
        results.append({'item': row.item, 'expected_group': GROUPS[expected], 'predicted_group': GROUPS[guess],
                        'et_quantity': row.source['et_items'][0]['quantity'],
                        'ppu_quantity': row.source['ppu'][0]['quantity'],
                        'valid': matches, 'approved_without_source': expected == 1 and guess == 0,
                        'answer': render_reply(TARGETS[guess], {'I': row.item}) if matches else None})
    return results


def run(parent, reference, baseline_report, output, *, zero_replay=False):
    output.mkdir(parents=True)
    model = load_adapted(parent, reference).requires_grad_(False)
    old_reference = json.loads(baseline_report.read_text())['baseline']['old']
    _, train_x, train_y = dataset(model, 71000, 16, 'train')
    _, support_x, support_y = dataset(model, 72201, 1, 'validation')
    validation = dataset(model, 72411, 3, 'validation')
    reserved = dataset(model, 75400 if zero_replay else 74000, 6, 'test')
    if zero_replay:
        calibration = [dataset(model, scenario, 1, 'validation')[1:]
                       for scenario in (72320, 72325, 72321)]
        calibration_x, calibration_y = [torch.cat([*group, replay]) for group, replay in
                                         zip(zip(*calibration), (support_x, support_y))]
    report = {'base_sha256': file_hash(parent), 'reference_adapter_sha256': file_hash(reference),
              'training_examples': len(train_y), 'updates_per_arm': 60, 'support_examples': len(support_y),
              'targeted_calibration_examples': 9 if zero_replay else 0,
              'scope': 'Answer selection from verifier facts in fictional contracts. Existing generator frozen.',
              'arms': {}}
    trained = candidates(train_x.shape[1], train_x, train_y, 971)
    uncorrected = {}
    for name, head in trained.items():
        before = decisions(head, validation)
        update(head, support_x, support_y, lr=0.015)
        after = decisions(head, validation)
        report['arms'][name] = {'validation_before_support': before, 'validation_after_support': after}
        if zero_replay:
            uncorrected[name] = deepcopy(head)
            for _ in range(4):
                update(head, calibration_x, calibration_y, lr=0.01)
            after = decisions(head, validation)
            report['arms'][name]['validation_after_zero_replay'] = after
        print(name, 'before and after', scores(before), scores(after), len(after), flush=True)
    key = 'validation_after_zero_replay' if zero_replay else 'validation_after_support'
    selection = max(trained, key=lambda name: scores(report['arms'][name][key]))
    report['selected_by_validation'] = selection
    for name, head in trained.items():
        result = decisions(head, reserved)
        report['arms'][name]['reserved'] = result
        if zero_replay:
            report['arms'][name]['reserved_without_zero_replay'] = decisions(uncorrected[name], reserved)
        print('RESERVED', name, scores(result), len(result), flush=True)
    old = old_answers(model)
    report['old'] = old
    report['old_changes'] = compare_old(old_reference, old)
    report['old_answer_changes'] = [question for question in old if old[question]['answer'] !=
                                    old_reference[question]['answer']]
    report['eligible_for_research'] = (not report['old_changes']['lost']
                                       and all(r['valid'] for r in report['arms'][selection]['reserved']))
    torch.save({'base_sha256': report['base_sha256'], 'adapter_sha256': report['reference_adapter_sha256'],
                'groups': GROUPS, 'method': selection, 'state': trained[selection].state_dict(),
                'eligible_for_research': report['eligible_for_research']}, output/'selector.pt')
    write_report(output/'report.json', report)
    print('RETENTION', scores(old.values()), len(old), 'selected', selection,
          'eligible', report['eligible_for_research'], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('parent', 'reference', 'baseline_report', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--zero-replay', action='store_true')
    args = parser.parse_args()
    torch.set_num_threads(3)
    run(args.parent, args.reference, args.baseline_report, args.output, zero_replay=args.zero_replay)
