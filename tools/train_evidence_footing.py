"""Train faithful references in Portuguese ET/PPU explanations on fictional cases."""
import argparse
from dataclasses import dataclass
from pathlib import Path
import time

import torch
from torch.nn import functional as F

from kuma_native.conditioned_procedure import ConditionedProcedure
from kuma_native.grounded_reply import render_reply
from kuma_native.long_training import file_hash
from kuma_native.model import ByteCodec
from kuma_native.procedure_evidence import CUES, WORDING
from tools.benchmark_growth_meta import merge_adapters
from tools.train_conditioned_procedures import ROUTES, cache, pack, schedules
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_decoder_meta import GROUPS, old_answers, restore, state
from tools.train_procedure_staircase import exercise, write_report


@dataclass(frozen=True)
class Case:
    family: str
    group: int
    prompt: str
    target: str
    values: dict
    source: dict


def data(start, scenes, split):
    result = []
    for offset in range(scenes):
        scenario = start + offset
        for group in GROUPS:
            generated = exercise(scenario*10+group,split,scenario=scenario)
            et = generated.source['et_items'][0]
            ppu = generated.source['ppu'][0]
            values = {'I': generated.item}
            specifics = {0: ('Q','C'),1: ('P',),3: ('Q',),7: ('E','P')}
            for marker in specifics[group]:
                if marker == 'C':
                    values[marker] = et['acceptance']
                else:
                    row = ppu if marker == 'P' else et
                    values[marker] = f"{row['quantity']} {row['unit']}"
            context = f"{et['service']} em {generated.source['place']}, {generated.source['period']}"
            if split == 'train':
                prompt = f'Kuma, redija uma nota breve de conferência para {context}.\nItem [I]. {CUES[group]}.\nResposta:'
            else:
                prompt = (f'Revisão de uma PPU fictícia de {context}.\n{CUES[group]} no item [I].\n'
                          'Oriente a equipe com os dados das fontes.\nResposta:')
            sentence = WORDING[group][offset % 2]
            if render_reply(sentence,values) is None:
                raise ValueError('Invalid target references')
            result.append(Case(et['service'],group,prompt,sentence,values,generated.source))
    return result


def update(branch, model, optimizer, entry, device, *, weighted):
    group, rows = entry
    hidden, labels = pack(rows,device)
    optimizer.zero_grad(set_to_none=True)
    logits = model.output(branch.features(hidden,group))
    loss = F.cross_entropy(logits,labels,reduction='none')
    if weighted:
        marker = labels.new_zeros(len(labels),dtype=torch.bool)
        marker[1:-1] = (labels[:-2] == ByteCodec.encode('[')[0]) & (labels[2:] == ByteCodec.encode(']')[0])
        weight = 1 + 4*marker
        objective = (loss*weight).sum()/weight.sum()
    else:
        objective = loss.mean()
    if not torch.isfinite(objective):
        raise ValueError('Non-finite evidence objective')
    objective.backward()
    torch.nn.utils.clip_grad_norm_(branch.parameters(),1.,error_if_nonfinite=True)
    optimizer.step()


def fit(branch, model, plan, device, *, meta, weighted):
    params = [p for p in branch.parameters() if p.requires_grad]
    for tasks in plan:
        initial = state(params) if meta else None
        candidates = []
        for episode in tasks:
            if meta:
                restore(params,initial)
            optimizer = torch.optim.AdamW(params,lr=0.0015)
            for item in episode:
                update(branch,model,optimizer,item,device,weighted=weighted)
            if meta:
                candidates.append(state(params))
        if meta:
            restore(params,[w.lerp(torch.stack(c).mean(0),0.7) for w,c in zip(initial,zip(*candidates))])


@torch.inference_mode()
def answer(model, branch, row):
    with branch.activate(row.group):
        raw = model.generate(row.prompt,145,valid_utf8=True)
    bound = render_reply(raw,row.values)
    correct = bound is not None and raw.strip().casefold() in {t.casefold() for t in WORDING[row.group]}
    return {'group':row.group,'draft':raw,'exact_references':bound is not None,
            'technical_valid':correct,'answer':bound if correct else None}


def adapt_and_evaluate(model, branch, support, queries, device, *, weighted):
    params = [p for p in branch.parameters() if p.requires_grad]
    initial = state(params)
    encoded = cache(model,support,device)
    optimizer = torch.optim.AdamW(params,lr=0.0008)
    try:
        for row,h in zip(support,encoded):
            update(branch,model,optimizer,(row.group,[h]),device,weighted=weighted)
        return [answer(model,branch,row) for row in queries]
    finally:
        restore(params,initial)


def evaluate_results(outcomes):
    return sum(x['technical_valid'] for x in outcomes),sum(x['exact_references'] for x in outcomes)


def run(parent,adapter,output,*,device,scenes,rounds):
    output.mkdir(parents=True)
    torch.manual_seed(11765)
    started=time.monotonic()
    model=merge_adapters(load_adapted(parent,adapter)).requires_grad_(False).to(device)
    training=data(2500000,scenes,'train')
    plan=schedules(training,cache(model,training,device),rounds)
    supporting=data(2510000,2,'validation')
    validation=data(2512000,1,'validation')
    held_support=data(2520000,2,'test')
    held_query=data(2522000,2,'test')
    historical=old_answers(model)
    norm=model.norm
    branch=ConditionedProcedure(norm,model.cfg.width,64,ROUTES['shared']).to(device)
    model.norm=branch
    params=[p for p in branch.parameters() if p.requires_grad]
    initial=state(params)
    report={'base_sha256':file_hash(parent),'adapter_sha256':file_hash(adapter),'device':device,
            'examples':len(training),'updates_per_arm':6*rounds,'trainable':sum(p.numel() for p in params),
            'scope':'Fictional verified references and externally bound item, quantity and evidence slots.',
            'arms':{}}
    for meta in (False,True):
        for weighted in (False,True):
            restore(params,initial)
            fit(branch,model,plan,device,meta=meta,weighted=weighted)
            title=f'{"reptile" if meta else "sequential"}_{"weighted" if weighted else "uniform"}'
            val=adapt_and_evaluate(model,branch,supporting,validation,device,weighted=weighted)
            torch.save({'state':branch.state_dict(),'rank':64,'routes':ROUTES['shared'],'weighted':weighted},
                       output/f'{title}.pt')
            report['arms'][title]={'validation':val}
            print('VALIDATION',title,evaluate_results(val),len(val),flush=True)
            write_report(output/'report.json',report)
    for title,payload in report['arms'].items():
        saved=torch.load(output/f'{title}.pt',map_location=device,weights_only=True)
        branch.load_state_dict(saved['state'],strict=True)
        test=adapt_and_evaluate(model,branch,held_support,held_query,device,weighted=saved['weighted'])
        payload['reserved']=test
        print('RESERVED',title,evaluate_results(test),len(test),flush=True)
        write_report(output/'report.json',report)
    after=old_answers(model)
    report['identical_old']=all(after[q]['draft']==answer['draft'] for q,answer in historical.items())
    report['seconds']=round(time.monotonic()-started,2)
    write_report(output/'report.json',report)
    print('COMPLETE',report['identical_old'],report['seconds'],flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('parent','adapter','output'):
        p.add_argument(name,type=Path)
    p.add_argument('--scenes',type=int,default=42)
    p.add_argument('--rounds',type=int,default=100)
    p.add_argument('--device',choices=('cpu','cuda'),default='cpu')
    args=p.parse_args()
    if min(args.scenes,args.rounds)<1:
        p.error('Positive budgets required')
    torch.set_num_threads(4 if args.device=='cpu' else 2)
    run(args.parent,args.adapter,args.output,device=args.device,scenes=args.scenes,rounds=args.rounds)
