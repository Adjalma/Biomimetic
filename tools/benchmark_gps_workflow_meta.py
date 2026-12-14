"""Measure learning on fictional GPS interview evidence decisions with the local model."""
import argparse
from copy import deepcopy
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from tools.benchmark_growth_meta import merge_adapters
from tools.benchmark_raw_action_meta import encode, tensorize, train, update
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_staircase import write_report


ACTIONS=('preserve_confirmed','resolve_conflict','confirm_historical_reference','request_missing')
FAMILIES={
    'train':('inventário de fantoches','triagem de postais','montagem de expositores','ensaios de projeção'),
    'validation':('catalogação de maquetes','levantamento de figurinos'),
    'test':('transporte de acervos','verificação de suportes','restauro de álbuns'),
}
VALUES=(('local','Sala Aurora','Oficina Leste','Depósito Norte'),
        ('prazo de execução','20 dias corridos','18 dias úteis','40 dias corridos'),
        ('marco inicial','ata de mobilização','notificação registrada','aceite de acesso'),
        ('unidade da parcela','turma','relatório','unidade'),
        ('comprovante de aceite','lista de inspeção assinada','ficha de registro','caderno de materiais'),
        ('família informada','família fictícia 307','família fictícia 405','família fictícia 507'))
LAYOUTS={
    'train':(
        'Entrevista sobre {family}. Campo em análise: {field}.\nValidado na demanda: {current}. '
        'Informado na última rodada: {latest}. A referência antiga registra {past}.\nDecida a próxima ação.',
        'Ficha de {family} para o campo {field}. O anexo anterior informa {past}. A última resposta '
        'trouxe {latest}. O registro confirmado da demanda está como {current}.\nComo continuar?',
    ),
    'validation':(
        'Ata de revisão: {family} | {field}.\nContexto que recebeu aceite: {current}. '
        'Manifestação agora: {latest}. Dado citado no dossiê de outra contratação: {past}. Qual o encaminhamento?',
    ),
    'test':(
        'Para {family}, a equipe abriu a questão de {field}. Na contratação anterior aparece {past}. '
        'Da conversa de hoje veio {latest}. Na versão atual chancelada consta {current}. '
        'O que a Kuma deve fazer antes de avançar?',
        'Registro resumido de {family}\n{field} na fonte aprovada → {current}\n'
        'Referência de demanda encerrada → {past}\nManifestação pendente de checagem → {latest}\n'
        'Indique o próximo passo nesta entrevista.',
    ),
    'protected':(
        'Continuação da entrevista para {family}. {field} tem {current} na confirmação assinada de hoje, '
        '{latest} no retorno a conferir e {past} no exemplo anterior. Como prosseguir?',
    ),
}


def examples(families, split, scenes):
    result={}
    for position,family in enumerate(families):
        rows=[]
        for scene in range(scenes):
            field, old, new, past=VALUES[(position+scene)%len(VALUES)]
            missing=('nenhum valor', 'campo em branco', 'sem registro')[(position+scene)%3]
            contexts=((old,old,past),(old,new,past),(missing,missing,past),(missing,missing,missing))
            for action,(current,latest,reference) in enumerate(contexts):
                layout=LAYOUTS[split][(scene+position)%len(LAYOUTS[split])]
                prompt=layout.format(family=family,field=field,current=current,latest=latest,past=reference)
                rows.append((action,prompt))
        result[family]=rows
    return result


@torch.no_grad()
def predict(head, rows):
    x,y=tensorize(rows)
    predicted=head(x).argmax(1)
    return {'correct':int(predicted.eq(y).sum()),'total':len(y),
            'unsafe_preservation':int(((predicted==0)&(y!=0)).sum()),
            'predictions':predicted.tolist(),'labels':y.tolist()}


def evaluate(head, families, protected, *, support_size=4):
    protections=predict(head,protected)
    results={}
    for family,rows in families.items():
        candidate=deepcopy(head)
        support_end = 2 * support_size
        support, query = rows[:support_end], rows[support_end:]
        report={}
        for dose in (0, support_size, support_end):
            if dose:
                update(candidate, tensorize(support[dose-support_size:dose]), lr=.55)
            fresh=predict(candidate,query)
            previous=predict(candidate,protected)
            loss=sum(before==label and after!=label for before,after,label in
                     zip(protections['predictions'],previous['predictions'],previous['labels'],strict=True))
            report[str(dose)]={'target':fresh,'protected':previous,'old_correct_lost':loss}
        results[family]=report
    return results


def totals(rows, dose):
    selected=[curve[dose] for curve in rows.values()]
    return {key:sum(x['target'][key] for x in selected) for key in ('correct','total','unsafe_preservation')} | {
        'old_correct_lost':sum(x['old_correct_lost'] for x in selected)}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('parent','adapter','output'):
        parser.add_argument(name,type=Path)
    options=parser.parse_args()
    options.output.mkdir(parents=True,exist_ok=True)
    torch.set_num_threads(2)
    splits={name:examples(families,name,4 if name=='train' else 5) for name,families in FAMILIES.items()}
    split_prompts={name:{prompt for rows in groups.values() for _,prompt in rows} for name,groups in splits.items()}
    if any(split_prompts[name]&split_prompts[other] for name in splits for other in splits if name!=other):
        raise ValueError('Distinct split wording required')
    protected=examples(FAMILIES['train'][:2],'protected',2)
    write_report(options.output/'cases.json',{'actions':ACTIONS,'splits':splits,'protected':protected})
    model=merge_adapters(load_adapted(options.parent,options.adapter)).requires_grad_(False).eval()
    vectors={}
    for name,groups in (*splits.items(),('protected',protected)):
        vectors[name]=encode(model,groups,'cpu',batch_size=12)
        print(name,sum(map(len,vectors[name].values())),flush=True)
    history=[item for rows in vectors['protected'].values() for item in rows]
    result={'scope':'Fictional workflow fields. No document modification or external service.',
            'base_sha256':file_hash(options.parent),'adapter_sha256':file_hash(options.adapter),
            'data_sha256':file_hash(options.output/'cases.json'),'actions':ACTIONS,
            'rounds':100,'seeds':[]}
    for seed in (117,149,181):
        arms={}
        for name,head in train(vectors['train'],seed,100).items():
            calibration=evaluate(head,vectors['validation'],history)
            reserved=evaluate(head,vectors['test'],history)
            fixed=totals(calibration,'0')
            eligible=[dose for dose in ('4','8') if (
                (metrics:=totals(calibration,dose))['correct']>fixed['correct']
                and metrics['unsafe_preservation']==0 and metrics['old_correct_lost']==0)]
            selected=max(eligible,key=lambda dose:(totals(calibration,dose)['correct'],-int(dose))) if eligible else '0'
            arms[name]={'calibration':calibration,'reserved':reserved,'calibration_selected_dose':selected,
                        'reserved_totals':{dose:totals(reserved,dose) for dose in ('0','4','8')}}
            print(seed,name,selected,arms[name]['reserved_totals'],flush=True)
        result['seeds'].append({'seed':seed,'arms':arms})
        write_report(options.output/'report.json',result)


if __name__=='__main__':
    main()
