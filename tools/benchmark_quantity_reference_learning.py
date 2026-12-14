"""Test whether marker emphasis and replay preserve verified item selection."""
import argparse
from dataclasses import replace
import json
from pathlib import Path
import random

import torch
from torch.nn import functional as F

from kuma_native.long_training import file_hash
from kuma_native.model import ByteCodec
from tools.benchmark_quantity_branching import measure, new_writer
from tools.benchmark_quantity_curriculum import ACTION, load_parent, validation_cases
from tools.benchmark_quantity_distractors import TRAIN_LAYOUTS, TEST_LAYOUTS, UNFAMILIAR, count, evaluate, paired_cases
from tools.train_conditioned_procedures import cache, pack
from tools.train_procedure_staircase import write_report


BRACKET = ByteCodec.encode('[')[0]
A, Z = ByteCodec.encode('A')[0], ByteCodec.encode('Z')[0]


def weights_for(labels):
    previous = torch.cat((labels.new_full((1,), -1), labels[:-1]))
    letters = (labels >= A) & (labels <= Z)
    return torch.where((previous == BRACKET) & letters, 8.0, 1.0)


def marker_loss(model, writer, batch):
    hidden, labels = pack(batch, 'cpu')
    logits = model.output(writer.features(hidden, ACTION))
    importance = weights_for(labels)
    return (F.cross_entropy(logits, labels, reduction='none') * importance).sum() / importance.sum()


def update(model, writer, batch, replay, optimizer):
    optimizer.zero_grad(set_to_none=True)
    loss = marker_loss(model, writer, batch)
    if replay is not None:
        hidden, target = replay
        predicted = model.output(writer.features(hidden, ACTION))
        loss += F.kl_div(F.log_softmax(predicted, dim=-1), target, reduction='batchmean')
    if not torch.isfinite(loss):
        raise ValueError('Non-finite reference learning loss')
    loss.backward()
    torch.nn.utils.clip_grad_norm_(writer.parameters(), 1., error_if_nonfinite=True)
    optimizer.step()
    return float(loss.detach())


def train(model, writer, batches, replay, *, rounds):
    optimizer = torch.optim.AdamW((p for p in writer.parameters() if p.requires_grad), lr=.0025)
    rng = random.Random(9229)
    losses = [update(model, writer, batch, replay, optimizer)
              for _ in range(rounds) for batch in rng.sample(batches, len(batches)) for _ in range(2)]
    return {'updates': len(losses), 'mean_loss': sum(losses)/len(losses)}


def scores(records, protected, original):
    return {'two_items': count(records),
            'protected_correct': sum(bool(value['accepted']) for value in protected.values()),
            'protected_identical': sum(value['accepted'] is not None and value['accepted'] == protected[key]['accepted']
                                       for key,value in original.items())}


def run(args):
    args.output.mkdir(parents=True, exist_ok=True)
    model, stable, checksums = load_parent(args)
    first = torch.load(args.validated, weights_only=True, map_location='cpu')
    if (first['base_sha256'], first['adapter_sha256'], first['parent_writer_sha256'], first['route']) != (
        *checksums, file_hash(args.initial), ACTION
    ):
        raise ValueError('The verified writer has a different basis')
    parent = new_writer(stable, first['inserted_width'], model)
    parent.load_state_dict(first['state'], strict=True)
    parent.requires_grad_(False)
    train_pairs = [paired_cases(7900000+index*10000, 'train', 24, (layout,), order_offset=index)
                   for index,layout in enumerate(TRAIN_LAYOUTS)]
    batches = [cache(model,[row.input for row in group],'cpu') for group in train_pairs]
    test = paired_cases(7940000,'test',24,TEST_LAYOUTS,order_offset=1)
    new_test = paired_cases(7960000,'test',12,UNFAMILIAR,order_offset=1)
    old = validation_cases(7630000,'test',12)
    replay_examples = validation_cases(7980000,'train',16)
    lookup = measure(model,parent,replay_examples)
    accepted = [replace(row, target=lookup[row.values['I']]['draft'].strip()) for row in replay_examples
                if lookup[row.values['I']]['accepted'] is not None]
    old_hidden, _ = pack(cache(model,accepted,'cpu'),'cpu')
    with torch.no_grad():
        teacher = F.softmax(model.output(parent.features(old_hidden,ACTION)),dim=-1)
    reference = evaluate(model,parent,test)
    old_reference = measure(model,parent,old)
    report = {'scope': 'Fictional item selection. Same frozen writer, matched updates and distinct replay/holdout examples.',
              'base_sha256': checksums[0],'validated_parent_sha256':file_hash(args.validated),
              'replay_teacher_cases':len(accepted),'protected_cases':len(old),'two_items_cases':len(test),
              'reference':{'two_items':reference, 'new_family':evaluate(model,parent,new_test),
                           'protected':old_reference},'arms':{}}
    filepath = args.output/'report.json'
    write_report(filepath,report)
    for name,replay in (('marked',None),('marked_with_distillation',(old_hidden,teacher))):
        writer = new_writer(parent,32,model)
        cost = train(model,writer,batches,replay,rounds=args.rounds)
        observed = evaluate(model,writer,test)
        old_items = measure(model,writer,old)
        unfamiliar = evaluate(model,writer,new_test)
        path = args.output/f'{name}.pt'
        torch.save({'width':32,'parent_sha256':report['validated_parent_sha256'],
                    'residual':{key:value for key,value in writer.state_dict().items()
                                if not key.startswith('parent.')}},path)
        summary = scores(observed,old_items,old_reference)
        report['arms'][name] = {'summary':summary,'two_items':observed,'new_family':unfamiliar,
                                'protected':old_items,'training':cost,'checkpoint_sha256':file_hash(path)}
        write_report(filepath,report)
        print(name,summary,count(unfamiliar),flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ('parent','adapter','initial','validated','output'):
        parser.add_argument(option,type=Path)
    parser.add_argument('--rounds',type=int,default=15)
    parser.add_argument('--threads',type=int,default=2)
    args = parser.parse_args()
    if min(args.rounds,args.threads) < 1:
        parser.error('Choose positive rounds and threads')
    torch.set_num_threads(args.threads)
    run(args)
