"""Verify a second quantity writer without replacing earlier accepted answers."""
import argparse
from dataclasses import replace
import json
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.promotion import compare_results
from tools.benchmark_public_quantity_growth import build, known_items, score
from tools.benchmark_quantity_branching import measure
from tools.benchmark_quantity_curriculum import load_parent, validation_cases
from tools.benchmark_quantity_holdout_series import FORMATS, HARD, load_candidate
from tools.train_procedure_staircase import write_report


def cases(seed, amount, layouts):
    return [replace(row, prompt=layouts[index % len(layouts)].format(family=row.family) + '\nResposta:')
            for index,row in enumerate(validation_cases(seed,'test',amount))]


def replay_fictitious(model, stable, candidate, cohort):
    before = measure(model,stable,cohort)
    retry = [row for row in cohort if before[row.values['I']]['accepted'] is None]
    after = before | measure(model,candidate,retry) if retry else dict(before)
    return before,after


def replay_public(model, stable, candidate, cohort):
    before = score(model,stable,cohort)['rows']
    needs = {f"{row['notice']}/{row['item']}" for row in before if not row['correct']}
    retry = [(note,meta) for note,meta in cohort if f"{meta['notice']}/{meta['item']}" in needs]
    updated = {f"{row['notice']}/{row['item']}":row for row in score(model,candidate,retry)['rows']} if retry else {}
    result = {f"{row['notice']}/{row['item']}":row for row in before}
    return result,result | updated


def metrics(before, after, *, public=False):
    evidence = 'answer' if public else 'accepted'
    original = {key:'verified' if value[evidence] is not None else 'review' for key,value in before.items()}
    candidate = {key:'verified' if value[evidence] is not None else 'review' for key,value in after.items()}
    unchanged = all(before[key] == after[key] for key in before if original[key] == 'verified')
    return compare_results(original,candidate,historical_outputs_preserved=unchanged)


def run(args):
    model, fixed, checksums = load_parent(args)
    stable = load_candidate(args,model,fixed,checksums,args.validated)
    alternate = load_candidate(args,model,fixed,checksums,args.candidate)
    formats = FORMATS + (
        'Mapa consolidado de {family}. A proposta registra [P] na linha [I]. '
        'O documento técnico vigente registra [E]. O que é preciso alterar na PPU?',
    )
    difficult = HARD + (
        'Pedido de saneamento da planilha de {family}. A ET indica [E]. A PPU veio com [P]. '
        'A referência do lançamento é [I]. Indique o que precisa mudar.',
    )
    cohorts = {
        'new_layout': cases(8100000,24,formats),
        'difficult_note': cases(8101000,12,difficult),
        'historical': validation_cases(7630000,'test',12),
    }
    result = {'base_sha256':checksums[0],'reference_sha256':file_hash(args.validated),
              'candidate_sha256':file_hash(args.candidate),
              'scope':'Preserve the accepted original verbatim; the candidate runs only on rejected drafts.',
              'partitions':{}}
    aggregate_before,aggregate_after = {},{}
    for name, cohort in cohorts.items():
        first,next_ = replay_fictitious(model,stable,alternate,cohort)
        result['partitions'][name] = {'before':first,'after':next_,'decision':metrics(first,next_)}
        aggregate_before.update({f'{name}/{case}':value['accepted'] for case,value in first.items()})
        aggregate_after.update({f'{name}/{case}':value['accepted'] for case,value in next_.items()})
        write_report(args.output,result)
        print(name,result['partitions'][name]['decision']['candidate_correct'],
              result['partitions'][name]['decision']['baseline_correct'],flush=True)
    exclusion = known_items(args.prior)
    protected_public = build(args.public,exclusion)
    exclusion |= {(meta['notice'],meta['item']) for _,meta in protected_public}
    unseen_public = build(args.public,exclusion)
    for name,cohort in (('public_protected',protected_public),('public_new_items',unseen_public)):
        first,next_ = replay_public(model,stable,alternate,cohort)
        result['partitions'][name] = {'before':first,'after':next_,'decision':metrics(first,next_,public=True)}
        aggregate_before.update({f'{name}/{case}':value['answer'] for case,value in first.items()})
        aggregate_after.update({f'{name}/{case}':value['answer'] for case,value in next_.items()})
        write_report(args.output,result)
        print(name,result['partitions'][name]['decision']['candidate_correct'],
              result['partitions'][name]['decision']['baseline_correct'],flush=True)
    result['decision'] = compare_results(
        {k:'verified' if answer else 'review' for k,answer in aggregate_before.items()},
        {k:'verified' if answer else 'review' for k,answer in aggregate_after.items()},
        historical_outputs_preserved=all(aggregate_after[k]==a for k,a in aggregate_before.items() if a),
    )
    write_report(args.output,result)
    print('Retained paired fallback:',result['decision'],flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for option in ('parent','adapter','initial','validated','candidate','public','prior','output'):
        parser.add_argument(option,type=Path)
    parser.add_argument('--threads',type=int,default=2)
    args=parser.parse_args()
    if args.threads<1:
        parser.error('Choose a positive thread count')
    torch.set_num_threads(args.threads)
    run(args)
