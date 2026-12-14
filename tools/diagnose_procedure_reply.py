"""Paired diagnosis of a verified action cue in Kuma's procedural generation."""
import argparse
import json
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.procedure_expert import ProcedureExpert
from kuma_native.procedure_planning import accept_procedure_reply, plan_procedure
from tools.benchmark_growth_meta import merge_adapters
from tools.benchmark_procedure_expert import episode_cache, update
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_decoder_meta import GROUPS, case, restore, state
from tools.train_procedure_staircase import write_report


def verified_plan(row):
    source = row.source
    plan = plan_procedure(source['et_items'], source['ppu'], source['measurement'], row.item,
                          source['technical_text'])
    if plan is None or plan.code != row.code:
        raise ValueError(f'Fixture and verifier disagree for item {row.item}')
    return plan


def match_archived(cases, archived):
    if [(row.item, row.code) for row in cases] != [
            (row['item'], row['expected_code']) for row in archived]:
        raise ValueError('Diagnosis must use the same held-out cases as the original evaluation')


def run(parent, adapter, experiment, output):
    report = json.loads((experiment/'report.json').read_bytes())
    tag = report['decision']['validation_selected_candidate']
    payload = torch.load(experiment/f'{tag}.pt', map_location='cpu', weights_only=True)
    if payload['base_sha256'] != file_hash(parent) or payload['adapter_sha256'] != file_hash(adapter):
        raise ValueError('Checkpoint requires the recorded model and adapter')
    model = merge_adapters(load_adapted(parent, adapter)).requires_grad_(False)
    branch = ProcedureExpert(model.norm, model.cfg.width, payload['rank'], gated=payload['gated'])
    branch.load_state_dict(payload['state'], strict=True)
    model.norm = branch
    eligible = [p for p in branch.parameters() if p.requires_grad]
    start_a = 109501
    first_family = case(start_a, GROUPS[0], 'test', 2).source['et_items'][0]['service']
    start_b = next(i for i in range(110000, 110300)
                   if case(i, GROUPS[0], 'test', 2).source['et_items'][0]['service'] != first_family)
    initial = state(eligible)
    results = []
    for start, archived in zip((start_a, start_b), report['cells'][tag]['reserved']):
        family, support, query, _ = episode_cache(model, start, 'test')
        if family != archived['family']:
            raise ValueError('Unexpected test family')
        match_archived(query, archived['free_after_8'])
        restore(eligible, initial)
        optimizer = torch.optim.AdamW(eligible, lr=0.001)
        for item in support:
            update(branch, model.output, optimizer, item, report['action_weight'])
        with branch.activate():
            for row, previous in zip(query, archived['free_after_8']):
                plan = verified_plan(row)
                prefix = plan.prefix
                generated = model.generate(row.prompt + prefix, 140 - len(prefix.encode()))
                rendered = accept_procedure_reply(plan, prefix + generated)
                results.append({'family': family, 'item': row.item, 'code': row.code,
                                'archived_free_draft': previous['draft'],
                                'archived_free_valid': previous['valid'],
                                'provided_first_word': prefix.strip(), 'guided_draft': prefix + generated,
                                'guided_valid': rendered is not None, 'guided_accepted': rendered})
    result = {'checkpoint': tag, 'baseline_valid': sum(row['archived_free_valid'] for row in results),
              'guided_valid': sum(row['guided_valid'] for row in results), 'total': len(results),
              'scope': 'Matched diagnostic on the same fictional cases; a verified first word is given to the decoder.',
              'rows': results}
    write_report(output, result)
    print('PAIRED', result['baseline_valid'], result['guided_valid'], result['total'], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('parent', 'adapter', 'experiment', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    torch.set_num_threads(4)
    run(args.parent, args.adapter, args.experiment, args.output)
