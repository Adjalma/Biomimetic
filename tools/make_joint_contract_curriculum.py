"""Synthetic full ET/PPU exercise curriculum, excluding reserved families."""
from hashlib import sha256
import json
from pathlib import Path
import random
from collections import Counter
from kuma_native.data import Example, read_examples
from kuma_native.model import ByteCodec
from tools.make_et_ppu_curriculum import CASES


def make_dataset(root: Path, train_per=256, valid_per=32, seed=6184):
    root.mkdir(parents=True, exist_ok=False);(root/'sources').mkdir()
    rng=random.Random(seed);rows=[]
    for split,family,obj,services in CASES:
        if split=='test':continue
        for j in range(train_per if split=='train' else valid_per):
            cid=f'jointfull-{family}-{j:04d}'
            site=f'Unidade fictícia {rng.randint(100,999)}'
            duration=f'{rng.randint(5,180)} dias'
            limit=rng.choice(['Não inclui aquisição de materiais','Não inclui serviços fora da área descrita','Não inclui atividades adicionais sem autorização'])
            chosen=rng.sample(services,rng.randint(1,len(services)))
            items=[]
            for i,(service,unit,_,acceptance) in zip(sorted(rng.sample(range(1,100),len(chosen))),chosen):
                qty=rng.choice([str(rng.randint(1,9999)),f'{rng.randint(1,99)},{rng.randint(10,99)}','não informada'])
                items.append((i,service,unit,qty,acceptance))
            facts=[f'Contrato fictício {cid}. Objeto: {obj}. Local: {site}. Prazo: {duration}. Limite: {limit}.']
            reordered=items[:];rng.shuffle(reordered)
            for i,s,u,q,a in reordered:
                facts.append(rng.choice([f'Item {i}: serviço {s}; unidade {u}; quantidade {q}; aceite: {a}.',f'Entrega {i}: quantidade {q}; serviço {s}; conferência {a}; unidade {u}.',f'Identificador {i}. Serviço = {s}. Medida = {u}. Quantitativo = {q}. Aceite = {a}.']))
            facts.append('Não inserir preços, normas não informadas nem itens adicionais. Não renumerar itens.')
            body='\n'.join(facts);p=root/'sources'/f'{cid}.md';p.write_text(body+'\n')
            common=(cid,family,cid,split,'support' if split=='train' else 'query',p.relative_to(root).as_posix(),sha256(p.read_bytes()).hexdigest())
            ppu='Item | Serviço | Unidade | Quantidade\n'+'\n'.join(f'{i} | {s} | {u} | {q}' for i,s,u,q,a in items)
            et=f'Objeto: {obj}.\nLocal: {site}.\nPrazo: {duration}.\nEscopo: '+'; '.join(s for _,s,_,_,_ in items)+'.\nMedição e aceite: '+'; '.join(f'{s} em {u}, mediante {a}' for _,s,u,_,a in items)+f'.\nLimites: {limit}.'
            for kind,prompt,target in [('ppu','Monte a PPU sem preços, ordenada pelos identificadores, sem alterar fatos.',ppu),('et','Elabore a ET resumida com objeto, local, prazo, escopo, medição, aceite e limites; use somente os fatos.',et)]:
                text=body+'\nPedido: '+prompt+'\nResposta:\n'
                assert len(ByteCodec.encode(text))+len(ByteCodec.encode(target))+1<=4096
                rows.append(Example(cid+'-'+kind,*common[1:],text,target,'synthetic_test','assistant-authored-not-human-reviewed'))
    path=root/'examples.jsonl';path.write_text('\n'.join(json.dumps(vars(e),ensure_ascii=False) for e in rows)+'\n')
    read_examples(path,root,True)
    manifest={'counts':dict(Counter(e.split for e in rows)), 'sha256':sha256(path.read_bytes()).hexdigest(),'synthetic':True,'test_used':False}
    (root/'manifest.json').write_text(json.dumps(manifest,indent=2))
    return manifest
