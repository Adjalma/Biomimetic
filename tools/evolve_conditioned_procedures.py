"""Propose localized growth from measured calibration failures and test a matched control."""
import argparse
from collections import defaultdict
from pathlib import Path
import random
import time

import torch

from kuma_native.conditioned_procedure import ConditionedProcedure
from kuma_native.long_training import file_hash
from kuma_native.procedure_growth import ProcedureGrowth
from tools.benchmark_growth_meta import merge_adapters
from tools.train_conditioned_procedures import (
    ROUTES, action_update, cache, rate, reply, samples, schedules, train,
)
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_decoder_meta import old_answers
from tools.train_procedure_staircase import VARIANTS, write_report


def group_scores(records):
    result = defaultdict(lambda: [0,0])
    for row in records:
        score = result[row['expected_group']]
        score[0] += row['correct']
        score[1] += 1
    return {group: tuple(counts) for group, counts in sorted(result.items())}


def focused(rows, encoded, target, rounds):
    rng = random.Random(237812)
    pool = [features for row, features in zip(rows,encoded) if row.group == target]
    for _ in range(rounds):
        yield [(target, rng.choices(pool,k=8)) for _ in range(3)]


def grow(model, parent, actions, schedule, device, size):
    torch.manual_seed(66123)
    branch = ProcedureGrowth(parent, model.cfg.width, size, actions).to(device)
    model.norm = branch
    parameters = [p for p in branch.parameters() if p.requires_grad]
    losses = []
    optimizer = torch.optim.AdamW(parameters,lr=0.0012)
    for tasks in schedule:
        losses.extend(action_update(branch,model,optimizer,task,device) for task in tasks)
    return branch, losses


def score(model, branch, rows):
    model.norm = branch
    return [reply(model,branch,row,row.group) for row in rows]


def run(parent, adapter, output, *, device, scenes, rounds):
    output.mkdir(parents=True)
    started = time.monotonic()
    torch.manual_seed(66123)
    model = merge_adapters(load_adapted(parent, adapter)).requires_grad_(False).to(device)
    source = samples(1900000, scenes,'train')
    encoded = cache(model,source,device)
    initial_old = old_answers(model)
    original = ConditionedProcedure(model.norm,model.cfg.width,64,ROUTES['shared']).to(device)
    model.norm = original
    train(original, model, schedules(source,encoded,rounds),device,meta=True)
    calibration = samples(1910000,2,'validation')
    archived = score(model,original,calibration)
    failures = group_scores(archived)
    # Choose a new channel only from this independent calibration set.
    failing = [group for group,(correct,total) in failures.items() if correct < total]
    priority = (1,3,7,8,6,9,4,2,5,0)
    target = min(failing,key=lambda group: (failures[group][0]/failures[group][1],priority.index(group))) if failing else None
    report = {'base_sha256':file_hash(parent),'adapter_sha256':file_hash(adapter),'device':device,
              'train_count':len(source),'initial_reptile_updates':6*rounds,
              'initial_calibration':archived,'chosen_action':target,'arms':{},
              'scope':'Localized structural experiment on verified fictional action families.'}
    torch.save({'state':original.state_dict(),'rank':64,'routes':ROUTES['shared']},output/'parent-writer.pt')
    write_report(output/'report.json',report)
    print('MUTATION',target,rate(archived),len(archived),flush=True)
    if target is None:
        report['selected_on_calibration']='parent'
    else:
        epochs=list(focused(source,encoded,target,rounds))
        for name, route in (('shared_growth',tuple(range(len(VARIANTS)))), ('localized_growth',(target,))):
            candidate, losses=grow(model,original,route,epochs,device,32)
            evaluated=score(model,candidate,calibration)
            count=sum(p.numel() for p in candidate.parameters() if p.requires_grad)
            torch.save({'state':candidate.state_dict(),'actions':route,'new_width':32},
                       output/f'{name}.pt')
            report['arms'][name]={'calibration':evaluated,'trainable_parameters':count,
                                  'actions':route,'matched_updates':len(losses),'end_loss':losses[-1]}
            print('CALIBRATION',name,rate(evaluated),len(evaluated),group_scores(evaluated)[target],flush=True)
            write_report(output/'report.json',report)
        shared=report['arms']['shared_growth']['calibration']
        local=report['arms']['localized_growth']['calibration']
        groups=(group_scores(archived),group_scores(shared),group_scores(local))
        supported=groups[2][target][0] > max(groups[0][target][0],groups[1][target][0]) and all(
            groups[2][g][0]>=groups[0][g][0] for g in groups[0])
        report['selected_on_calibration']='localized_growth' if supported else 'parent'
        test=samples(1920000,2,'test')
        report['parent_reserved']=score(model,original,test)
        for name, entry in report['arms'].items():
            saved=torch.load(output/f'{name}.pt',map_location=device,weights_only=True)
            candidate=ProcedureGrowth(original,model.cfg.width,saved['new_width'],saved['actions']).to(device)
            candidate.load_state_dict(saved['state'],strict=True)
            entry['reserved']=score(model,candidate,test)
            print('RESERVED',name,rate(entry['reserved']),len(test),group_scores(entry['reserved'])[target],flush=True)
            write_report(output/'report.json',report)
    new_old=old_answers(model)
    report['old_identical']=all(new_old[q]['draft']==row['draft'] for q,row in initial_old.items())
    report['eligible_for_research'] = False
    if report['selected_on_calibration'] == 'localized_growth':
        base = group_scores(report['parent_reserved'])
        shared = group_scores(report['arms']['shared_growth']['reserved'])
        local = group_scores(report['arms']['localized_growth']['reserved'])
        report['eligible_for_research'] = (report['old_identical']
            and local[target][0] > max(base[target][0],shared[target][0])
            and all(local[g][0] >= base[g][0] for g in base))
    report['elapsed']=round(time.monotonic()-started,2)
    write_report(output/'report.json',report)
    print('COMPLETE',report['selected_on_calibration'],report['old_identical'],report['elapsed'],flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('parent','adapter','output'):
        parser.add_argument(name,type=Path)
    parser.add_argument('--device',choices=('cpu','cuda'),default='cpu')
    parser.add_argument('--scenes',type=int,default=48)
    parser.add_argument('--rounds',type=int,default=80)
    args=parser.parse_args()
    if min(args.scenes,args.rounds)<1:
        parser.error('Positive budgets required')
    torch.set_num_threads(4 if args.device=='cpu' else 2)
    run(args.parent,args.adapter,args.output,device=args.device,scenes=args.scenes,rounds=args.rounds)
