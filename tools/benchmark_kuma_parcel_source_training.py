from argparse import ArgumentParser
from pathlib import Path
import json
from time import perf_counter

import torch
from torch.nn import functional as F

from kuma_native.question_selector import question_vector
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_ppu_directive_learning import train, update

TRAIN={
 'válvulas': ('inspeção de válvulas','lotes'),
 'trilhos': ('conferência de trilhos','unidades'),
 'mapas': ('digitalização de mapas','caixas'),
 'bombas': ('ensaio de bombas','conjuntos'),
}
HELD={
 'treinamento': ('treinamento em Power BI','turmas'),
 'sensores': ('calibração de sensores','unidades'),
 'tubulação': ('inspeção de juntas','lotes'),
 'amostras': ('coleta de amostras','caixas'),
}
RETENTION={
 'guindastes': ('vistoria de guindastes','unidades'),
 'ventilação': ('limpeza de dutos','lotes'),
}

def examples(subject, unit, quantities, *, phase):
    layouts={
        'train': ('Ordem atual, item {item}: {subject}. Quantidade confirmada: {value} {unit}.',
                  'Ordem histórica, item {item}: {subject}. Quantidade anterior: {value} {unit}.',
                  'Minuta da ordem atual, item {item}: {subject}. Quantidade pendente.'),
        'held': ('Para a demanda em vigor, o item {item} de {subject} ficou confirmado em {value} {unit}.',
                 'O registro de uma contratação encerrada lista {value} {unit} em {subject}, item {item}.',
                 'Para {subject}, item {item}, a ficha desta demanda ainda aguarda confirmação do quantitativo.'),
        'support': ('A ordem que está valendo fixa {value} {unit} no item {item}, {subject}.',
                    'O pedido do ano passado registrava {value} {unit} no item {item}, {subject}.',
                    'Item atual {item}, {subject}: ainda falta definir quantas {unit}.'),
        'retention': ('O quantitativo vigente para {subject} no item {item} é de {value} {unit}, conforme registro atual.',
                      'Arquivo de uma revisão substituída: {subject}, item {item}, {value} {unit}.',
                      'Ficha atual do item {item}, {subject}: sem valor confirmado.'),
    }[phase]
    rows=[]
    for i,value in enumerate(quantities,2):
        for label, template in enumerate(layouts):
            rows.append((template.format(item=f'6.{i}',subject=subject,value=value,unit=unit),label))
    return rows

def main():
    torch.set_num_threads(2)
    parser = ArgumentParser(description='Compara classificadores experimentais de fontes fictícias para parcelas.')
    parser.add_argument('profile', type=Path)
    parser.add_argument('output', type=Path, help='Use uma pasta existente para o relatório e os adaptadores.')
    args = parser.parse_args()
    p = args.profile
    config=json.loads(p.read_bytes())
    start=perf_counter()
    view=UnifiedKuma.from_profile(p,config).view('encoder')
    parts={
        'train':{name:examples(*source,(4,8,13),phase='train') for name,source in TRAIN.items()},
        'held':{name:examples(*source,(9,16),phase='held') for name,source in HELD.items()},
        'support':{name:examples(*source,(7,),phase='support') for name,source in HELD.items()},
        'retention':{name:examples(*source,(11,14),phase='retention') for name,source in RETENTION.items()},
    }
    batches={}
    all_rows=[text for part in parts.values() for rows in part.values() for text,_ in rows]
    assert len(all_rows)==len(set(all_rows))
    for phase,families in parts.items():
        batches[phase]={}
        for name,rows in families.items():
            with view.lock, view.model.active(view.role), torch.no_grad():
                vectors=[]
                for text,_ in rows:
                    v=F.normalize(question_vector(view.model,text).chunk(2)[0],dim=0).cpu()
                    vectors.append(torch.cat((v,v.new_ones(1))))
                batches[phase][name]=(torch.stack(vectors),torch.tensor([label for _,label in rows]))
        print(phase,sum(len(labels) for _,labels in batches[phase].values()),flush=True)
    width=next(iter(batches['train'].values()))[0].shape[1]
    report={'active_checkpoint_sha256':config['checkpoint_sha256'],'promoted':False,
            'data':'entirely fictional','seed':231,'updates_per_method':24*4*len(TRAIN),'updates_per_adaptation':4,
            'labels':['current_confirmed','historical','current_pending'],'source_cases':parts,'results':{}}
    for method in ('sequential','reptile'):
        weight=train(batches['train'],width,reptile=method=='reptile')
        adapted={name:update(weight, support, 4) for name,support in batches['support'].items()}
        method_result={}
        for phase in ('held','retention'):
            rows=[]
            for name,(vectors,labels) in batches[phase].items():
                for label,vector in zip(labels.tolist(),vectors,strict=True):
                    rows.append(dict(family=name,expected=label,predicted=int((vector@weight).argmax()),
                                     adapted={key:int((vector@variant).argmax()) for key,variant in adapted.items()}))
            method_result[phase]={'total':len(rows),'correct':sum(row['expected']==row['predicted'] for row in rows),
                                  'false_current_confirmed':sum(row['expected']!=0 and row['predicted']==0 for row in rows),
                                  'cases':rows}
        report['results'][method]=method_result
        if method_result['held']['false_current_confirmed']:
            print(method,'rejected by false confirmations',flush=True)
        torch.save(weight,args.output.with_name(f'{args.output.stem}-{method}-experimental.pt'))
    report['duration_seconds']=round(perf_counter()-start,2)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    for method,r in report['results'].items():
        print(method,{p:(q['correct'],q['total'],q['false_current_confirmed']) for p,q in r.items()},flush=True)

if __name__=='__main__':
    main()
