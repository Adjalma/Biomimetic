"""Test targeted structural growth against equal-sized shared growth for the weakest GPS writing task."""
import argparse
from collections import Counter
import json
from pathlib import Path

import torch

from kuma_native.conditioned_procedure import ConditionedProcedure
from kuma_native.long_training import file_hash
from kuma_native.model import ByteCodec
from kuma_native.procedure_growth import ProcedureGrowth
from tools.benchmark_growth_meta import merge_adapters
from tools.train_conditioned_procedures import cache, train
from tools.train_gps_workflow_writer import NAMES, assess, evaluate, examples, old_outputs, save_checkpoint, schedule, totals
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_staircase import write_report


def rehearse_openings(batches):
    """Repeat each complete first word inside its own evidence-bound update."""
    space=ByteCodec.encode(' ')[0]
    result=[]
    for block in batches:
        prepared=[]
        for episode in block:
            replica=[]
            for group,rows in episode:
                prefixes=[]
                for hidden,labels in rows:
                    stop=int(labels[1:].eq(space).nonzero()[0,0])+2
                    prefixes.append((hidden[:stop],labels[:stop]))
                replica.append((group,rows+prefixes))
            prepared.append(replica)
        result.append(prepared)
    return result


def run(args):
    args.output.mkdir(parents=True,exist_ok=True)
    path=args.output/'report.json'
    archive=json.loads((args.source/'report.json').read_bytes())
    block=next((stage for stage in archive['stages'] if len(stage['arms'])==4),None)
    if block is None:
        raise ValueError('A complete paired writer stage is required')
    eligible={name:arm for name,arm in block['arms'].items() if arm['old_outputs_identical']}
    if not eligible:
        raise ValueError('The candidate source did not retain the protected responses')
    leader=max(eligible,key=lambda name:totals(eligible[name]['calibration']))
    source=eligible[leader]
    training_path=args.source/source['checkpoint']
    if file_hash(training_path)!=source['sha256']:
        raise ValueError('The selected checkpoint changed since calibration')
    rank=Counter({name:0 for name in NAMES})
    amount=Counter()
    for row in source['calibration'].values():
        rank[row['group']]+=row['answer'] is not None
        amount[row['group']]+=1
    target=min(NAMES,key=lambda name:rank[name]/amount[name])
    group=NAMES.index(target)
    report={'scope':'Growth selected on calibration and compared on fresh fictional examples.',
            'source_stage':block['stage'],'source_writer':leader,'source_sha256':source['sha256'],
            'target_group':target,'calibration_counts':{name:[rank[name],amount[name]] for name in NAMES},'arms':{}}
    if rank[target]==amount[target]:
        report['decision']='no_growth_needed_on_calibration'
        write_report(path,report)
        return
    hashes={'base_sha256':file_hash(args.parent),'adapter_sha256':file_hash(args.adapter)}
    model=merge_adapters(load_adapted(args.parent,args.adapter)).requires_grad_(False).eval()
    payload=torch.load(training_path,map_location='cpu',weights_only=True)
    if any(payload[key]!=value for key,value in hashes.items()):
        raise ValueError('Growth requires the same frozen base and reference adapter')
    original=ConditionedProcedure(model.norm,model.cfg.width,payload['rank'],payload['routes']).eval()
    original.load_state_dict(payload['state'],strict=True)
    original.requires_grad_(False)
    protected=old_outputs(model,original)
    learn=[row for row in examples(8800000,48,'train') if row.group==group]
    held=examples(8820000,8,'test')
    reserved=[row for row in held if row.group==group]+[row for row in held if row.group!=group][:16]
    probes={row.key:{'prompt':row.prompt,'references':row.values} for row in reserved}
    reference=evaluate(model,original,reserved)
    report.update(hashes,training_examples=len(learn),held_cases=probes,reference=reference)
    write_report(path,report)
    inputs=cache(model,learn,'cpu')
    batches=schedule(learn,inputs,5278)
    for name,actions,plan in (('shared',tuple(range(len(NAMES))),batches),('localized',(group,),batches),
                              ('localized_opening',(group,),rehearse_openings(batches))):
        torch.manual_seed(1294)
        writer=ProcedureGrowth(original,model.cfg.width,24,actions).eval()
        trainable=sum(param.numel() for param in writer.parameters() if param.requires_grad)
        with torch.inference_mode():
            sample=torch.linspace(-1,1,model.cfg.width).reshape(1,-1)
            identity=all(torch.equal(writer.features(sample,index),original.features(sample,index))
                         for index in range(len(NAMES)))
        if not identity:
            raise ValueError('An untrained residual must preserve every original action')
        history=train(writer,model,plan*args.passes,'cpu',meta=True)
        tokens=sum(labels.numel() for block in plan for episode in block for _,rows in episode for _,labels in rows)
        after=evaluate(model,writer,reserved)
        retained=old_outputs(model,writer)==protected
        decision=assess(reference,after,retained)
        report['arms'][name]={'updates':len(history),'parameters':trainable,'retained':retained,
                              'training_tokens':tokens*args.passes,
                              'target_correct':sum(row['answer'] is not None for row in after.values() if row['group']==target),
                              'comparison':decision,'outputs':after}
        if decision['approved_for_research']:
            checkpoint=args.output/f'{name}.pt'
            save_checkpoint(checkpoint,{'state':writer.state_dict(),'actions':actions,'width':24,
                                        'source_sha256':source['sha256'],**hashes})
            report['arms'][name].update(checkpoint=checkpoint.name,checkpoint_sha256=file_hash(checkpoint))
        print('GPS ARCHITECTURE',name,report['arms'][name]['target_correct'],decision,flush=True)
        write_report(path,report)
    shared=report['arms']['shared']
    good=[name for name in ('localized','localized_opening') if (
        report['arms'][name]['comparison']['approved_for_research']
        and report['arms'][name]['target_correct']>=shared['target_correct']
        and (not shared['comparison']['approved_for_research']
             or report['arms'][name]['comparison']['candidate_correct']>shared['comparison']['candidate_correct']))]
    report['selected']=max(good,key=lambda name:report['arms'][name]['target_correct']) if good else None
    report['decision']='localized_growth_supported' if report['selected'] else 'keep_existing_writer'
    if selected:=report['selected']:
        held=examples(8830000,6,'test')
        confirmation=[row for row in held if row.group==group]+[row for row in held if row.group!=group][-12:]
        fixed=evaluate(model,original,confirmation)
        learned=ProcedureGrowth(original,model.cfg.width,24,(group,)).eval()
        state=torch.load(args.output/report['arms'][selected]['checkpoint'],weights_only=True,map_location='cpu')
        learned.load_state_dict(state['state'],strict=True)
        output=evaluate(model,learned,confirmation)
        decision=assess(fixed,output,old_outputs(model,learned)==protected)
        report['prospective_confirmation']={'baseline':fixed,'candidate':output,'comparison':decision}
        if not decision['approved_for_research']:
            report['decision']='keep_existing_writer'
    write_report(path,report)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('parent','adapter','source','output'):
        parser.add_argument(name,type=Path)
    parser.add_argument('--passes',type=int,default=4)
    parser.add_argument('--threads',type=int,default=1)
    args=parser.parse_args()
    if min(args.passes,args.threads)<1:
        parser.error('Choose positive budgets')
    torch.set_num_threads(args.threads)
    run(args)


if __name__=='__main__':
    main()
