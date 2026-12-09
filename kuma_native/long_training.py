"""Treino longo recuperável: linguagem pública + tarefas ET/PPU fictícias.

100M é capacidade, não aprovação contratual. Sessões separadas precisam ser
submetidas ao Kaggle; este módulo não agenda sessões nem monitora fora delas.
"""
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import math
from pathlib import Path
import time

import numpy as np
import torch
from torch.nn import functional as F

from .data import batch, read_examples
from .model import ModelConfig, NativeLM
from .pilot import validation_loss

MODEL_100M = ModelConfig(width=768, layers=12, heads=12, hidden=2560, context=4096)


@dataclass(frozen=True)
class LongPlan:
    batch_size: int = 2
    accumulation: int = 2
    language_context: int = 512
    domain_every: int = 5
    learning_rate: float = 0.0001
    checkpoint_every: int = 500
    checkpoint_seconds: int = 300
    evaluation_batches: int = 8
    seed: int = 42

    def __post_init__(self):
        if min(self.batch_size,self.accumulation,self.language_context,self.domain_every,
               self.checkpoint_every,self.checkpoint_seconds,self.evaluation_batches) < 1:
            raise ValueError('Configuração positiva obrigatória')
        if not math.isfinite(self.learning_rate) or self.learning_rate <= 0:
            raise ValueError('Taxa de aprendizado inválida')


def file_hash(path):
    h=sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda:f.read(1024**2),b''): h.update(chunk)
    return h.hexdigest()


def language_batch(tokens, plan, rng, device):
    if len(tokens) <= plan.language_context:
        raise ValueError('Corpus menor que contexto')
    starts=torch.randint(len(tokens)-plan.language_context, (plan.batch_size,),generator=rng).tolist()
    rows=np.stack([tokens[i:i+plan.language_context+1] for i in starts]).astype('int64')
    t=torch.from_numpy(rows).to(device)
    return t[:,:-1],t[:,1:]


def train(language_root: Path, dataset: Path, source_root: Path, output: Path,
          model_config=MODEL_100M, plan=LongPlan(), *, device='cuda',
          max_seconds=9*3600, total_steps=1000000, resume=None, data_parallel=True):
    if device not in ('cpu','cuda') or not math.isfinite(max_seconds) or max_seconds<=0 or total_steps<1:
        raise ValueError('Dispositivo ou orçamento inválido')
    if plan.language_context > model_config.context:
        raise ValueError('Contexto de linguagem excede modelo')
    if device=='cuda' and not torch.cuda.is_available():
        raise ValueError('GPU necessária, sem fallback silencioso')
    gpu_count=2 if data_parallel else (1 if device=='cuda' else 0)
    if data_parallel and (device!='cuda' or torch.cuda.device_count()<2 or plan.batch_size<2):
        raise ValueError('DataParallel requer duas GPUs e lote >=2')
    manifest=json.loads((language_root/'manifest.json').read_text())
    for name in ('train.bin','validation.bin','sources.jsonl'):
        if file_hash(language_root/name)!=manifest['files'][name]:
            raise ValueError('Hash do corpus público divergente')
    train_tokens=np.memmap(language_root/'train.bin',dtype='<u2',mode='r')
    val_tokens=np.memmap(language_root/'validation.bin',dtype='<u2',mode='r')
    examples=read_examples(dataset,source_root,allow_synthetic=True)
    if any(e.split=='test' for e in examples):
        raise ValueError('Teste reservado deve ficar fora da sessão')
    support=[e for e in examples if e.split=='train' and e.role=='support']
    validation=[e for e in examples if e.split=='validation' and e.role=='query']
    if not support or not validation: raise ValueError('Treino e validação necessários')
    for e in support+validation:
        if len(e.prompt.encode())+len(e.target.encode())+1>model_config.context:
            raise ValueError('Exemplo técnico excede contexto; não truncar')
    identity={'language':file_hash(language_root/'manifest.json'),'domain':file_hash(dataset),
              'model':asdict(model_config),'plan':asdict(plan),'device':device,'gpu_count':gpu_count}
    torch.manual_seed(plan.seed)
    if device=='cuda': torch.cuda.manual_seed_all(plan.seed)
    rng=torch.Generator().manual_seed(plan.seed)
    model=NativeLM(model_config).to(device)
    model.gradient_checkpointing=True
    forward=torch.nn.DataParallel(model,device_ids=[0,1]) if data_parallel else model
    optimizer=torch.optim.AdamW(model.parameters(),lr=plan.learning_rate,weight_decay=.01)
    scaler=torch.amp.GradScaler('cuda',enabled=device=='cuda')
    step=updates=tokens_seen=0
    historical_best=None
    if resume:
        state=torch.load(resume,map_location='cpu',weights_only=True)
        if state.get('long_format')!=1 or state['identity']!=identity:
            raise ValueError('Checkpoint longo incompatível')
        model.load_state_dict(state['weights'],strict=True)
        if not all(torch.isfinite(p).all() for p in model.parameters()): raise ValueError('Pesos inválidos')
        optimizer.load_state_dict(state['optimizer']); scaler.load_state_dict(state['scaler'])
        rng.set_state(state['sampler_rng']); torch.set_rng_state(state['torch_rng'])
        if device=='cuda': torch.cuda.set_rng_state_all(state['cuda_rng'])
        step,updates,tokens_seen=state['step'],state['updates'],state['tokens_seen']
        historical_best=state.get('historical_best')
        if total_steps<=step: raise ValueError('Destino precisa superar checkpoint')
    output.mkdir(parents=True,exist_ok=False)

    @torch.no_grad()
    def evaluate():
        model.eval()
        eval_rng=torch.Generator().manual_seed(917)
        losses=[]
        for _ in range(plan.evaluation_batches):
            x,y=language_batch(val_tokens,plan,eval_rng,device)
            with torch.autocast(device,dtype=torch.float16,enabled=device=='cuda'):
                losses.append(float(F.cross_entropy(forward(x).flatten(0,1),y.flatten())))
        domain=validation_loss(model,validation,plan.batch_size,forward,device=='cuda')
        model.train()
        result={'language_loss':sum(losses)/len(losses),'domain_loss':domain['query_loss']}
        if not all(math.isfinite(v) for v in result.values()): raise ValueError('Validação não finita')
        return result

    initial=evaluate()
    best_score=sum(initial.values())/2
    best_step=step
    best_metrics=initial
    if historical_best is None:
        historical_best={'score':best_score,'step':step,'metrics':initial}
    model.save(output/'best-model.pt',{'method':'long-language-domain','steps':step,'selection':'mean-validation-loss-not-contractual-approval'})
    started=last_save=time.monotonic()
    start_step=step
    print(json.dumps({'event':'started','parameters':sum(p.numel() for p in model.parameters()),
                      'budget_seconds':max_seconds,'initial':initial,'identity':identity}),flush=True)
    while step<total_steps:
        step+=1; model.train(); optimizer.zero_grad(set_to_none=True)
        domain_step=step%plan.domain_every==0
        loss_value=0.
        for _ in range(plan.accumulation):
            if domain_step:
                indices=torch.randint(len(support),(plan.batch_size,),generator=rng).tolist()
                x,y=batch([support[i] for i in indices],model_config.context,torch.device(device))
            else: x,y=language_batch(train_tokens,plan,rng,device)
            with torch.autocast(device,dtype=torch.float16,enabled=device=='cuda'):
                loss=F.cross_entropy(forward(x).flatten(0,1),y.flatten(),ignore_index=-100)
            if not torch.isfinite(loss): raise ValueError('Perda não finita; retomar último checkpoint')
            scaler.scale(loss/plan.accumulation).backward()
            loss_value+=float(loss.detach())/plan.accumulation
            tokens_seen+=int((y!=-100).sum())
        scaler.unscale_(optimizer)
        torch.nn.utils.clip_grad_norm_(model.parameters(),1.,error_if_nonfinite=device=='cpu')
        old_scale=scaler.get_scale(); scaler.step(optimizer); scaler.update()
        updates+=int(scaler.get_scale()>=old_scale)
        elapsed=time.monotonic()-started
        time_limit=elapsed>=max_seconds
        if step%25==0 or step==start_step+1:
            print(json.dumps({'event':'progress','step':step,'updates':updates,'domain_step':domain_step,
                              'loss':loss_value,'elapsed_seconds':elapsed,'tokens_seen':tokens_seen}),flush=True)
        if step%plan.checkpoint_every==0 or time.monotonic()-last_save>=plan.checkpoint_seconds or time_limit or step==total_steps:
            metrics=evaluate(); score=sum(metrics.values())/2
            if score<best_score:
                best_score,best_step,best_metrics=score,step,metrics
                model.save(output/'best-model.pt',{'method':'long-language-domain','steps':step,'selection':'mean-validation-loss-not-contractual-approval'})
            if historical_best is None or score<historical_best['score']:
                historical_best={'score':score,'step':step,'metrics':metrics}
            payload={'long_format':1,'identity':identity,'weights':model.state_dict(),
                     'optimizer':optimizer.state_dict(),'scaler':scaler.state_dict(),
                     'step':step,'updates':updates,'tokens_seen':tokens_seen,'sampler_rng':rng.get_state(),
                     'torch_rng':torch.get_rng_state(),'cuda_rng':[torch.cuda.get_rng_state(i) for i in range(gpu_count)],
                     'historical_best':historical_best,'production_ready':False}
            tmp=output/'latest.tmp'; torch.save(payload,tmp)
            latest=output/'latest.pt'
            if latest.exists(): latest.replace(output/'previous.pt')
            tmp.replace(latest)
            record={'step':step,'metrics':metrics,'best_step_this_session':best_step,'elapsed_seconds':time.monotonic()-started}
            with (output/'metrics.jsonl').open('a') as f: f.write(json.dumps(record)+'\n')
            print(json.dumps({'event':'checkpoint',**record}),flush=True)
            last_save=time.monotonic()
        if time_limit:
            break
    if step==start_step: raise ValueError('Nenhum passo executado; ampliar orçamento')
    model.save(output/'model.pt',{'method':'long-language-domain','steps':step})
    report={'parameters':sum(p.numel() for p in model.parameters()),'start_step':start_step,'step':step,
            'updates':updates,'tokens_seen':tokens_seen,'elapsed_seconds':time.monotonic()-started,
            'initial':initial,'best_this_session':best_metrics,'best_step_this_session':best_step,
            'historical_best':historical_best,'latest_checkpoint':'latest.pt','best_model':'best-model.pt',
            'production_ready':False,'test_used':False,'identity':identity}
    (output/'report.json').write_text(json.dumps(report,indent=2))
    print(json.dumps({'event':'finished',**report}),flush=True)
    return report
