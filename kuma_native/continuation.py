"""Continuação integrada: Reptile, replay e crescimento condicionado à validação.

Treino base continua separado. Nenhum acesso ao GPS ou promoção contratual.
Os exemplos de validação já usados na base são calibração, não teste inédito.
"""
import copy
from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path
import time

import numpy as np
import torch
from torch.nn import functional as F

from .data import batch, read_examples
from .growth import GrowthPolicy, expand, growth_reason, parameter_count
from .long_training import file_hash
from .model import ModelConfig, NativeLM


@dataclass(frozen=True)
class CyclePlan:
    batch_size: int = 1
    tasks_per_round: int = 4
    inner_steps: int = 6
    inner_lr: float = .001
    meta_lr: float = .1
    adaptation_steps: int = 2
    min_gain: float = .001
    seed: int = 42
    language_context: int = 512
    language_batches: int = 8

    def __post_init__(self):
        if min(self.batch_size,self.tasks_per_round,self.inner_steps,self.adaptation_steps,
               self.language_context,self.language_batches)<1 or self.inner_steps<3:
            raise ValueError('Orçamento inválido; ao menos três passos para tarefa/replay/linguagem')
        if not all(math.isfinite(x) and x>0 for x in (self.inner_lr,self.meta_lr,self.min_gain)):
            raise ValueError('Taxas finitas positivas obrigatórias')
        if self.meta_lr>1 or self.min_gain>=1: raise ValueError('Taxas fora do intervalo')


def load_parent(path):
    state=torch.load(path,map_location='cpu',weights_only=True)
    if state.get('long_format')==1:
        cfg=state['identity']['model']
    elif state.get('metadata',{}).get('format')==1:
        cfg=state['config']
    else: raise ValueError('Checkpoint base não reconhecido')
    model=NativeLM(ModelConfig(**cfg)); model.load_state_dict(state['weights'],strict=True)
    if not all(torch.isfinite(p).all() for p in model.parameters()): raise ValueError('Pesos não finitos')
    return model


def validation_tasks(examples):
    """Roles explícitos quando existentes; senão reserva contratos inteiros.

    Suporte de validação só adapta clones descartáveis. Query nunca treina.
    """
    tasks={}
    for family in sorted({e.family for e in examples if e.split=='validation'}):
        rows=[e for e in examples if e.split=='validation' and e.family==family]
        support=[e for e in rows if e.role=='support']; query=[e for e in rows if e.role=='query']
        if not support:
            contracts=sorted({e.contract for e in rows})
            if len(contracts)<2: raise ValueError('Validação exige dois contratos por família')
            support=[e for e in rows if e.contract in contracts[::2]]
            query=[e for e in rows if e.contract not in contracts[::2]]
        if not support or not query or {e.contract for e in support}&{e.contract for e in query}:
            raise ValueError('Adaptação e query devem usar contratos diferentes')
        tasks[family]=(support,query)
    if not tasks: raise ValueError('Validação obrigatória')
    return tasks


def deadline_check(deadline):
    if time.monotonic()>=deadline: raise TimeoutError('Orçamento encerrado; manter último modelo selecionado')


def choose(rows,n,rng):
    return [rows[i] for i in torch.randint(len(rows),(n,),generator=rng).tolist()]


def language_batch(tokens,plan,rng,device):
    starts=torch.randint(len(tokens)-plan.language_context,(plan.batch_size,),generator=rng).tolist()
    values=np.stack([tokens[i:i+plan.language_context+1] for i in starts]).astype('int64')
    t=torch.from_numpy(values).to(device)
    return t[:,:-1],t[:,1:]


def update(model,x,y,optimizer,scaler,device):
    model.train(); optimizer.zero_grad(set_to_none=True)
    with torch.autocast(device,dtype=torch.float16,enabled=device=='cuda'):
        value=F.cross_entropy(model(x).flatten(0,1),y.flatten(),ignore_index=-100)
    if not torch.isfinite(value): raise ValueError('Perda não finita')
    scaler.scale(value).backward(); scaler.unscale_(optimizer)
    torch.nn.utils.clip_grad_norm_(model.parameters(),1.,error_if_nonfinite=device=='cpu')
    scale=scaler.get_scale(); scaler.step(optimizer); scaler.update()
    return int(scaler.get_scale()>=scale)


def meta_candidate(base,groups,tokens,plan,device,rng,deadline):
    """Clones GPU sequenciais e deltas CPU: não materializa um lote por família.

    Reptile com objetivo misto no laço interno: tarefa atual, outras famílias
    (replay), linguagem. Cada clone parte dos mesmos pesos; consolidação externa.
    """
    candidate=copy.deepcopy(base).cpu()
    deltas={k:torch.zeros_like(v) for k,v in base.state_dict().items()}
    families=sorted(groups)
    selected=torch.randperm(len(families),generator=rng)[:min(plan.tasks_per_round,len(families))].tolist()
    counts={'task_updates':0,'replay_updates':0,'language_updates':0,'tasks':len(selected)}
    for index in selected:
        deadline_check(deadline)
        current=groups[families[index]]
        memory=[e for family in families if family!=families[index] for e in groups[family]]
        fast=copy.deepcopy(base).to(device); fast.gradient_checkpointing=True
        optimizer=torch.optim.SGD(fast.parameters(),lr=plan.inner_lr)
        scaler=torch.amp.GradScaler('cuda',enabled=device=='cuda')
        for step in range(plan.inner_steps):
            deadline_check(deadline)
            kind=('task','replay','language')[step%3]
            if kind=='language': x,y=language_batch(tokens,plan,rng,device)
            else: x,y=batch(choose(current if kind=='task' else memory,plan.batch_size,rng),base.cfg.context,torch.device(device))
            counts[kind+'_updates']+=update(fast,x,y,optimizer,scaler,device)
        with torch.no_grad():
            for k,v in fast.state_dict().items(): deltas[k].add_((v.cpu()-base.state_dict()[k])/len(selected))
        del optimizer,scaler,fast
    with torch.no_grad():
        for k,v in candidate.state_dict().items():
            if not torch.isfinite(deltas[k]).all(): raise ValueError('Delta não finito')
            v.add_(deltas[k],alpha=plan.meta_lr)
    counts['delta_l2']=math.sqrt(sum(float(v.square().sum()) for v in deltas.values()))*plan.meta_lr
    return candidate,counts


@torch.no_grad()
def query_loss(model,rows,plan,device,deadline):
    model.eval(); total=count=0
    for start in range(0,len(rows),plan.batch_size):
        deadline_check(deadline)
        x,y=batch(rows[start:start+plan.batch_size],model.cfg.context,torch.device(device))
        with torch.autocast(device,dtype=torch.float16,enabled=device=='cuda'):
            v=F.cross_entropy(model(x).flatten(0,1),y.flatten(),ignore_index=-100,reduction='sum')
        total+=float(v); count+=int((y!=-100).sum())
    return total/count


def measure(base,tasks,language,plan,device,deadline):
    scores={}
    for family,(support,query) in tasks.items():
        deadline_check(deadline)
        clone=copy.deepcopy(base).to(device); clone.gradient_checkpointing=True
        before=query_loss(clone,query,plan,device,deadline)
        rng=torch.Generator().manual_seed(plan.seed+99)
        opt=torch.optim.SGD(clone.parameters(),lr=plan.inner_lr)
        scaler=torch.amp.GradScaler('cuda',enabled=device=='cuda')
        for _ in range(plan.adaptation_steps):
            deadline_check(deadline)
            x,y=batch(choose(support,plan.batch_size,rng),clone.cfg.context,torch.device(device))
            update(clone,x,y,opt,scaler,device)
        after=query_loss(clone,query,plan,device,deadline)
        scores[family]={'before':before,'after':after}
        del clone,opt,scaler
    clone=copy.deepcopy(base).to(device).eval()
    rng=torch.Generator().manual_seed(plan.seed+111); values=[]
    with torch.no_grad():
        for _ in range(plan.language_batches):
            deadline_check(deadline)
            x,y=language_batch(language,plan,rng,device)
            with torch.autocast(device,dtype=torch.float16,enabled=device=='cuda'):
                values.append(float(F.cross_entropy(clone(x).flatten(0,1),y.flatten())))
    result={'families':scores,'language_loss':sum(values)/len(values),
            'after_mean':sum(v['after'] for v in scores.values())/len(scores)}
    if not all(math.isfinite(v) for row in scores.values() for v in row.values()) or not math.isfinite(result['language_loss']):
        raise ValueError('Avaliação não finita')
    return result


def decision(reference,candidate,min_gain):
    regressions=[f'{family}/{metric}' for family,row in reference['families'].items()
                 for metric,value in row.items() if candidate['families'][family][metric]>value]
    if candidate['language_loss']>reference['language_loss']: regressions.append('language')
    gain=(reference['after_mean']-candidate['after_mean'])/max(reference['after_mean'],1e-12)
    return {'accepted':gain>=min_gain and not regressions,'relative_gain':gain,'regressions':regressions}


def run(parent,dataset,source_root,language_root,output,plan=CyclePlan(),
        policy=GrowthPolicy(max_parameters=105_000_000),*,device='cuda',rounds=20,max_seconds=3600,resume=None):
    """Retoma entre rodadas; candidata incompleta nunca substitui selecionada."""
    if device not in ('cpu','cuda') or rounds<1 or not math.isfinite(max_seconds) or max_seconds<=0:
        raise ValueError('Execução inválida')
    if device=='cuda' and not torch.cuda.is_available(): raise ValueError('CUDA obrigatório; sem fallback')
    examples=read_examples(dataset,source_root,allow_synthetic=True)
    if any(e.split=='test' for e in examples): raise ValueError('Teste reservado proibido neste ciclo')
    tasks=validation_tasks(examples)
    groups={f:[e for e in examples if e.split=='train' and e.role=='support' and e.family==f]
            for f in sorted({e.family for e in examples if e.split=='train'})}
    if len(groups)<2 or any(not x for x in groups.values()): raise ValueError('Replay exige duas famílias de treino')
    manifest=json.loads((language_root/'manifest.json').read_text())
    for name in ('train.bin','validation.bin','sources.jsonl'):
        if file_hash(language_root/name)!=manifest['files'][name]: raise ValueError('Corpus alterado')
    language={s:np.memmap(language_root/(s+'.bin'),dtype='<u2',mode='r') for s in ('train','validation')}
    if any(len(t)<=plan.language_context for t in language.values()): raise ValueError('Corpus curto')
    identity={'parent':file_hash(parent),'dataset':file_hash(dataset),'language':file_hash(language_root/'manifest.json'),
              'plan':asdict(plan),'policy':asdict(policy),'device':device}
    torch.manual_seed(plan.seed)
    if device=='cuda': torch.cuda.manual_seed_all(plan.seed)
    rng=torch.Generator().manual_seed(plan.seed)
    base=load_parent(parent); records=[]; history=[]; attempts=0; initial=None; current_scores=None
    if plan.language_context>base.cfg.context: raise ValueError('Contexto de linguagem excessivo')
    for e in examples:
        if len(e.prompt.encode())+len(e.target.encode())+1>base.cfg.context: raise ValueError('Exemplo longo; sem truncamento')
    if resume:
        state=torch.load(resume,map_location='cpu',weights_only=True)
        if state.get('cycle_format')!=1 or state['identity']!=identity: raise ValueError('Retomada incompatível')
        base=NativeLM(ModelConfig(**state['config'])); base.load_state_dict(state['weights'],strict=True)
        if not all(torch.isfinite(p).all() for p in base.parameters()): raise ValueError('Checkpoint inválido')
        records,history,attempts=state['records'],state['history'],state['attempts']
        initial,current_scores=state['initial'],state['scores']
        rng.set_state(state['rng']); torch.set_rng_state(state['torch_rng'])
        if device=='cuda': torch.cuda.set_rng_state(state['cuda_rng'])
    output.mkdir(parents=True,exist_ok=False)
    started=time.monotonic(); deadline=started+max_seconds
    def save():
        base.save(output/'selected.pt',{'method':'reptile-replay-growth','parent_sha256':identity['parent'],'rounds':len(records)})
        state={'cycle_format':1,'identity':identity,'config':asdict(base.cfg),'weights':base.state_dict(),
               'records':records,'history':history,'attempts':attempts,'initial':initial,'scores':current_scores,
               'rng':rng.get_state(),'torch_rng':torch.get_rng_state(),
               'cuda_rng':torch.cuda.get_rng_state() if device=='cuda' else None}
        torch.save(state,output/'latest.tmp'); (output/'latest.tmp').replace(output/'latest-cycle.pt')
        report={'rounds':records,'initial':initial,'selected':current_scores,'parameters':parameter_count(base),
                'elapsed_seconds':time.monotonic()-started,'identity':identity,'production_ready':False,
                'gps_modified':False,'test_used':False,'validation_is_calibration':True}
        (output/'report.json').write_text(json.dumps(report,indent=2))
        return report
    report=save()
    try:
        if initial is None:
            initial=current_scores=measure(base,tasks,language['validation'],plan,device,deadline)
            history=[initial['after_mean']]; save()
        while len(records)<rounds:
            # Restore this RNG state on deadline, so unfinished round can restart.
            round_rng=rng.get_state(); round_torch=torch.get_rng_state()
            round_cuda=torch.cuda.get_rng_state() if device=='cuda' else None
            candidate,counts=meta_candidate(base,groups,language['train'],plan,device,rng,deadline)
            scores=measure(candidate,tasks,language['validation'],plan,device,deadline)
            immediate=decision(current_scores,scores,plan.min_gain)
            original=decision(initial,scores,plan.min_gain)
            chosen= candidate if immediate['accepted'] and original['accepted'] else base
            chosen_scores=scores if chosen is candidate else current_scores
            next_history=history+[chosen_scores['after_mean']]
            reason=growth_reason(chosen,next_history,attempts,policy)
            row={'round':len(records)+1,'meta':counts,'decision':immediate,'initial_guard':original,
                 'growth_reason':reason,'growth_attempted':False,'growth_accepted':False}
            if reason=='plateau_candidate':
                # Identical random batches, same inner updates for both branches.
                seed=plan.seed+len(records)+1000
                control,control_counts=meta_candidate(chosen,groups,language['train'],plan,device,torch.Generator().manual_seed(seed),deadline)
                larger=expand(chosen,policy.extra_hidden,policy.max_parameters)
                larger,large_counts=meta_candidate(larger,groups,language['train'],plan,device,torch.Generator().manual_seed(seed),deadline)
                control_scores=measure(control,tasks,language['validation'],plan,device,deadline)
                large_scores=measure(larger,tasks,language['validation'],plan,device,deadline)
                checks=[decision(chosen_scores,large_scores,plan.min_gain),decision(control_scores,large_scores,plan.min_gain),decision(initial,large_scores,plan.min_gain)]
                row.update(growth_attempted=True,growth_checks=checks,control_meta=control_counts,growth_meta=large_counts)
                if all(d['accepted'] for d in checks):
                    chosen,chosen_scores=larger,large_scores; row['growth_accepted']=True
                elif decision(chosen_scores,control_scores,plan.min_gain)['accepted'] and decision(initial,control_scores,plan.min_gain)['accepted']:
                    chosen,chosen_scores=control,control_scores
                attempts+=1
            base,current_scores=chosen,chosen_scores
            history=[current_scores['after_mean']] if row['growth_accepted'] else history+[current_scores['after_mean']]
            row['selected_parameters']=parameter_count(base); records.append(row)
            report=save(); print(json.dumps({'event':'cycle_checkpoint',**row}),flush=True)
    except TimeoutError:
        if 'round_rng' in locals():
            rng.set_state(round_rng); torch.set_rng_state(round_torch)
            if device=='cuda': torch.cuda.set_rng_state(round_cuda)
        report=save(); report['stopped']='time_budget'
        (output/'report.json').write_text(json.dumps(report,indent=2))
    return report


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('parent','dataset','source-root','language-root','output'):
        parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--resume',type=Path)
    parser.add_argument('--device',choices=('cpu','cuda'),default='cuda')
    parser.add_argument('--rounds',type=int,default=20)
    parser.add_argument('--seconds',type=float,default=3600)
    args=parser.parse_args()
    print(json.dumps(run(args.parent,args.dataset,args.source_root,args.language_root,args.output,
                         device=args.device,rounds=args.rounds,max_seconds=args.seconds,resume=args.resume),indent=2))
