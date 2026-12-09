from dataclasses import replace
import json

import numpy as np
import pytest
import torch

from kuma_native.long_training import MODEL_100M, LongPlan, file_hash, train
from kuma_native.model import ModelConfig, NativeLM


def language(tmp_path):
    root=tmp_path/'public'; root.mkdir()
    for split, offset in [('train',3),('validation',7)]:
        (np.arange(256,dtype='<u2')%50+offset).tofile(root/(split+'.bin'))
    (root/'sources.jsonl').write_text('{"synthetic_test":true}\n')
    (root/'manifest.json').write_text(json.dumps({'files':{n:file_hash(root/n) for n in ('train.bin','validation.bin','sources.jsonl')}}))
    return root


def test_long_resume_preserves_weights_and_optimizer(dataset,tmp_path):
    path,source=dataset
    rows=[json.loads(x) for x in path.read_text().splitlines()]
    path.write_text('\n'.join(json.dumps(x) for x in rows if x['split']!='test'))
    root=language(tmp_path)
    cfg=ModelConfig(width=16,layers=1,heads=2,hidden=32)
    plan=LongPlan(batch_size=2,accumulation=1,language_context=8,domain_every=2,checkpoint_every=1,evaluation_batches=1)
    full=train(root,path,source,tmp_path/'full',cfg,plan,device='cpu',data_parallel=False,total_steps=4)
    train(root,path,source,tmp_path/'part',cfg,plan,device='cpu',data_parallel=False,total_steps=2)
    resumed=train(root,path,source,tmp_path/'resumed',cfg,plan,device='cpu',data_parallel=False,total_steps=4,resume=tmp_path/'part/latest.pt')
    a=torch.load(tmp_path/'full/latest.pt',weights_only=True)
    b=torch.load(tmp_path/'resumed/latest.pt',weights_only=True)
    for key in a['weights']: torch.testing.assert_close(a['weights'][key],b['weights'][key],rtol=0,atol=0)
    assert a['step']==b['step']==a['updates']==b['updates']==4
    assert a['tokens_seen']==b['tokens_seen']
    assert resumed['start_step']==2 and not resumed['production_ready']
    assert (tmp_path/'resumed/previous.pt').exists()
    with pytest.raises(ValueError,match='incompatível'):
        train(root,path,source,tmp_path/'bad',cfg,replace(plan,domain_every=3),device='cpu',data_parallel=False,total_steps=4,resume=tmp_path/'part/latest.pt')


def test_time_cap_checkpoints_and_rejects_reserved_test(dataset,tmp_path):
    path,source=dataset
    root=language(tmp_path)
    cfg=ModelConfig(width=16,layers=1,heads=2,hidden=32)
    plan=LongPlan(language_context=8,accumulation=1,evaluation_batches=1)
    with pytest.raises(ValueError,match='Teste reservado'):
        train(root,path,source,tmp_path/'no',cfg,plan,device='cpu',data_parallel=False)
    rows=[json.loads(x) for x in path.read_text().splitlines()]
    path.write_text('\n'.join(json.dumps(x) for x in rows if x['split']!='test'))
    result=train(root,path,source,tmp_path/'cap',cfg,plan,device='cpu',data_parallel=False,max_seconds=1e-9)
    assert result['step']==1 and (tmp_path/'cap/latest.pt').exists()
    (root/'train.bin').write_bytes(b'bad')
    with pytest.raises(ValueError,match='Hash'):
        train(root,path,source,tmp_path/'corrupt',cfg,plan,device='cpu',data_parallel=False)


def test_checkpointed_gradients_and_100m_count():
    cfg=ModelConfig(width=16,layers=2,heads=2,hidden=32)
    a=NativeLM(cfg); b=NativeLM(cfg); b.load_state_dict(a.state_dict()); b.gradient_checkpointing=True
    ids=torch.tensor([[1,5,7,9]])
    a(ids).square().mean().backward(); b(ids).square().mean().backward()
    for x,y in zip(a.parameters(),b.parameters()): torch.testing.assert_close(x.grad,y.grad,rtol=0,atol=0)
    with torch.device('meta'):
        big=NativeLM(MODEL_100M)
    assert sum(p.numel() for p in big.parameters())==99_507_456
