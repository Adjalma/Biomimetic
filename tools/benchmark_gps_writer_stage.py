"""Validate the first paired GPS writer stage on its reserved fictional cases."""
import argparse
from collections import Counter
import json
from pathlib import Path

import torch

from kuma_native.conditioned_procedure import ConditionedProcedure
from kuma_native.long_training import file_hash
from tools.benchmark_growth_meta import merge_adapters
from tools.train_gps_workflow_writer import assess, evaluate, examples, old_outputs, totals
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_staircase import write_report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('parent','adapter','study','output'):
        parser.add_argument(name,type=Path)
    args=parser.parse_args()
    torch.set_num_threads(1)
    archive=json.loads((args.study/'report.json').read_bytes())
    hashes=(file_hash(args.parent),file_hash(args.adapter))
    if hashes!=(archive['base_sha256'],archive['adapter_sha256']):
        raise ValueError('The archived study requires the same base and adapter')
    stage=archive['stages'][0]
    candidates=stage['arms']
    if stage['stage']!=1 or len(candidates)!=4:
        raise ValueError('The first paired stage must be complete')
    cases=examples(8740000,6,'test')
    reference=archive['baseline']
    if set(reference)!={row.key for row in cases}:
        raise ValueError('Reserved examples do not match the study')
    model=merge_adapters(load_adapted(args.parent,args.adapter)).requires_grad_(False).eval()
    normal=model.norm
    old=old_outputs(model,normal)
    report={'first_stage':1,'base_sha256':hashes[0],'adapter_sha256':hashes[1],
            'training_cases_per_method':stage['training_examples_per_arm'],'surface':'Fictional reserved writing.',
            'baseline':reference,'architectures':{}}
    for architecture in ('shared','split'):
        options=[name for name in candidates if name.startswith(architecture+'_')]
        selected=max(options,key=lambda name:totals(candidates[name]['calibration']))
        snapshot=candidates[selected]
        path=args.study/snapshot['checkpoint']
        if file_hash(path)!=snapshot['sha256']:
            raise ValueError('The selected weights differ from their report')
        saved=torch.load(path,weights_only=True,map_location='cpu')
        writer=ConditionedProcedure(normal,model.cfg.width,saved['rank'],saved['routes']).eval()
        writer.load_state_dict(saved['state'],strict=True)
        result=evaluate(model,writer,cases)
        decision=assess(reference,result,old_outputs(model,writer)==old)
        groups=Counter(row['group'] for row in result.values() if row['answer'] is not None)
        report['architectures'][architecture]={'calibration_selected':selected,'checkpoint_sha256':snapshot['sha256'],
            'correct_by_group':dict(groups),'decision':decision,'outputs':result}
        write_report(args.output,report)
        print(architecture,selected,decision['candidate_correct'],decision['cases'],flush=True)


if __name__=='__main__':
    main()
