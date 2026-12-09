from dataclasses import replace
import json
from pathlib import Path
import time

import numpy as np
import pytest
import torch

from kuma_native.continuation import CyclePlan, decision, load_parent, meta_candidate, run, validation_tasks
from kuma_native.data import read_examples
from kuma_native.growth import GrowthPolicy
from kuma_native.long_training import file_hash
from kuma_native.model import ModelConfig, NativeLM


@pytest.fixture
def setup(dataset,tmp_path):
    path,source=dataset
    rows=[json.loads(s) for s in path.read_text().splitlines()]
    for e in rows: e['contract']+='-'+e['role']
    path.write_text('\n'.join(json.dumps(e) for e in rows if e['split']!='test'))
    language=tmp_path/'language';language.mkdir()
    for name in ('train','validation'): (np.arange(128,dtype='<u2')%40+3).tofile(language/(name+'.bin'))
    (language/'sources.jsonl').write_text('synthetic engineering fixture')
    (language/'manifest.json').write_text(json.dumps({'files':{n:file_hash(language/n) for n in ('train.bin','validation.bin','sources.jsonl')}}))
    torch.manual_seed(91)
    model=NativeLM(ModelConfig(width=16,layers=1,heads=2,hidden=32))
    parent=tmp_path/'parent.pt'; model.save(parent,{})
    plan=CyclePlan(tasks_per_round=2,inner_steps=3,adaptation_steps=1,language_context=8,language_batches=1)
    return parent,path,source,language,plan


def test_reptile_replay_language_all_update_without_changing_parent(setup):
    parent,path,source,language,plan=setup
    model=load_parent(parent); original={k:v.clone() for k,v in model.state_dict().items()}
    ex=read_examples(path,source,True)
    groups={f:[e for e in ex if e.family==f and e.role=='support'] for f in {e.family for e in ex if e.split=='train'}}
    tokens=np.memmap(language/'train.bin',dtype='<u2',mode='r')
    candidate,counts=meta_candidate(model,groups,tokens,plan,'cpu',torch.Generator().manual_seed(3),time.monotonic()+20)
    assert counts['task_updates']==counts['replay_updates']==counts['language_updates']==2
    assert counts['delta_l2']>0
    assert any(not torch.equal(v,original[k]) for k,v in candidate.state_dict().items())
    assert all(torch.equal(v,original[k]) for k,v in model.state_dict().items())


def test_cycle_resume_exact_and_rejected_growth_keeps_parent(setup,tmp_path):
    parent,path,source,language,plan=setup
    plan=replace(plan,inner_lr=1e-10)
    policy=GrowthPolicy(window=2,extra_hidden=8,max_parameters=100000,max_attempts=1)
    initial_hash=file_hash(parent)
    full=run(parent,path,source,language,tmp_path/'full',plan,policy,device='cpu',rounds=2)
    run(parent,path,source,language,tmp_path/'part',plan,policy,device='cpu',rounds=1)
    resumed=run(parent,path,source,language,tmp_path/'resumed',plan,policy,device='cpu',rounds=2,resume=tmp_path/'part/latest-cycle.pt')
    a=load_parent(tmp_path/'full/selected.pt'); b=load_parent(tmp_path/'resumed/selected.pt')
    for k,v in a.state_dict().items(): torch.testing.assert_close(v,b.state_dict()[k],rtol=0,atol=0)
    assert full['rounds']==resumed['rounds']
    attempts=[r for r in full['rounds'] if r['growth_attempted']]
    assert len(attempts)==1 and not attempts[0]['growth_accepted']
    assert attempts[0]['control_meta']['task_updates']==attempts[0]['growth_meta']['task_updates']
    assert not full['gps_modified'] and not full['production_ready']
    assert file_hash(parent)==initial_hash
    for k,v in load_parent(parent).state_dict().items(): assert torch.equal(v,a.state_dict()[k])
    with pytest.raises(ValueError,match='incompatível'):
        run(parent,path,source,language,tmp_path/'bad-resume',replace(plan,meta_lr=.2),policy,device='cpu',resume=tmp_path/'part/latest-cycle.pt')


def test_deadline_writes_recoverable_checkpoint(setup,tmp_path):
    parent,path,source,language,plan=setup
    report=run(parent,path,source,language,tmp_path/'cap',plan,device='cpu',max_seconds=1e-9)
    assert report['stopped']=='time_budget' and not report['rounds']
    assert (tmp_path/'cap/latest-cycle.pt').exists()
    resumed=run(parent,path,source,language,tmp_path/'continue',plan,device='cpu',rounds=1,resume=tmp_path/'cap/latest-cycle.pt')
    assert len(resumed['rounds'])==1


def test_rejects_test_data_corruption_and_contract_leak(setup,tmp_path):
    parent,path,source,language,plan=setup
    ex=read_examples(path,source,True)
    val=[e for e in ex if e.split=='validation']
    with pytest.raises(ValueError,match='contratos diferentes'):
        validation_tasks([replace(e,contract='same') for e in val])
    rows=[json.loads(s) for s in path.read_text().splitlines()]
    test=dict(rows[0],id='reserved',family='reserved',contract='reserved',split='test',source_sha256='fake')
    # Test refusal after valid source verification, using a distinct actual source.
    file=source/'reserved.txt';file.write_text('reserved')
    test.update(source=file.name,source_sha256=file_hash(file),prompt='reserved prompt')
    path.write_text('\n'.join(json.dumps(e) for e in rows+[test]))
    with pytest.raises(ValueError,match='Teste reservado'):
        run(parent,path,source,language,tmp_path/'no-test',plan,device='cpu')
    path.write_text('\n'.join(json.dumps(e) for e in rows))
    (language/'train.bin').write_bytes(b'broken')
    with pytest.raises(ValueError,match='Corpus alterado'):
        run(parent,path,source,language,tmp_path/'no-corrupt',plan,device='cpu')


def test_validation_mean_cannot_hide_family_or_language_regression():
    ref={'families':{'a':{'before':2.,'after':2.},'b':{'before':2.,'after':2.}},'after_mean':2.,'language_loss':2.}
    good={'families':{'a':{'before':1.,'after':1.},'b':{'before':1.,'after':1.}},'after_mean':1.,'language_loss':1.9}
    assert decision(ref,good,.01)['accepted']
    bad=json.loads(json.dumps(good));bad['families']['b']['before']=2.1
    assert not decision(ref,bad,.01)['accepted']
    bad=json.loads(json.dumps(good));bad['language_loss']=2.01
    assert decision(ref,bad,.01)['regressions']==['language']


def test_real_curriculum_has_disjoint_adaptation_contracts(tmp_path):
    from tools.make_et_ppu_curriculum import make_dataset
    root=tmp_path/'curriculum';make_dataset(root)
    ex=read_examples(root/'training/examples.jsonl',root/'training',True)
    tasks=validation_tasks(ex)
    assert len(tasks)==4
    for support,query in tasks.values():
        assert len(support)==len(query)==32
        assert not {e.contract for e in support}&{e.contract for e in query}


def test_long_checkpoint_can_initialize_continuation(setup,tmp_path):
    parent,*_=setup
    model=load_parent(parent)
    from dataclasses import asdict
    p=tmp_path/'long.pt'
    torch.save({'long_format':1,'identity':{'model':asdict(model.cfg)},'weights':model.state_dict()},p)
    for k,v in load_parent(p).state_dict().items(): assert torch.equal(v,model.state_dict()[k])


def test_improving_cycle_can_select_new_weights(setup,tmp_path):
    parent,path,source,language,plan=setup
    rows=[json.loads(s) for s in path.read_text().splitlines()]
    for row in rows: row['target']='ok'
    path.write_text('\n'.join(json.dumps(r) for r in rows))
    for name in ('train','validation'):
        np.array([ord(c)+3 for c in 'ok'*128],dtype='<u2').tofile(language/(name+'.bin'))
    (language/'manifest.json').write_text(json.dumps({'files':{n:file_hash(language/n) for n in ('train.bin','validation.bin','sources.jsonl')}}))
    plan=replace(plan,min_gain=1e-7,inner_lr=.01)
    report=run(parent,path,source,language,tmp_path/'improved',plan,device='cpu',rounds=1)
    assert report['rounds'][0]['decision']['accepted']
    selected=load_parent(tmp_path/'improved/selected.pt');original=load_parent(parent)
    assert any(not torch.equal(v,original.state_dict()[k]) for k,v in selected.state_dict().items())
    assert report['selected']['after_mean'] < report['initial']['after_mean']
