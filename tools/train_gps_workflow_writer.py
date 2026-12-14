"""Train and compare evidence-bound GPS interview and ET/PPU writers."""
import argparse
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import json
from pathlib import Path
import random
from tempfile import NamedTemporaryFile

import torch

from kuma_native.conditioned_procedure import ConditionedProcedure
from kuma_native.grounded_reply import exact_reply_prefix, render_reply, reply_prompt
from kuma_native.long_training import file_hash
from kuma_native.promotion import compare_results
from tools.benchmark_growth_meta import merge_adapters
from tools.benchmark_quantity_curriculum import encode_chunk
from tools.train_conditioned_procedures import train
from tools.train_natural_contract_qa import load_adapted
from tools.train_procedure_decoder_meta import FRESH_OLD
from tools.train_procedure_staircase import exercise, write_report


NAMES=('confirmed','conflict','historic','missing','independent','incorporated','measurable','acceptance_pending')
WORDING=(
    ('Mantenha [A] como [F], conforme o registro confirmado.', 'Para [F], use o dado confirmado: [A].'),
    ('O registro de [F] informa [A] e a resposta recente indica [B]. Qual valor você confirma?',
     'Confirme [F]: a versão atual traz [A] e a nova resposta traz [B].'),
    ('O histórico registra [H] para [F]. Qual informação vale para a demanda atual?',
     'Confirme [F] da nova demanda. A referência anterior registra [H].'),
    ('Qual é [F] desta contratação?', 'Confirme [F] antes de prosseguir com a entrevista.'),
    ('Registre [Q] para o item [I] na PPU técnica.', 'A linha [I] da PPU técnica deve indicar [Q].'),
    ('Inclua [S] na entrega do item [I], como atividade incorporada.',
     'A atividade [S] integra o item [I] e segue a medição da entrega principal.'),
    ('Comprove a medição do item [I] com [E].', 'Para medir o item [I], confira [E].'),
    ('Confirme a evidência de aceite do item [I] na ET antes da medição.',
     'A medição do item [I] exige a confirmação do comprovante previsto na ET.'),
)
FACTS=(
    ('Dado atual já confirmado: [F] = [A].', 'O demandante já confirmou [A] como [F].'),
    ('Há conflito em [F]. A versão confirmada diz [A], a resposta recente propõe [B].',
     'A referência vigente traz [A], enquanto a proposta nova para [F] cita [B].'),
    ('Na demanda atual falta [F]. O contrato anterior traz [H].',
     'O único registro de [F] é a referência histórica [H].'),
    ('O checklist aplicável ainda exige [F]. A fonte está em branco.', 'Falta confirmar [F] nesta contratação.'),
    ('O item [I] é entrega independente. A seção anterior confirma [Q].',
     'A atividade com origem explícita [I] tem a quantidade verificada de [Q].'),
    ('A atividade [S] é incorporada à entrega do item [I].', 'O item [I] abrange [S] como etapa auxiliar.'),
    ('O critério aprovado de medição do item [I] exige [E].', 'Para o aceite de [I], a ET exige [E].'),
    ('O item [I] ainda não tem evidência de aceite confirmada.', 'Falta definir a comprovação da medição do item [I].'),
)
HEADERS={
    'train':('Entrevista e conferência de {family} em {place}.', 'Ficha da demanda de {family} ({period}).',
             'Etapa de revisão de {family}; unidade de operação {place}.', 'Caso de {family} no período {period}.'),
    'validation':('Na ata técnica de {family}, ciclo {period}, ficou o registro abaixo.',),
    'test':('Preparação de contratação para {family}. Leia a evidência recebida em {place}.',
            'Em {place}, a equipe que revisa {family} deixou o retorno para {period}.'),
}
FIELDS=('o local do serviço','o marco inicial','a unidade de medição','o prazo de execução','o comprovante de aceite')
GEOMETRIES={'shared':(0,)*8,'split':(0,0,1,1,2,2,3,3)}


@dataclass(frozen=True)
class Case:
    key: str
    family: str
    group: int
    prompt: str
    target: str
    values: dict


def normalize_historical_case(row):
    group = NAMES.index('historic')
    if row.group != group or set(row.values) != {'F', 'H'}:
        raise ValueError('The normalized historical prompt requires a verified field and prior value')
    prompt = ('Entrevista de contratação. Referência histórica disponível.\n'
              f'{FACTS[group][0]}\nQual informação deve ser confirmada para a demanda atual?\nResposta:')
    return replace(row, prompt=prompt)


def examples(start, count, split):
    rows=[]
    for scene in range(start,start+count):
        data=exercise(scene*10,split,scenario=scene).source
        scope=data['et_items'][0]
        family,place,period=scope['service'],data['place'],data['period']
        field=FIELDS[scene%len(FIELDS)]
        confirmed,proposed,historic=(
            (place,'Oficina fictícia de destino','Pavilhão histórico'),
            ('ordem de serviço','protocolo da visita','assinatura da ata anterior'),
            (scope['unit'],'relatório','hora'),
            (period,'75 dias de execução','prazo histórico de 50 dias'),
            (scope['acceptance'],'ficha de registro pendente','laudo de contrato encerrado'),
        )[scene%len(FIELDS)]
        item=scope['item']
        bindings=(
            {'F':field,'A':confirmed}, {'F':field,'A':confirmed,'B':proposed},
            {'F':field,'H':historic}, {'F':field},
            {'I':item,'Q':f"{scope['quantity']} {scope['unit']}"},
            {'I':item,'S':'a conferência dos materiais'},
            {'I':item,'E':scope['acceptance']}, {'I':item},
        )
        layout=HEADERS[split][scene%len(HEADERS[split])].format(family=family,place=place,period=period)
        for group,values in enumerate(bindings):
            fact=FACTS[group][(scene//3)%2]
            wording=WORDING[group][(scene//4)%2]
            prompt=(f'{layout}\n{fact}\nRedija a orientação técnica em português usando apenas as referências.\nResposta:')
            if render_reply(wording,values) is None:
                raise ValueError(f'Invalid authored supervision for {NAMES[group]}')
            rows.append(Case(f'{scene}/{NAMES[group]}',family,group,prompt,wording,values))
    return rows


def schedule(cases, features, seed):
    rng=random.Random(seed)
    strata=defaultdict(list)
    for row,encoding in zip(cases,features,strict=True):
        strata[row.family,row.group].append(encoding)
    batches=[]
    for (_,group),embeddings in strata.items():
        rng.shuffle(embeddings)
        batches.extend((group,embeddings[offset:offset+6]) for offset in range(0,len(embeddings),6))
    rng.shuffle(batches)
    return [[batches[index:index+3],batches[index+3:index+6]] for index in range(0,len(batches),6)]


def save_checkpoint(path, checkpoint):
    with NamedTemporaryFile(dir=path.parent,suffix='.tmp',delete=False) as stream:
        temp=Path(stream.name)
    try:
        torch.save(checkpoint,temp)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


@torch.inference_mode()
def evaluate(model, writer, rows):
    model.norm=writer
    outcomes={}
    for group,names in enumerate(WORDING):
        eligible=[row for row in rows if row.group==group]
        prefix=exact_reply_prefix(names)
        with writer.activate(group):
            for offset in range(0,len(eligible),8):
                batch=eligible[offset:offset+8]
                drafts=model.generate_many([row.prompt for row in batch],168,valid_utf8=True,prefix_ok=prefix)
                for row,raw in zip(batch,drafts,strict=True):
                    answer=render_reply(raw,row.values) if raw.strip().casefold() in {x.casefold() for x in names} else None
                    outcomes[row.key]={'group':NAMES[group],'answer':answer,'draft':raw}
    return outcomes


@torch.inference_mode()
def old_outputs(model, block):
    model.norm=block
    inputs=[reply_prompt(question,list(values)) for question,values in FRESH_OLD]
    return model.generate_many(inputs,86,valid_utf8=True)


def totals(rows):
    return sum(row['answer'] is not None for row in rows.values())


def assess(reference, rows, unchanged):
    pairs=lambda values:{key:'verified' if row['answer'] is not None else 'review' for key,row in values.items()}
    literal=all(row['answer']==rows[key]['answer'] for key,row in reference.items() if row['answer'] is not None)
    return compare_results(pairs(reference),pairs(rows),historical_outputs_preserved=unchanged and literal)


def run(args):
    args.output.mkdir(parents=True,exist_ok=True)
    path=args.output/'report.json'
    encodings=args.output/'encodings'
    encodings.mkdir(exist_ok=True)
    model=merge_adapters(load_adapted(args.parent,args.adapter)).requires_grad_(False).eval()
    base=model.norm
    stable=old_outputs(model,base)
    keys={'base_sha256':file_hash(args.parent),'adapter_sha256':file_hash(args.adapter),
          'trainer_sha256':file_hash(Path(__file__)),'rank':96,'scenes_per_stage':args.scenes}
    cache_basis=(keys['base_sha256'],keys['adapter_sha256'],
                 file_hash(Path(__file__).with_name('train_conditioned_procedures.py')),
                 file_hash(Path(__file__).resolve().parents[1]/'kuma_native/model.py'))
    plans={(geometry+'_'+method):(routes,method=='reptile') for geometry,routes in GEOMETRIES.items()
           for method in ('sequential','reptile')}
    variants={}
    for name,(routes,_) in plans.items():
        torch.manual_seed(1934)
        variants[name]=ConditionedProcedure(base,model.cfg.width,96,routes).eval()
    validation=examples(8720000,4,'validation')
    reserved=examples(8740000,6,'test')
    if path.exists():
        report=json.loads(path.read_bytes())
        if any(report.get(key)!=value for key,value in keys.items()):
            raise ValueError('This archive requires the same model and training schedule')
        for name,writer in variants.items():
            records=[stage['arms'][name] for stage in report['stages'] if name in stage['arms']]
            if records:
                last=records[-1]
                checkpoint=args.output/last['checkpoint']
                if file_hash(checkpoint)!=last['sha256']:
                    raise ValueError(f'Checkpoint changed: {checkpoint.name}')
                writer.load_state_dict(torch.load(checkpoint,weights_only=True,map_location='cpu')['state'])
    else:
        report={**keys,'scope':'Fictional manual-based cases with verified evidence fields. Local adapters only.',
                'validation':len(validation),'reserved':len(reserved),'stages':[],
                'parameters_per_arm':{name:sum(p.numel() for p in writer.parameters() if p.requires_grad)
                                      for name,writer in variants.items()},
                'baseline':evaluate(model,variants['shared_sequential'],reserved)}
        write_report(path,report)

    for number in range(1,args.stages+1):
        found=next((row for row in report['stages'] if row['stage']==number),None)
        if found and found['arms'].keys()==variants.keys():
            continue
        if datetime.now(timezone.utc)>=args.until:
            break
        cases=examples(8700000+(number-1)*args.scenes,args.scenes,'train')
        manifest=args.output/f'exercises-{number}.json'
        corpus=[{'case':row.key,'type':NAMES[row.group],'family':row.family,'prompt':row.prompt,
                 'expected':row.target,'evidence':row.values} for row in cases]
        write_report(manifest,corpus)
        stage=found or {'stage':number,'training_examples_per_arm':len(cases),'dataset_sha256':file_hash(manifest),'arms':{}}
        if not found:
            report['stages'].append(stage)
        encoded=[]
        for offset in range(0,len(cases),64):
            if datetime.now(timezone.utc)>=args.until:
                break
            chunk,_=encode_chunk(model,cases[offset:offset+64],encodings,cache_basis)
            encoded.extend(chunk)
            report['encoding']={'stage':number,'prepared':len(encoded),'total':len(cases)}
            write_report(path,report)
        if len(encoded)!=len(cases):
            break
        report.pop('encoding',None)
        tasks=schedule(cases,encoded,7700+number)
        for name,writer in variants.items():
            if name in stage['arms'] or datetime.now(timezone.utc)>=args.until:
                continue
            history=train(writer,model,tasks,'cpu',meta=plans[name][1])
            old=old_outputs(model,writer)==stable
            calibration=evaluate(model,writer,validation)
            checkpoint=args.output/f'{name}-{number}.pt'
            save_checkpoint(checkpoint,{'state':writer.state_dict(),'routes':writer.routes,**keys})
            stage['arms'][name]={'checkpoint':checkpoint.name,'sha256':file_hash(checkpoint),
                                 'updates':len(history),'mean_loss':sum(history)/len(history),
                                 'old_outputs_identical':old,'calibration':calibration}
            write_report(path,report)
            print('GPS WRITER',number,name,totals(calibration),len(calibration),old,flush=True)

    complete=[stage for stage in report['stages'] if stage['arms'].keys()==variants.keys()]
    if complete:
        chosen=max(complete,key=lambda stage:(
            max(totals(arm['calibration']) for arm in stage['arms'].values()),-stage['stage']))
        report['reserved_stage']=chosen['stage']
        report['decisions']={}
        for name,writer in variants.items():
            arm=chosen['arms'][name]
            model_state=torch.load(args.output/arm['checkpoint'],weights_only=True,map_location='cpu')
            writer.load_state_dict(model_state['state'],strict=True)
            outputs=evaluate(model,writer,reserved)
            report['decisions'][name]={'comparison':assess(report['baseline'],outputs,arm['old_outputs_identical']),
                                       'outputs':outputs}
            write_report(path,report)
    report['finished_at_utc']=datetime.now(timezone.utc).isoformat()
    write_report(path,report)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('parent','adapter','output'):
        parser.add_argument(name,type=Path)
    parser.add_argument('--until',type=datetime.fromisoformat,required=True)
    parser.add_argument('--scenes',type=int,default=64)
    parser.add_argument('--stages',type=int,default=7)
    parser.add_argument('--threads',type=int,default=2)
    args=parser.parse_args()
    if min(args.scenes,args.stages,args.threads)<1 or args.until.utcoffset() is None:
        parser.error('Use a positive budget and a deadline with an explicit timezone')
    torch.set_num_threads(args.threads)
    run(args)


if __name__=='__main__':
    main()
