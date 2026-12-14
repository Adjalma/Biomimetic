"""Test joint audited replies while preserving the existing per-item writer."""
import argparse
from dataclasses import dataclass, replace
from itertools import product
import json
from pathlib import Path
import time

import torch

from kuma_native.grounded_reply import exact_reply_prefix, render_reply
from kuma_native.long_training import file_hash
from tools.benchmark_quantity_branching import learn, measure, new_writer
from tools.benchmark_quantity_curriculum import ACTION, load_parent, validation_cases
from tools.benchmark_quantity_distractors import ANSWERS, MARKERS
from tools.train_conditioned_procedures import cache
from tools.train_procedure_staircase import write_report


TRAIN = (
    'Compare o quadro de {subject}.\n{lines}\n'
    'Registre a correção dos dois itens na ordem [{first}], [{second}].',
    'A conferência de {subject} revelou duas diferenças.\n{lines}\n'
    'Escreva duas orientações completas, começando por [{first}] e depois [{second}].',
    'Devolução do quadro de {subject}.\n{lines}\n'
    'Em uma resposta com dois períodos, diga a correção de [{first}] e a de [{second}].',
)
RESERVE = (
    'A revisão documental de {subject} voltou com os registros abaixo.\n'
    '{lines}\nPreciso da correção de [{first}] em primeiro lugar e depois da de [{second}].',
    'Anotações de correção de {subject}.\n{lines}\n'
    'Na sequência indicada, apresente a devolutiva de [{first}] e a de [{second}].',
    'Planilha de ajuste de {subject}. Pessoa responsável solicita primeiro [{first}], '
    'então [{second}].\n{lines}\nInforme as duas correções mantendo a ordem pedida.',
)
REPLIES = tuple(
    tuple(' '.join(sentences) for sentences in product(ANSWERS[first],ANSWERS[second]))
    for first,second in ((0,1),(1,0))
)
EXACT = tuple({value.casefold() for value in options} for options in REPLIES)


@dataclass(frozen=True)
class Pair:
    input: object
    ordered: tuple
    order: int


def samples(seed, split, size, templates):
    first=validation_cases(seed,split,size)
    second=validation_cases(seed+1000,split,size)
    cases=[]
    for index,(left,right) in enumerate(zip(first,second,strict=True)):
        order=index%2
        indexed=(left,right)
        layout=templates[index%len(templates)]
        expected=(order,1-order)
        markers=[MARKERS[key][0] for key in expected]
        fields = {letter:row.values[plain] for row, keys in zip(indexed,MARKERS,strict=True)
                  for letter,plain in zip(keys,MARKERS[0],strict=True)}
        lines=[f'Item [{item}] | ET [{et}] | PPU [{ppu}].' for item,et,ppu in MARKERS]
        if index//2%2:
            lines.reverse()
        prompt=layout.format(subject=left.family,lines='\n'.join(lines),
                             first=markers[0],second=markers[1])+'\nResposta:'
        target=REPLIES[order][(index//2)%len(REPLIES[order])]
        case=replace(left,prompt=prompt,target=target,values=fields)
        cases.append(Pair(case,tuple(indexed[i] for i in expected),order))
    return cases


@torch.inference_mode()
def generate(model, branch, test):
    model.norm=branch
    accepted=exact_reply_prefix(REPLIES[0]+REPLIES[1])
    result=[]
    begin=time.monotonic()
    with branch.activate(ACTION):
        for offset in range(0,len(test),8):
            batch=test[offset:offset+8]
            drafts=model.generate_many([pair.input.prompt for pair in batch],245,valid_utf8=True,
                                       prefix_ok=accepted)
            for pair,draft in zip(batch,drafts,strict=True):
                normalized=draft.strip().casefold()
                response=render_reply(draft,pair.input.values) if normalized in EXACT[pair.order] else None
                result.append({'items':[row.values['I'] for row in pair.ordered],'answer':response,'draft':draft,
                               'outcome':'verified' if response else (
                                'wrong_order' if normalized in EXACT[1-pair.order] else 'incomplete'
                               )})
    return result, round(time.monotonic()-begin,3)


def counts(rows):
    return {status:sum(row['outcome']==status for row in rows)
            for status in ('verified','wrong_order','incomplete')}


def run(args):
    args.output.mkdir(parents=True,exist_ok=True)
    model,frozen,hashes=load_parent(args)
    validated=torch.load(args.validated,weights_only=True,map_location='cpu')
    basis=file_hash(args.validated)
    if (validated['base_sha256'],validated['adapter_sha256'],validated['parent_writer_sha256'],
        validated['route'])!=(*hashes,file_hash(args.initial),ACTION):
        raise ValueError('Unexpected foundation for the selected quantity writer')
    stable=new_writer(frozen,validated['inserted_width'],model)
    stable.load_state_dict(validated['state'],strict=True)
    stable.requires_grad_(False)
    marked=torch.load(args.marked,weights_only=True,map_location='cpu')
    if marked['parent_sha256']!=basis:
        raise ValueError('The single-item selection candidate does not share the same basis')
    prior=new_writer(stable,marked['width'],model)
    whole=prior.state_dict()
    whole.update(marked['residual'])
    prior.load_state_dict(whole,strict=True)
    prior.requires_grad_(False)
    train=[
        cache(model,[pair.input for pair in samples(8200000+i*3000,'train',18,(layout,))],'cpu')
        for i,layout in enumerate(TRAIN)
    ]
    test=samples(8300000,'test',24,RESERVE)
    source=validation_cases(7630000,'test',12)
    detached=[row for pair in test for row in pair.ordered]
    began=time.monotonic()
    separated=measure(model,stable,detached)
    report={'scope':'Fictional joint composition, verified text for both items, explicit requested order.',
            'training_cases':sum(map(len,train)), 'test_pairs':len(test),'base_sha256':hashes[0],
            'reference':{},'arms':{}}
    report['reference']['item_by_item']={
        'verified':sum(all(separated[item.values['I']]['accepted'] is not None for item in pair.ordered)
                       for pair in test),'seconds':round(time.monotonic()-began,3),
    }
    for name, branch in (('stable',stable),('item_selection',prior)):
        scores,seconds=generate(model,branch,test)
        report['reference'][name]={'counts':counts(scores),'seconds':seconds,'rows':scores}
    filename=args.output/'report.json'
    write_report(filename,report)
    print('BASELINES', {name: record.get('counts',record) for name,record in report['reference'].items()},flush=True)
    for name, parent, episodic in (
        ('joint_sequential',stable,False),
        ('joint_inherited',prior,False),
        ('joint_inherited_episodic',prior,True),
    ):
        branch=new_writer(parent,32,model)
        training=learn(model,branch,train,episodic=episodic,rounds=args.rounds)
        observed,seconds=generate(model,branch,test)
        single=measure(model,branch,source)
        report['arms'][name]={'counts':counts(observed),'seconds':seconds,'rows':observed,
                              'single_correct':sum(bool(item['accepted']) for item in single.values()),
                              'training':training}
        if report['arms'][name]['counts']['verified']>report['reference']['stable']['counts']['verified']:
            checkpoint=args.output/f'{name}.pt'
            torch.save({'parent':file_hash(args.marked) if parent is prior else basis, 'width':32,
                        'residual':{n:v for n,v in branch.state_dict().items() if not n.startswith('parent.')}},
                       checkpoint)
            report['arms'][name]['checkpoint_sha256']=file_hash(checkpoint)
        write_report(filename,report)
        print(name,counts(observed),report['arms'][name]['single_correct'],flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for arg in ('parent','adapter','initial','validated','marked','output'):
        parser.add_argument(arg,type=Path)
    parser.add_argument('--threads',type=int,default=2)
    parser.add_argument('--rounds',type=int,default=14)
    args=parser.parse_args()
    if min(args.threads,args.rounds)<1:
        parser.error('Choose positive limits')
    torch.set_num_threads(args.threads)
    run(args)
