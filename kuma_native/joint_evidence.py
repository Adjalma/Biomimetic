"""Multitask source-span adapter for the 198M Kuma: PPU and ET evidence.

The original backbone is frozen. No GPS integration, no automatic deployment.
Synthetic source labels are generated before training, not from model guesses.
"""
import hashlib
import json
import random
import time
from pathlib import Path

import torch
from torch import nn
from torch.nn.functional import cross_entropy
from torch.nn.utils.rnn import pad_sequence

from .continuation import load_parent
from .evidence_learning import features
from .evidence_runtime import ACTIVE_198M_SHA, ACTIVE_198M_PARAMETERS
from .long_training import file_hash


def line_with_spans(labels, values, order, separator=' ; '):
    line = ''
    spans = [-100] * 10
    for i in order:
        if line:
            line += separator
        line += labels[i] + ': '
        start = len(line.encode())
        line += values[i]
        spans[2*i:2*i+2] = [start, len(line.encode())-1]
    return line, spans


def corpus(cases, per_family=128, seed=1938):
    """Generate varied item and header rows by family, excluding all test families."""
    rng = random.Random(seed)
    result = {'train': [], 'validation': []}
    for split, family, obj, services in cases:
        if split not in result:
            continue
        for i in range(per_family):
            cid = f'{family}-{i}'
            site = f'Unidade fictícia {rng.randint(100,999)}'
            deadline = f'{rng.randint(5,180)} dias'
            limit = rng.choice(['Não inclui aquisição de materiais','Não inclui atividades fora da área indicada','Sem serviços adicionais sem autorização'])
            order = list(range(4));rng.shuffle(order)
            labels = rng.choice([['Objeto','Local','Prazo','Limite'],['Escopo geral','Unidade de execução','Duração','Exclusões']])
            line,span = line_with_spans(labels,[obj,site,deadline,limit],order)
            result[split].append((family,cid,1,line,span))
            chosen=rng.sample(services,rng.randint(1,len(services)))
            for ident, (service,unit,_,acceptance) in zip(rng.sample(range(1,99),len(chosen)),chosen):
                qty=rng.choice([str(rng.randint(1,9999)),f'{rng.randint(1,99)},{rng.randint(10,99)}','não informada'])
                labels=rng.choice([['Item','Serviço','Unidade','Quantidade','Aceite'],['Identificador','Entrega','Medida','Quantitativo','Conferência']])
                order=list(range(5));rng.shuffle(order)
                line,span=line_with_spans(labels,[str(ident),service,unit,qty,acceptance],order)
                result[split].append((family,cid,0,line,span))
    return result


class JointSpanHead(nn.Module):
    def __init__(self, width, hidden=128, *, adapt_location=False):
        super().__init__()
        self.proj=nn.Linear(width,hidden)
        self.task=nn.Embedding(2,hidden)
        self.context=nn.GRU(hidden,hidden,batch_first=True,bidirectional=True)
        self.output=nn.Linear(hidden*2,10)
        self.location = nn.Linear(hidden * 2, 2) if adapt_location else None

    def forward(self,x,kinds,lengths):
        x=self.proj(x)+self.task(kinds)[:,None,:]
        packed=nn.utils.rnn.pack_padded_sequence(x,lengths.cpu(),batch_first=True,enforce_sorted=False)
        out,_=self.context(packed)
        out,_=nn.utils.rnn.pad_packed_sequence(out,batch_first=True,total_length=x.shape[1])
        logits=self.output(out).transpose(1,2)
        if self.location is not None:
            location = self.location(out).transpose(1, 2)
            location = torch.where(kinds[:, None, None] == 1, location, logits[:, 2:4])
            logits = torch.cat((logits[:, :2], location, logits[:, 4:]), dim=1)
        mask=torch.arange(x.shape[1],device=x.device)[None,:]>=lengths.to(x.device)[:,None]
        return logits.masked_fill(mask[:,None,:],-1e4)


def collate(rows, device):
    tensors=[r[0] for r in rows]
    lengths=torch.tensor([len(x) for x in tensors])
    return pad_sequence(tensors,batch_first=True).float().to(device),torch.tensor([r[1] for r in rows],device=device), lengths,torch.tensor([r[2] for r in rows],device=device)


@torch.no_grad()
def evaluate(head,rows,device,batch_size=32):
    head.eval(); stats={str(i):{'lines':0,'exact_lines':0,'fields':0,'exact_fields':0} for i in (0,1)}
    for start in range(0,len(rows),batch_size):
        x,k,lengths,y=collate(rows[start:start+batch_size],device)
        pred=head(x,k,lengths).argmax(-1)
        for a,b,kind in zip(pred.cpu(),y.cpu(),k.cpu()):
            mask=b[::2]!=-100
            hits=((a[::2]==b[::2])&(a[1::2]==b[1::2]))[mask]
            s=stats[str(int(kind))];s['lines']+=1;s['fields']+=len(hits)
            s['exact_fields']+=int(hits.sum());s['exact_lines']+=int(hits.all())
    return stats


def fit(parent, cases, output, *, device='cuda', per_family=256, epochs=60, max_seconds=32400, seed=1938, batch_size=32):
    start=time.monotonic()
    if file_hash(parent)!=ACTIVE_198M_SHA:
        raise ValueError('Only active 198M base allowed')
    torch.manual_seed(seed);torch.set_num_threads(4);rng=random.Random(seed)
    model=load_parent(parent).to(device).eval().requires_grad_(False)
    assert sum(p.numel() for p in model.parameters())==ACTIVE_198M_PARAMETERS
    data=corpus(cases,per_family,seed)
    assert not ({r[0] for r in data['train']}&{r[0] for r in data['validation']})
    output.mkdir(parents=True,exist_ok=False)
    raw=json.dumps(data,ensure_ascii=False)
    (output/'synthetic-corpus.json').write_text(raw)
    cached={}
    for split,rows in data.items():
        cached[split]=[]
        for i,(_,_,kind,line,span) in enumerate(rows):
            if time.monotonic()-start>max_seconds:
                raise TimeoutError('Budget exhausted during feature extraction; base intact')
            cached[split].append((features(model,line).half(),kind,span))
            if (i+1)%512==0: print(split,'features',i+1,'/',len(rows),flush=True)
    del model
    if device=='cuda':torch.cuda.empty_cache()
    head=JointSpanHead(768).to(device)
    optimizer=torch.optim.AdamW(head.parameters(),lr=.001)
    baseline=evaluate(head,cached['validation'],device)
    best_score=-1;history=[];patience=0
    for epoch in range(epochs):
        if time.monotonic()-start>=max_seconds:break
        head.train();rng.shuffle(cached['train']);loss_sum=0
        for i in range(0,len(cached['train']),batch_size):
            if time.monotonic()-start>=max_seconds:break
            x,k,lengths,y=collate(cached['train'][i:i+batch_size],device)
            optimizer.zero_grad(set_to_none=True)
            loss=cross_entropy(head(x,k,lengths).flatten(0,1),y.flatten(),ignore_index=-100)
            if not torch.isfinite(loss):raise ValueError('Nonfinite loss')
            loss.backward();nn.utils.clip_grad_norm_(head.parameters(),1.)
            optimizer.step();loss_sum+=float(loss.detach())
        metrics=evaluate(head,cached['validation'],device)
        score=min(s['exact_lines']/s['lines'] for s in metrics.values())
        record={'epoch':epoch+1,'loss_sum':loss_sum,'validation':metrics,'score':score}
        history.append(record);print(json.dumps(record),flush=True)
        if score>best_score:
            best_score=score;patience=0
            torch.save({'format':'kuma-joint-span-v1','parent_sha256':ACTIVE_198M_SHA,'weights':{k:v.cpu() for k,v in head.state_dict().items()}},output/'best-joint-head.pt')
        else:patience+=1
        report={'backbone_parameters':ACTIVE_198M_PARAMETERS,'trained_parameters':sum(p.numel() for p in head.parameters()),'parent_sha256':ACTIVE_198M_SHA,'backbone_frozen':True,'dataset_sha256':hashlib.sha256(raw.encode()).hexdigest(),'counts':{k:len(v) for k,v in data.items()},'baseline':baseline,'history':history,'best_score':best_score,'elapsed_seconds':time.monotonic()-start,'production_ready':False,'synthetic':True,'task_mapping':{'0':'PPU + acceptance','1':'ET header fields'},'complete_contracts_tested':False}
        (output/'report.json').write_text(json.dumps(report,indent=2))
        if patience>=10:break
    return report
