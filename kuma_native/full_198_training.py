"""Full 198M continuation with ET/PPU, replay, language, and periodic checkpoints.

Research only: new data are synthetic; no reserved test is used for training or selection.
"""
from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path
import time

import numpy as np
import torch
from torch.nn import functional as F

from .continuation import CyclePlan, choose, language_batch, load_parent, query_loss
from .contract_evaluation import inspect_answer
from .data import batch, read_examples, validate_partition
from .long_training import file_hash
from .evidence_runtime import ACTIVE_198M_SHA, ACTIVE_198M_PARAMETERS


@dataclass(frozen=True)
class FullTrainingPlan:
    learning_rate: float = 1e-5
    batch_size: int = 2
    language_context: int = 512
    language_batches: int = 8
    validation_per_family: int = 8
    generation_per_family: int = 2
    eval_every: int = 1000
    patience: int = 12
    max_regression: float = .03
    seed: int = 6184

    def __post_init__(self):
        if min(self.batch_size,self.language_context,self.language_batches,self.validation_per_family,self.generation_per_family,self.eval_every,self.patience)<1:
            raise ValueError('Positive budgets required')
        if not math.isfinite(self.learning_rate) or self.learning_rate<=0 or not 0<=self.max_regression<1:
            raise ValueError('Invalid plan')


def fixed_samples(examples, n):
    return {f: sorted([e for e in examples if e.family==f and e.split=='validation'],key=lambda e:e.id)[:n]
            for f in sorted({e.family for e in examples if e.split=='validation'})}


def generation_samples(by_family, per_task):
    for rows in by_family.values():
        for task in ('et', 'ppu'):
            yield from [e for e in rows if e.id.endswith('-' + task)][:per_task]


def preserves_exact_scores(reference, scores):
    return all(scores[key] >= reference[key] for key in ('exact_et_count', 'exact_ppu_count'))


def selection_key(scores):
    return (scores['exact_ppu_count'] + scores['exact_et_count'], -scores['grounding_loss'])


def retained(initial, scores, tolerance):
    return all(scores['retention'][f] <= v*(1+tolerance) for f,v in initial['retention'].items()) and scores['language_loss'] <= initial['language_loss']*(1+tolerance)


def run(parent, original, original_root, grounding, grounding_root, language_root, output,
        *, plan=FullTrainingPlan(), device='cuda', max_seconds=32400, max_steps=1_000_000, retention_reference=None):
    if device not in ('cpu','cuda') or max_seconds<=0 or max_steps<1:
        raise ValueError('Invalid execution budget')
    if device=='cuda' and not torch.cuda.is_available(): raise ValueError('CUDA required')
    if file_hash(parent)!=ACTIVE_198M_SHA or retention_reference is not None:
        raise ValueError('Only active 198M checkpoint allowed; retention measured against itself')
    started=time.monotonic(); deadline=started+max_seconds
    old=read_examples(original,original_root,True); new=read_examples(grounding,grounding_root,True)
    if any(e.split=='test' for e in old+new): raise ValueError('Reserved test prohibited')
    validate_partition(old+new)
    support={k:[e for e in rows if e.split=='train' and e.role=='support'] for k,rows in [('replay',old),('grounding',new)]}
    oldval=fixed_samples(old,plan.validation_per_family); newval=fixed_samples(new,plan.validation_per_family)
    if not all(support.values()) or not oldval or not newval: raise ValueError('Training and validation required')
    manifest=json.loads((language_root/'manifest.json').read_text())
    for name in ('train.bin','validation.bin','sources.jsonl'):
        if file_hash(language_root/name)!=manifest['files'][name]: raise ValueError('Language corpus altered')
    tokens={s:np.memmap(language_root/(s+'.bin'),dtype='<u2',mode='r') for s in ('train','validation')}
    torch.manual_seed(plan.seed)
    model=load_parent(parent).to(device); model.gradient_checkpointing=True
    trainable=sum(p.numel() for p in model.parameters() if p.requires_grad)
    if trainable!=ACTIVE_198M_PARAMETERS: raise ValueError('All 198M parameters must be trainable')
    probe=next(model.parameters()).detach().cpu().clone()
    print(f'FULL MODEL TRAINING: {trainable} trainable parameters',flush=True)
    gpu_count=torch.cuda.device_count() if device=='cuda' else 0
    forward=torch.nn.DataParallel(model,device_ids=[0,1]) if gpu_count>=2 and plan.batch_size>=2 else model
    if plan.language_context>model.cfg.context or any(len(t)<=plan.language_context for t in tokens.values()): raise ValueError('Invalid context')
    evaluation_plan=CyclePlan(batch_size=plan.batch_size,language_context=plan.language_context,language_batches=plan.language_batches)
    rng=torch.Generator().manual_seed(plan.seed)
    opt=torch.optim.AdamW(model.parameters(),lr=plan.learning_rate,weight_decay=.01)
    scaler=torch.amp.GradScaler('cuda',enabled=device=='cuda')
    output.mkdir(parents=True,exist_ok=False)
    def measure(model):
        model.eval()
        retention={f:query_loss(model,rows,evaluation_plan,device,deadline) for f,rows in oldval.items()}
        grounded={f:query_loss(model,rows,evaluation_plan,device,deadline) for f,rows in newval.items()}
        lang=[]; crng=torch.Generator().manual_seed(plan.seed+119)
        with torch.no_grad():
            for _ in range(plan.language_batches):
                if time.monotonic()>=deadline: raise TimeoutError
                x,y=language_batch(tokens['validation'],evaluation_plan,crng,device)
                with torch.autocast(device,dtype=torch.float16,enabled=device=='cuda'):
                    lang.append(float(F.cross_entropy(model(x).flatten(0,1),y.flatten())))
            exact=total=et_exact=et_count=0
            for e in generation_samples(newval, plan.generation_per_family):
                if time.monotonic()>=deadline: raise TimeoutError
                with torch.autocast(device,dtype=torch.float16,enabled=device=='cuda'):
                    answer=model.generate(e.prompt,min(2048,model.cfg.context-len(e.prompt.encode())-1))
                checks=inspect_answer(e.target,answer,e.prompt)
                if e.id.endswith('-ppu'):
                    exact+=int(bool(checks['ppu_rows_preserved_exactly']) and not checks['monetary_amount_detected'] and not checks['price_column_detected'] and not checks['unprovided_reference_identifiers']); total+=1
                elif e.id.endswith('-et'):
                    et_exact+=int(checks['exact_target_match']);et_count+=1
        return {'retention':retention,'grounding_by_family':grounded,'grounding_loss':sum(grounded.values())/len(grounded),'language_loss':sum(lang)/len(lang),'exact_ppu_count':exact,'ppu_cases':total,'exact_et_count':et_exact,'et_cases':et_count}
    report={'parent_sha256':file_hash(parent),'retention_reference_sha256':file_hash(retention_reference) if retention_reference else None,'original_sha256':file_hash(original),'grounding_sha256':file_hash(grounding),'language_sha256':file_hash(language_root/'manifest.json'),'plan':asdict(plan),'records':[],'test_used':False,'production_ready':False,'trainable_parameters':trainable,'full_backbone_training':True,'backbone_frozen':False,'checkpoint_interval_steps':plan.eval_every,'best_step':0,'gpu_count':gpu_count,'data_parallel':forward is not model,'updates':dict(grounding=0,replay=0,language=0)}
    def save():
        report['elapsed_seconds']=time.monotonic()-started
        tmp=output/'report.tmp'; tmp.write_text(json.dumps(report,indent=2)); tmp.replace(output/'report.json')
    save(); step=0
    try:
        initial=best=measure(model); report['initial']=initial;report['best']=best;save()
        anchor=None
        if retention_reference is not None:
            reference=load_parent(retention_reference).to(device).eval()
            if reference.cfg.context != model.cfg.context or reference.cfg.vocab != model.cfg.vocab:
                raise ValueError('Retention reference incompatible')
            anchor=measure(reference);report['retention_reference']=anchor;save();del reference
            if device=='cuda': torch.cuda.empty_cache()
        model.save(output/'best-model.pt',{'parent_sha256':report['parent_sha256'],'step':0,'method':'grounding-replay-language'})
        stale=0
        while step<max_steps:
            if time.monotonic()>=deadline: raise TimeoutError
            kind=('grounding','replay','language','grounding','replay')[step%5];step+=1
            if kind=='language': x,y=language_batch(tokens['train'],evaluation_plan,rng,device)
            else: x,y=batch(choose(support[kind],plan.batch_size,rng),model.cfg.context,torch.device(device))
            model.train();opt.zero_grad(set_to_none=True)
            with torch.autocast(device,dtype=torch.float16,enabled=device=='cuda'):
                loss=F.cross_entropy(forward(x).flatten(0,1),y.flatten(),ignore_index=-100)
            if not torch.isfinite(loss): raise ValueError('Non-finite training loss')
            scaler.scale(loss).backward();scaler.unscale_(opt);torch.nn.utils.clip_grad_norm_(model.parameters(),1.,error_if_nonfinite=device=='cpu');before=scaler.get_scale();scaler.step(opt);scaler.update();report['updates'][kind]+=int(scaler.get_scale()>=before)
            if step%plan.eval_every!=0 and step!=max_steps:continue
            model.save(output/'latest-model.pt',{'parent_sha256':report['parent_sha256'],'step':step,'method':'full-198m-et-ppu-replay','eligible_for_research':False})
            report['latest_step']=step;report['weight_probe_delta_l2']=float((next(model.parameters()).detach().cpu()-probe).norm());save()
            scores=measure(model);guard=retained(initial,scores,plan.max_regression) and (anchor is None or retained(anchor,scores,plan.max_regression))
            improved=guard and preserves_exact_scores(best, scores) and selection_key(scores)>selection_key(best)
            if improved:
                best=scores;report['best']=best;report['best_step']=step;stale=0
                model.save(output/'best-model.pt',{'parent_sha256':report['parent_sha256'],'step':step,'method':'grounding-replay-language'})
            else: stale+=1
            report['records'].append({'step':step,'scores':scores,'retained':guard,'best_updated':improved});save();print(json.dumps(report['records'][-1]),flush=True)
            if stale >= plan.patience:
                report['stopped'] = 'validation_patience'
                break
        else:report['stopped']='step_budget'
    except TimeoutError:report['stopped']='time_budget'
    if step>0:
        model.save(output/'latest-model.pt',{'parent_sha256':report['parent_sha256'],'step':step,'method':'full-198m-et-ppu-replay','eligible_for_research':False})
        report['latest_step']=step;report['weight_probe_delta_l2']=float((next(model.parameters()).detach().cpu()-probe).norm())
    report['steps']=step;report['eligible_for_research']=report.get('best_step',0)>0 and (report['best']['exact_ppu_count']+report['best']['exact_et_count'])>(report['initial']['exact_ppu_count']+report['initial']['exact_et_count']);save();return report
