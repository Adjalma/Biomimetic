"""Test transfer to a previously unseen item marker with four verified corrections."""
import argparse
from dataclasses import replace
import json
from pathlib import Path

import torch

from kuma_native.grounded_reply import exact_reply_prefix, render_reply
from kuma_native.long_training import file_hash
from kuma_native.procedure_evidence import WORDING
from tools.benchmark_quantity_branching import measure, new_writer
from tools.benchmark_quantity_curriculum import ACTION, load_parent, validation_cases
from tools.benchmark_quantity_distractors import (
    MARKERS, TEST_LAYOUTS, TRAIN_LAYOUTS, RequestedItem, count, evaluate, paired_cases, relabel,
)
from tools.benchmark_quantity_reference_learning import train
from tools.train_conditioned_procedures import cache
from tools.train_procedure_decoder_meta import restore, state
from tools.train_procedure_staircase import write_report


TRIPLE = (*MARKERS, ('K','G','S'))
ORDER = ((2,0,1),(1,2,0),(0,1,2),(2,1,0),(1,0,2),(0,2,1))
ANSWERS = tuple(tuple(relabel(text, group) for text in WORDING[ACTION]) for group in TRIPLE)
ACCEPTED = tuple(set(map(str.casefold, options)) for options in ANSWERS)
TRAIN_FORMS = (
    'Caderno de ajuste sobre {subject}. Observação que preciso resolver agora: [{item}].\n'
    '{records}\nEscreva a orientação da observação indicada.',
    'Lista de quantidades de {subject}.\n{records}\n'
    'A revisão vai registrar apenas o item [{item}]. Qual é o ajuste?',
)
TEST_FORMS = (
    'Solicitação de compatibilização de {subject}.\n{records}\n'
    'A equipe abriu revisão para a referência [{item}]. Informe a correção vinculada a essa referência.',
    'Mapa de alterações para {subject}.\nPrioridade para correção [{item}]\n'
    '{records}\nDiga o que precisa constar na PPU para o identificador solicitado.',
    'Relação conferida de {subject}. Ordem de apresentação independente do pedido.\n{records}\n'
    'A devolutiva de revisão corresponde a [{item}]. Que valor fica na proposta?',
)


def triples(seed, split, count_, forms, *, chosen=None):
    pool = [validation_cases(seed+ordinal*1000,split,count_) for ordinal in range(3)]
    result = []
    for index, entries in enumerate(zip(*pool,strict=True)):
        selected = index % 3 if chosen is None else chosen
        item = entries[selected]
        requested, et, ppu = TRIPLE[selected]
        records = '\n'.join(
            f'Linha [{identifier}]. ET estabelece [{reference}]. PPU apresenta [{proposal}].'
            for identifier,reference,proposal in (TRIPLE[n] for n in ORDER[index % len(ORDER)])
        )
        prompt = forms[index % len(forms)].format(subject=item.family,item=requested,records=records)+'\nResposta:'
        actual = {key:item.values[plain] for key,plain in zip((requested,et,ppu),MARKERS[0],strict=True)}
        source = replace(item,prompt=prompt,target=ANSWERS[selected][index % 2],values=actual)
        single = replace(item,prompt=(f'Revisão de uma PPU de {item.family}.\n'
                                      'A fonte original informa [E] e a planilha registra [P], em desacordo no item [I].\n'
                                      'Oriente a equipe com os dados das fontes.\nResposta:'))
        result.append(RequestedItem(source,single,selected))
    return result


@torch.inference_mode()
def triple_score(model, writer, cases):
    model.norm=writer
    prefix=exact_reply_prefix(tuple(response for group in ANSWERS for response in group))
    rows=[]
    with writer.activate(ACTION):
        for offset in range(0,len(cases),12):
            selected=cases[offset:offset+12]
            drafts=model.generate_many([row.input.prompt for row in selected],150,valid_utf8=True,prefix_ok=prefix)
            for instance,draft in zip(selected,drafts,strict=True):
                raw=draft.strip().casefold()
                allowed=raw in ACCEPTED[instance.selected]
                answer=render_reply(draft,instance.input.values) if allowed else None
                wrong=any(raw in group for index,group in enumerate(ACCEPTED) if index!=instance.selected)
                rows.append({'item':instance.single.values['I'],'marker':TRIPLE[instance.selected][0],
                             'answer':answer,'draft':draft,
                             'outcome':'verified' if answer else 'wrong_item' if wrong else 'review'})
    return rows


def run(args):
    args.output.mkdir(parents=True,exist_ok=True)
    model,reference,hashes=load_parent(args)
    validated=torch.load(args.validated,weights_only=True,map_location='cpu')
    basis=file_hash(args.validated)
    if (validated['base_sha256'],validated['adapter_sha256'],validated['parent_writer_sha256'],
        validated['route'])!=(*hashes,file_hash(args.initial),ACTION):
        raise ValueError('Expected the unchanged foundation and reviewed first-stage quantity writer')
    stable=new_writer(reference,validated['inserted_width'],model)
    stable.load_state_dict(validated['state'],strict=True)
    stable.requires_grad_(False)
    saved=torch.load(args.two_items,weights_only=True,map_location='cpu')
    if saved['parent_sha256']!=basis:
        raise ValueError('The two-item experiment belongs to a different prior writer')
    experimental=new_writer(stable,saved['width'],model)
    known=experimental.state_dict()
    known.update(saved['residual'])
    experimental.load_state_dict(known,strict=True)
    for name,value in saved['residual'].items():
        if name.startswith('parent.') or not torch.equal(value,experimental.state_dict()[name]):
            raise ValueError('Only an intact local residual can be adapted')
    test=triples(8150000,'test',24,TEST_FORMS)
    support=cache(model,[row.input for row in triples(8180000,'train',4,TRAIN_FORMS,chosen=2)],'cpu')
    previously_two=paired_cases(7940000,'test',24,TEST_LAYOUTS,order_offset=1)
    remembered=cache(model,[row.input for row in paired_cases(8190000,'train',4,TRAIN_LAYOUTS)],'cpu')
    single=validation_cases(7630000,'test',12)
    reference={
        'stable':triple_score(model,stable,test),
        'selected_only':measure(model,stable,[row.single for row in test]),
        'learned_two':triple_score(model,experimental,test),
        'old_two':evaluate(model,experimental,previously_two),
        'old_single':measure(model,stable,single),
    }
    report={'base_sha256':hashes[0],'one_item_parent_sha256':basis,'two_item_residual_sha256':file_hash(args.two_items),
            'scope':'Fictional three-record discrimination, unseen symbolic item; paired verification.',
            'new_support_cases':4,'known_replay_cases':4,'reference':reference,'arms':{}}
    target=args.output/'report.json'
    write_report(target,report)
    print('BASE', {name:count(rows) for name,rows in reference.items() if isinstance(rows,list)},flush=True)
    params=[value for value in experimental.parameters() if value.requires_grad]
    origin=state(params)
    for arm,examples in (('four_new',support),('four_new_with_replay',support+remembered)):
        restore(params,origin)
        receipt=train(model,experimental,[examples],None,rounds=4)
        fresh=triple_score(model,experimental,test)
        protected=evaluate(model,experimental,previously_two)
        regular=measure(model,experimental,single)
        report['arms'][arm]={'training':receipt,'three_items':fresh,'protected_two':protected,'protected_single':regular,
                             'third_marker':count([row for row in fresh if row['marker']=='K']),
                             'known_markers':count([row for row in fresh if row['marker']!='K']),
                             'protected_counts':count(protected),'protected_single_correct':sum(
                                bool(row['accepted']) for row in regular.values())}
        write_report(target,report)
        print(arm,report['arms'][arm]['third_marker'],report['arms'][arm]['known_markers'],
              report['arms'][arm]['protected_counts'],report['arms'][arm]['protected_single_correct'],flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for option in ('parent','adapter','initial','validated','two-items','output'):
        parser.add_argument(option.replace('-','_'),type=Path)
    parser.add_argument('--threads',type=int,default=2)
    args=parser.parse_args()
    if args.threads<1:
        parser.error('Choose a positive thread count')
    torch.set_num_threads(args.threads)
    run(args)
