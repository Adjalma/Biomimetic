"""Cross actual FFN growth and Reptile in a matched Kuma adaptation pilot."""
import argparse
from dataclasses import asdict
from pathlib import Path

import torch
from torch.nn import functional as F

from kuma_native.growth import expand, parameter_count, proposed_parameters
from kuma_native.long_training import file_hash
from kuma_native.model import ByteCodec
from tools.train_grounded_contract_reply import examples
from tools.train_natural_contract_qa import LowRank, load_adapted, tensors
from tools.train_procedure_decoder_meta import (
    GROUPS, batches, case, compare_old, old_answers, restore, scores, state, train, train_episode,
)
from tools.train_procedure_staircase import evaluate, write_report

SEED = 73612


@torch.no_grad()
def merge_adapters(model):
    """Merge the recovery adapter so both morphologies start with its knowledge."""
    modules = [(name, module) for name, module in model.named_modules() if isinstance(module, LowRank)]
    for name, module in modules:
        owner, _, attr = name.rpartition('.')
        module.base.weight.add_(module.up.weight @ module.down.weight)
        setattr(model.get_submodule(owner), attr, module.base)
    return model


@torch.no_grad()
def distribution(model, rows):
    x, y = tensors([(row.prompt, row.target) for row in rows], 'cpu')
    model.eval()
    logits = model(x)
    expected = y != -100
    return {'loss_per_byte': float(F.cross_entropy(logits[expected], y[expected])),
            'examples': len(rows)}


@torch.no_grad()
def same_function(a, b):
    return {'max_absolute_logit_delta': float((a - b).abs().max()),
            'greedy_token_agreement': float((a.argmax(-1) == b.argmax(-1)).float().mean()),
            'within_tolerance': bool(torch.allclose(a, b, atol=2e-5, rtol=2e-5))}


@torch.no_grad()
def teacher_targets(model, steps):
    result = {}
    for _, replay in steps:
        if replay not in result:
            x, y = tensors([replay], 'cpu')
            result[replay] = F.softmax(model(x)[0, y[0] != -100].float() / 2., dim=-1)
    return result


@torch.no_grad()
def ablate_growth(model, original_hidden, rows):
    columns = model.blocks[-1].down.weight[:, original_hidden:]
    saved = columns.clone()
    intact = distribution(model, rows)
    try:
        columns.zero_()
        muted = distribution(model, rows)
    finally:
        columns.copy_(saved)
    return {'intact': intact, 'new_columns_muted': muted,
            'change_when_muted': muted['loss_per_byte'] - intact['loss_per_byte']}


def run(parent, adapter, output, delta):
    output.mkdir(parents=True)
    torch.manual_seed(SEED)
    model = load_adapted(parent, adapter)
    replay = list(dict.fromkeys(examples(multi_fact=True)))
    plan = batches(range(81100, 81104), 'train', 0, replay, 975)
    plan += batches(range(81104, 81106), 'train', 1, replay, 190)
    support = batches((82210,), 'validation', 2, replay, 1117)[0]
    query = [case(82211 + i, g, 'validation', 2) for i in range(2) for g in GROUPS]
    reserved = [case(83321, group, 'test', 2) for group in GROUPS]
    probe = torch.tensor([[ByteCodec.bos, *ByteCodec.encode(query[0].prompt)]])
    with torch.no_grad():
        adapter_logits = model(probe)
    control = merge_adapters(model)
    expanded = expand(control, delta, proposed_parameters(control, delta))
    with torch.no_grad():
        control_logits = control(probe)
        expanded_logits = expanded(probe)
    comparisons = {'merge': same_function(adapter_logits, control_logits),
                   'expansion': same_function(control_logits, expanded_logits)}
    if not all(row['within_tolerance'] for row in comparisons.values()):
        raise ValueError(f'Function-preservation probe failed: {comparisons}')

    report = {'checkpoint_sha256': file_hash(parent), 'reference_adapter_sha256': file_hash(adapter), 'seed': SEED,
              'control': {'config': asdict(control.cfg), 'parameters': parameter_count(control)},
              'expanded': {'config': asdict(expanded.cfg), 'parameters': parameter_count(expanded)},
              'initial_equivalence': comparisons,
              'training_updates_per_cell': sum(len(steps) for steps in plan),
              'support_examples': sum(len(rows) for rows, _ in support),
              'trained_component': 'Down-projection of the final FFN block, all columns in each morphology.',
              'scope': 'Fictional verified cases, one seed and limited updates on CPU.',
              'cells': {}}
    print('ARCHITECTURES', report['control']['parameters'], report['expanded']['parameters'],
          'logits', comparisons, flush=True)
    write_report(output/'report.json', report)
    old_reference = old_answers(control)
    report['old_reference'] = old_reference
    report['component_baseline'] = {'validation_distribution': distribution(control, query),
                                    'reserved_free': evaluate(control, reserved)}
    write_report(output/'report.json', report)
    targets = teacher_targets(control, [step for episode in plan for step in episode] + support)
    for morphology, network in (('control', control), ('expanded', expanded)):
        network.requires_grad_(False)
        network.blocks[-1].down.weight.requires_grad_(True)
        parameters = [network.blocks[-1].down.weight]
        initial = state(parameters)
        for method in ('sequential', 'reptile'):
            restore(parameters, initial)
            train(network, parameters, plan, targets, reptile=method == 'reptile')
            trained = state(parameters)
            doses = [distribution(network, query)]
            for step in support:
                train_episode(network, parameters, [step], targets, 0.00055)
                doses.append(distribution(network, query))
            reserved_answers = evaluate(network, reserved)
            retention = old_answers(network)
            old_changes = compare_old(old_reference, retention)
            row = {'query_at_support_counts': {str(i * 2): dose for i, dose in enumerate(doses)},
                   'reserved_free': reserved_answers, 'retention': retention, 'old_changes': old_changes,
                   'pre_support_weight_delta_l2': float((trained[0] - initial[0]).norm())}
            if morphology == 'expanded':
                row['added_projection_l2_before_support'] = float(trained[0][:, control.cfg.hidden:].norm())
                row['added_projection_l2_after_support'] = float(parameters[0][:, control.cfg.hidden:].detach().norm())
                row['ablation_after_support'] = ablate_growth(network, control.cfg.hidden, query)
            torch.save({'config': asdict(network.cfg), 'parent_sha256': report['checkpoint_sha256'],
                        'reference_adapter_sha256': report['reference_adapter_sha256'],
                        'state': {'final_ffn_down': trained[0]}, 'method': method, 'seed': SEED},
                       output/f'{morphology}-{method}.pt')
            report['cells'][f'{morphology}_{method}'] = row
            print(morphology, method, [round(d['loss_per_byte'], 4) for d in doses],
                  'reserved', scores(reserved_answers), len(reserved),
                  'retained', scores(retention.values()), len(retention), flush=True)
            write_report(output/'report.json', report)
    report['architecture_eligible'] = {}
    for method in ('sequential', 'reptile'):
        larger = report['cells'][f'expanded_{method}']
        smaller = report['cells'][f'control_{method}']
        report['architecture_eligible'][method] = (
            not larger['old_changes']['lost']
            and all(larger['query_at_support_counts'][dose]['loss_per_byte']
                    <= smaller['query_at_support_counts'][dose]['loss_per_byte'] for dose in ('0', '2', '4'))
            and larger['query_at_support_counts']['4']['loss_per_byte']
            < min(smaller['query_at_support_counts']['4']['loss_per_byte'],
                  report['component_baseline']['validation_distribution']['loss_per_byte'])
            and scores(larger['reserved_free']) >= max(scores(smaller['reserved_free']),
                                                        scores(report['component_baseline']['reserved_free']))
        )
    write_report(output/'report.json', report)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('parent', 'adapter', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--extra-hidden', type=int, default=64)
    args = parser.parse_args()
    torch.set_num_threads(4)
    run(args.parent, args.adapter, args.output, args.extra_hidden)
