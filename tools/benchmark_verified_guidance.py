"""Recheck first-word guidance on new, fictional ET/PPU families."""
import argparse
from dataclasses import replace
from pathlib import Path

import torch

from kuma_native.beam_decoding import beam_drafts
from kuma_native.long_training import file_hash
from kuma_native.procedure_expert import ProcedureExpert
from kuma_native.procedure_planning import accept_procedure_reply, complete_verified_procedure, plan_procedure
from tools.benchmark_growth_meta import merge_adapters
from tools.benchmark_procedure_expert import combine, family_cases, pool, update
from tools.train_conditioned_procedures import FINDING_TEXT
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_decoder_meta import FINDINGS, GROUPS, case, old_answers, restore, state
from tools.train_procedure_staircase import FAMILIES, checked, write_report


def plan(row):
    source = row.source
    decision = plan_procedure(source['et_items'], source['ppu'], source['measurement'], row.item,
                              source['technical_text'])
    if decision is None or decision.code != row.code:
        raise ValueError(f'Unexpected audit fixture: {row.item}')
    return decision


def new_words(row):
    return replace(row, prompt=row.prompt.replace(FINDINGS[row.group][2], FINDING_TEXT[row.group][2], 1))


@torch.inference_mode()
def answer_pair(model, row, decision):
    raw = model.generate(row.prompt, 145)
    free_valid, _ = checked(row, raw)
    verified = decision.prefix
    guided = verified + model.generate(row.prompt + verified, 145 - len(verified.encode()))
    accepted = accept_procedure_reply(decision, guided)
    return {'item': row.item, 'code': row.code,
            'free_valid': free_valid, 'free_draft': raw,
            'guided_valid': accepted is not None, 'guided_draft': guided, 'guided_answer': accepted}


@torch.inference_mode()
def cascade_reply(model, row, decision, *, valid_utf8):
    def generate(prompt, length):
        return model.generate(prompt, length, valid_utf8=valid_utf8)

    result = complete_verified_procedure(decision, row.prompt, generate)
    return {'item': row.item, 'code': row.code, 'first_word_valid': result['status'] == 'answered'
            and result['attempts'] == 1, 'cascade_valid': result['status'] == 'answered',
            'attempts': result['attempts'], 'answer': result['answer']}


@torch.inference_mode()
def compare_beams(model, row, decision, width):
    greedy = model.generate(row.prompt, 145, valid_utf8=True)
    drafts = beam_drafts(model, row.prompt, 145, width=width)
    accepted = [accept_procedure_reply(decision, draft.text) for draft in drafts]
    first_supported = next((index for index, value in enumerate(accepted, 1) if value), None)
    return {'item': row.item, 'code': row.code, 'greedy_valid': accept_procedure_reply(decision, greedy) is not None,
            'first_beam_valid': first_supported == 1, 'any_beam_valid': first_supported is not None,
            'valid_rank': first_supported, 'greedy': greedy, 'beams': [draft.text for draft in drafts]}


def run(parent, adapter, checkpoint, output, *, per_family, start_from=260000, cascade=False, valid_utf8=False,
        beams=0):
    output.mkdir(parents=True)
    data = torch.load(checkpoint, map_location='cpu', weights_only=True)
    if data['base_sha256'] != file_hash(parent) or data['adapter_sha256'] != file_hash(adapter):
        raise ValueError('The model and adapter must match the archived expert')
    model = merge_adapters(load_adapted(parent, adapter)).requires_grad_(False)
    expert = ProcedureExpert(model.norm, model.cfg.width, data['rank'], gated=data['gated'])
    expert.load_state_dict(data['state'], strict=True)
    model.norm = expert
    eligible = [p for p in expert.parameters() if p.requires_grad]
    weights = state(eligible)
    starts = {}
    for index in range(start_from, start_from + 500):
        first = case(index, GROUPS[0], 'test', 2)
        family = first.source['et_items'][0]['service']
        starts.setdefault(family, index)
        if len(starts) == len(FAMILIES['test']):
            break
    baseline = old_answers(model)
    report = {'base_sha256': file_hash(parent), 'expert_sha256': file_hash(checkpoint), 'start': start_from,
              'scope': 'Independent fictional cases. Guided modes receive the verified action.', 'cascade': cascade,
              'valid_utf8': valid_utf8 or bool(beams), 'beam_width': beams,
              'historical_reference': baseline, 'families': []}
    for start in starts.values():
        family, rows = family_cases(start, 8+per_family*4, 'test', 2)
        support, query = rows[:8], [new_words(row) for row in rows[8:]]
        if {x.item for x in support} & {x.item for x in query}:
            raise ValueError('Overlapping support and query')
        features = pool(model, support)
        restore(eligible, weights)
        optimizer = torch.optim.AdamW(eligible, lr=0.001)
        for i in range(0, 8, 2):
            step = combine([features[row.prompt] for row in support[i:i+2]])
            update(expert, model.output, optimizer, step, 0.8)
        with expert.activate():
            if beams:
                keys = ('greedy_valid', 'first_beam_valid', 'any_beam_valid')
                pair = [compare_beams(model, row, plan(row), beams) for row in query]
            elif cascade:
                keys = ('first_word_valid', 'cascade_valid')
                pair = [cascade_reply(model, row, plan(row), valid_utf8=valid_utf8) for row in query]
            else:
                keys = ('free_valid', 'guided_valid')
                pair = [answer_pair(model, row, plan(row)) for row in query]
        write_report(output/'report.json', {**report, 'families': [*report['families'], {'family': family, 'cases': pair}]})
        report['families'].append({'family': family, 'cases': pair})
        print(family, len(pair), *(sum(p[k] for p in pair) for k in keys), flush=True)
    restore(eligible, weights)
    historical = old_answers(model)
    report['historical_identical'] = all(historical[q]['draft'] == r['draft'] for q, r in baseline.items())
    write_report(output/'report.json', report)
    print('HISTORICAL', report['historical_identical'], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('parent','adapter','checkpoint','output'):
        parser.add_argument(arg,type=Path)
    parser.add_argument('--per-family',type=int,default=3)
    parser.add_argument('--start',type=int,default=260000)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--cascade',action='store_true')
    mode.add_argument('--beams',type=int,choices=range(2,9),default=0)
    parser.add_argument('--valid-utf8',action='store_true')
    args=parser.parse_args()
    torch.set_num_threads(4)
    run(args.parent,args.adapter,args.checkpoint,args.output,per_family=args.per_family,
        start_from=args.start,cascade=args.cascade,valid_utf8=args.valid_utf8,beams=args.beams)
