"""New synthetic fact-copy curriculum for PPU; excludes all reserved families."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import random
import sys

from kuma_native.data import Example, read_examples
from kuma_native.model import ByteCodec
from tools.make_et_ppu_curriculum import CASES


def make_dataset(root: Path, train_per_family: int = 128, validation_per_family: int = 32, seed: int = 384):
    if min(train_per_family, validation_per_family) < 1:
        raise ValueError('Positive counts required')
    root.mkdir(parents=True, exist_ok=False)
    (root/'sources').mkdir()
    rng = random.Random(seed)
    rows = []
    for split, family, obj, services in CASES:
        if split == 'test':
            continue
        n = train_per_family if split == 'train' else validation_per_family
        for index in range(n):
            cid = f'grounding-{family}-{index+1:04d}'
            count = rng.randint(1, len(services))
            chosen = rng.sample(services, count)
            ids = sorted(rng.sample(range(1, 21), count))
            items = []
            for item_id, (service, unit, _, evidence) in zip(ids, chosen):
                qty = str(rng.randint(1, 9999))
                if rng.random() < .12: qty = 'não informada'
                if rng.random() < .08: unit = 'não informada'
                items.append((item_id, service, unit, qty, evidence))
            shuffled = items[:]; rng.shuffle(shuffled)
            facts = [f'Contrato fictício {cid}. Objeto: {obj}. Prazo administrativo: {rng.randint(5,90)} dias; não representa quantidade de serviço.']
            for i, service, unit, qty, evidence in shuffled:
                template = rng.randrange(3)
                if template == 0: facts.append(f'Item {i}: {service}; unidade {unit}; quantidade {qty}; evidência: {evidence}.')
                elif template == 1: facts.append(f'Entrega {i} — quantidade: {qty}; unidade: {unit}; serviço: {service}; conferência: {evidence}.')
                else: facts.append(f'Identificador {i}. Serviço confirmado = {service}. Medida = {unit}. Quantitativo = {qty}. Aceite: {evidence}.')
            facts.append('Não incluir preços, normas não fornecidas, relatórios como novos itens ou quantidades estimadas. Ordenar pelo identificador existente; não renumerar.')
            body='\n'.join(facts)
            target='Item | Serviço | Unidade | Quantidade\n'+'\n'.join(f'{i} | {s} | {u} | {q}' for i,s,u,q,_ in items)
            prompt=body+'\nPedido: Estruture a PPU em tabela, preservando exatamente os dados confirmados.\nResposta:\n'
            source=root/'sources'/f'{cid}.md'; source.write_text('# Caso inteiramente fictício, não revisado por especialista\n'+body+'\n',encoding='utf-8')
            rows.append(Example(cid+'-ppu',family,cid,split,'support' if split=='train' else 'query',source.relative_to(root).as_posix(),sha256(source.read_bytes()).hexdigest(),prompt,target,'synthetic_test','assistant-authored-not-human-reviewed'))
    assert all(len(ByteCodec.encode(e.prompt))+len(ByteCodec.encode(e.target))+1<=4096 for e in rows)
    path=root/'examples.jsonl'; path.write_text('\n'.join(json.dumps(vars(e),ensure_ascii=False) for e in rows)+'\n',encoding='utf-8')
    read_examples(path,root,True)
    manifest={'counts':dict(Counter(e.split for e in rows)), 'seed':seed,'synthetic':True,'human_reviewed':False,'reserved_used':False,'production_ready':False,'sha256':sha256(path.read_bytes()).hexdigest()}
    (root/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    return manifest

if __name__=='__main__':
    print(json.dumps(make_dataset(Path(sys.argv[1])),ensure_ascii=False,indent=2))
