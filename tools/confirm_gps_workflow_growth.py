"""Confirm a retained GPS writing change on a prospective cohort."""
import argparse
import json
from pathlib import Path

import torch

from kuma_native.conditioned_procedure import ConditionedProcedure
from kuma_native.long_training import file_hash
from kuma_native.procedure_growth import ProcedureGrowth
from tools.benchmark_growth_meta import merge_adapters
from tools.train_gps_workflow_writer import NAMES, assess, evaluate, examples, old_outputs
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_staircase import write_report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('parent','adapter','source','experiment','output'):
        parser.add_argument(name,type=Path)
    parser.add_argument('--candidate',default='localized',choices=('localized','localized_opening'))
    args=parser.parse_args()
    torch.set_num_threads(1)
    result=json.loads((args.experiment/'report.json').read_bytes())
    row=result['arms'][args.candidate]
    if not row['comparison']['approved_for_research']:
        raise ValueError('The architecture needs a successful first comparison')
    report=json.loads((args.source/'report.json').read_bytes())
    trained=next(block for block in report['stages'] if block['stage']==result['source_stage'])
    reference=trained['arms'][result['source_writer']]
    paths=(args.source/reference['checkpoint'],args.experiment/row['checkpoint'])
    hashes=tuple(map(file_hash,paths))
    if hashes!=(result['source_sha256'],row['checkpoint_sha256']):
        raise ValueError('The prospective comparison requires the evaluated checkpoints')
    basis=file_hash(args.parent),file_hash(args.adapter)
    if basis!=(result['base_sha256'],result['adapter_sha256']):
        raise ValueError('Use the original frozen model and adapter')
    ref, mutated=(torch.load(path,weights_only=True,map_location='cpu') for path in paths)
    model=merge_adapters(load_adapted(args.parent,args.adapter)).requires_grad_(False).eval()
    baseline=ConditionedProcedure(model.norm,model.cfg.width,ref['rank'],ref['routes']).eval()
    baseline.load_state_dict(ref['state'],strict=True)
    candidate=ProcedureGrowth(baseline,model.cfg.width,mutated['width'],mutated['actions']).eval()
    candidate.load_state_dict(mutated['state'],strict=True)
    target=NAMES.index(result['target_group'])
    new=examples(8850000,9,'test')
    requested=[case for case in new if case.group==target]+[case for case in new if case.group!=target][-18:]
    factual=evaluate(model,baseline,requested)
    redrafted=evaluate(model,candidate,requested)
    retained=old_outputs(model,baseline)==old_outputs(model,candidate)
    decision=assess(factual,redrafted,retained)
    proof={'scope':'New reserved fictional cases frozen for independent confirmation.',
           'reference_sha256':hashes[0],'candidate_sha256':hashes[1],'target':NAMES[target],
           'decision':decision,'reference':factual,'candidate':redrafted}
    write_report(args.output,proof)
    print(decision,flush=True)


if __name__=='__main__':
    main()
