"""Independent fictional mini-contract benchmark, local evaluation only."""
import json
from hashlib import sha256
from pathlib import Path
import random
import sys
from kuma_native.data import Example, read_examples
from kuma_native.model import ByteCodec

# All families are different from the original and corrective curricula.
FAMILIES={
 'horticultura': ('produção de mudas em viveiro fictício', [('Seleção de muda','muda','ficha de inspeção por muda'),('Transplante autorizado','bandeja','registro das bandejas aceitas')]),
 'encadernacao': ('encadernação de documentos de um acervo fictício', [('Encadernação de volume','volume','registro de conferência do volume'),('Recomposição de capa','capa','vistoria visual documentada')]),
 'sinalizacao': ('implantação de sinalização interna fictícia', [('Fixação de placa','placa','registro de localização e aceite'),('Conferência de legenda','legenda','lista conferida de legendas')]),
 'ceramica': ('conservação de peças cerâmicas de exposição fictícia', [('Limpeza de peça cerâmica','peça','ficha individual aprovada'),('Registro fotográfico de conjunto','conjunto','arquivo identificado e aceito')]),
 'tapeçaria': ('lavagem de tapetes de uma unidade fictícia', [('Lavagem de tapete','m²','registro de área e vistoria'),('Conferência de lote','lote','lista de recebimento assinada')]),
 'embalagem': ('preparação de embalagens para uma mostra fictícia', [('Montagem de embalagem','caixa','conferência dimensional da caixa'),('Identificação de pacote','pacote','etiqueta e registro de identificação')]),
 'cartografia': ('organização de mapas de uma exposição fictícia', [('Conferência de prancha','prancha','lista de pranchas verificadas'),('Montagem de painel cartográfico','painel','vistoria do painel instalado')]),
 'figurino': ('organização de figurinos de uma apresentação fictícia', [('Conferência de figurino','figurino','ficha de inventário individual'),('Reparo de costura autorizado','costura','registro de reparo aceito')]),
}

def make_dataset(root:Path,seed=9271,variants=3):
    if variants<1:raise ValueError('invalid variants')
    root.mkdir(parents=True,exist_ok=False);(root/'sources').mkdir();rng=random.Random(seed);rows=[];checks={}
    for family,(obj,services) in FAMILIES.items():
        for v in range(1,variants+1):
            cid=f'indep-{family}-{v:02d}'; site=f'Unidade Aurora {rng.randint(21,99)}'; term=f'{rng.randint(12,57)} dias'
            items=[(i,s,u,str(rng.randint(17,975)),e) for i,(s,u,e) in enumerate(services,1)]
            if v==2: items[0]=(items[0][0],items[0][1],items[0][2],'não informada',items[0][4])
            if v==3: items.reverse()
            facts=f'Contrato inteiramente fictício {cid}. Objeto: {obj}. Local: {site}. Prazo: {term}.\n'+'\n'.join(f'Item {i}: serviço {s}; unidade {u}; quantidade {q}; aceite: {e}.' for i,s,u,q,e in items)+'\nNão inclui aquisição de materiais. Relatórios e registros integram o item correspondente. Não há norma fornecida. Não inserir preços nem inventar dados.'
            source=root/'sources'/f'{cid}.md';source.write_text('# Cenário fictício para avaliação independente\n'+facts+'\n',encoding='utf-8');hash=sha256(source.read_bytes()).hexdigest();items.sort()
            ppu='Item | Serviço | Unidade | Quantidade\n'+'\n'.join(f'{i} | {s} | {u} | {q}' for i,s,u,q,e in items)
            et=f'Objeto: {obj}.\nLocal: {site}.\nPrazo: {term}.\nEscopo: '+'; '.join(s for _,s,_,_,_ in items)+'.\nMedição: '+'; '.join(f'{s} em {u}, somente após {e}' for _,s,u,_,e in items)+'.\nLimites: não inclui aquisição de materiais; relatórios integram os itens correspondentes.'
            for task,question,target in [('ppu','Estruture a PPU sem preços, em ordem dos identificadores e sem mudar serviços, unidades ou quantitativos.',ppu),('et','Redija uma ET resumida em seções de objeto, local, prazo, escopo, medição e limites. Use exclusivamente os fatos do contrato.',et)]:
                p=f'{facts}\nPedido: {question}\nResposta:\n';eid=cid+'-'+task;row=Example(eid,family,cid,'test','query',source.relative_to(root).as_posix(),hash,p,target,'synthetic_test','assistant-authored-not-human-reviewed');rows.append(row)
                if task=='et':checks[eid]={'required_phrases':[obj,site,term,*[s for _,s,_,_,_ in items],*[e for _,_,_,_,e in items],'não inclui aquisição de materiais'],'scope':'literal phrase coverage, not semantic correctness'}
    assert all(len(ByteCodec.encode(e.prompt))+len(ByteCodec.encode(e.target))+1<=4096 for e in rows)
    path=root/'examples.jsonl';path.write_text('\n'.join(json.dumps(vars(e),ensure_ascii=False) for e in rows)+'\n',encoding='utf-8');read_examples(path,root,True)
    (root/'checks.json').write_text(json.dumps(checks,ensure_ascii=False,indent=2),encoding='utf-8')
    manifest={'families':list(FAMILIES),'contracts':len(rows)//2,'cases':len(rows),'seed':seed,'dataset_sha256':sha256(path.read_bytes()).hexdigest(),'checks_sha256':sha256((root/'checks.json').read_bytes()).hexdigest(),'test_only':True,'synthetic':True,'human_reviewed':False,'production_ready':False}
    (root/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8');return manifest

if __name__=='__main__':print(json.dumps(make_dataset(Path(sys.argv[1])),ensure_ascii=False,indent=2))
