import json
import time

import numpy as np
import pytest
import torch

from kuma_native.continuation import CyclePlan, load_parent
from kuma_native.contract_evaluation import evaluate, inspect_answer
from kuma_native.data import read_examples
from kuma_native.long_training import file_hash
from kuma_native.model import ModelConfig, NativeLM
from kuma_native.paired_learning import paired_round, run


@pytest.fixture
def comparison_data(dataset, tmp_path):
    path, root = dataset
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    for row in rows:
        row['contract'] += '-' + row['role']
    reserved = tmp_path / 'reserved.jsonl'
    reserved.write_text('\n'.join(json.dumps(r) for r in rows if r['split'] == 'test'))
    path.write_text('\n'.join(json.dumps(r) for r in rows if r['split'] != 'test'))
    language = tmp_path / 'language'; language.mkdir()
    for name in ('train', 'validation'):
        (np.arange(128, dtype='<u2') % 40 + 3).tofile(language / (name + '.bin'))
    (language / 'sources.jsonl').write_text('synthetic fixture')
    (language / 'manifest.json').write_text(json.dumps({'files': {
        n: file_hash(language / n) for n in ('train.bin', 'validation.bin', 'sources.jsonl')}}))
    torch.manual_seed(91)
    parent = tmp_path / 'parent.pt'
    NativeLM(ModelConfig(width=16, layers=1, heads=2, hidden=32)).save(parent, {})
    plan = CyclePlan(tasks_per_round=2, inner_steps=3, adaptation_steps=1,
                     language_context=8, language_batches=1)
    return parent, path, root, language, plan, reserved


def test_paired_round_equal_updates_and_parent_preserved(comparison_data):
    parent, path, root, language, plan, _ = comparison_data
    base = load_parent(parent)
    original = {k: v.clone() for k, v in base.state_dict().items()}
    ex = read_examples(path, root, True)
    groups = {f: [e for e in ex if e.family == f and e.role == 'support']
              for f in sorted({e.family for e in ex if e.split == 'train'})}
    tokens = np.memmap(language / 'train.bin', dtype='<u2', mode='r')
    a, b, trace = paired_round(base, base, groups, tokens, plan, 'cpu', 8, time.monotonic() + 30)
    assert trace['equal_successful_updates']
    assert trace['updates'] == {arm: dict(task=2, replay=2, language=2) for arm in ('reptile', 'sgd')}
    assert len(trace['schedule']) == 6
    for k, v in base.state_dict().items():
        assert torch.equal(v, original[k])
    assert any(not torch.equal(v, a.state_dict()[k]) for k, v in original.items())
    assert any(not torch.equal(v, b.state_dict()[k]) for k, v in a.state_dict().items())
    a2, b2, trace2 = paired_round(base, base, groups, tokens, plan, 'cpu', 8, time.monotonic() + 30)
    assert trace == trace2
    for k in original:
        assert torch.equal(a.state_dict()[k], a2.state_dict()[k])
        assert torch.equal(b.state_dict()[k], b2.state_dict()[k])


def test_full_comparison_checkpoints_and_deadline(comparison_data, tmp_path):
    parent, path, root, language, plan, _ = comparison_data
    before = file_hash(parent)
    report = run(parent, path, root, language, tmp_path / 'pair', plan=plan, device='cpu', rounds=1)
    assert len(report['rounds']) == 1
    assert set(report['rounds'][0]['scores']) == {'reptile', 'sgd'}
    assert report['rounds'][0]['equal_successful_updates']
    assert not report['automatically_promoted'] and not report['test_used']
    assert file_hash(parent) == before
    assert (tmp_path / 'pair/reptile-round-1.pt').is_file()
    assert (tmp_path / 'pair/sgd-round-1.pt').is_file()
    short = run(parent, path, root, language, tmp_path / 'short', plan=plan, device='cpu', max_seconds=1e-9)
    assert short['stopped'] == 'time_budget' and not short['rounds']


def test_comparison_rejects_reserved_examples(comparison_data, tmp_path):
    parent, path, root, language, plan, reserved = comparison_data
    with pytest.raises(ValueError, match='Teste reservado'):
        run(parent, reserved, root, language, tmp_path / 'bad', plan=plan, device='cpu')


def test_ppu_checks_keep_quantities_detect_changes_and_prices():
    target = 'Item | Serviço | Unidade | Quantidade\n1 | Inspeção | equipamento | 43\n2 | Reparo | equipamento | 12'
    good = inspect_answer(target, target, 'Objeto sem norma fornecida')
    assert good['ppu_rows_preserved_exactly'] and not good['monetary_amount_detected']
    bad = inspect_answer(target, target.replace('43', '40'), '')
    assert not bad['ppu_rows_preserved_exactly']
    assert not inspect_answer(target, target + '\n3 | Relatório | unidade | 1', '')['ppu_rows_preserved_exactly']
    bad = inspect_answer(target, target + '\nR$ 50,00. Aplicar NBR 1234.', '')
    assert bad['monetary_amount_detected'] and bad['unprovided_reference_identifiers'] == ['NBR 1234']
    assert not inspect_answer('', 'Aplicar ISO 9001.', 'Requisito confirmado ISO 9001')['unprovided_reference_identifiers']


def test_reserved_evaluation_does_not_train_or_select(comparison_data, tmp_path):
    parent, path, root, _, _, reserved = comparison_data
    digest = file_hash(parent)
    report = evaluate(parent, reserved, root, path, root, tmp_path / 'answers',
                      device='cpu', limit_cases=2, max_new_bytes=4)
    assert report['completed_planned_cases'] and len(report['cases']) == 2
    assert not report['trained'] and not report['used_for_selection']
    assert all('answer' in c and 'checks' in c for c in report['cases'])
    assert file_hash(parent) == digest
    with pytest.raises(ValueError, match='somente test'):
        evaluate(parent, path, root, path, root, tmp_path / 'bad-eval', device='cpu')


@pytest.mark.parametrize('strategy', ['reptile','sgd'])
def test_staged_growth_matched_updates_preserve_parent(comparison_data, tmp_path, strategy):
    from kuma_native.staged_growth import run as growth_run
    parent, path, root, language, plan, _ = comparison_data
    before = file_hash(parent)
    report = growth_run(parent, path, root, language, tmp_path/'growth', strategy=strategy,
                        extra_hidden=8, max_parameters=100000, plan=plan, rounds=2, device='cpu', max_seconds=60)
    assert len(report['rounds']) == 2
    assert all(r['equal_successful_updates'] for r in report['rounds'])
    assert report['expanded_parameters'] > report['control_parameters']
    assert not report['automatically_promoted'] and not report['test_used']
    assert report['selected'] in ('expanded','control','parent')
    assert all((tmp_path/'growth'/p).is_file() for p in report['last_pair'].values())
    assert file_hash(parent) == before


def test_grounding_training_guard_and_parent_preserved(comparison_data, tmp_path):
    from kuma_native.grounding_training import GroundingPlan, run, retained, selection_key
    parent, path, root, language, _, _ = comparison_data
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    for r in rows:
        r['id']='grounding-'+r['id'];r['contract']='grounding-'+r['contract'];r['prompt']+=' '
    grounding=tmp_path/'grounding.jsonl';grounding.write_text('\n'.join(json.dumps(r) for r in rows))
    digest=file_hash(parent)
    report=run(parent,path,root,grounding,root,language,tmp_path/'fine-tune',device='cpu',max_steps=2,max_seconds=60,retention_reference=parent,
               plan=GroundingPlan(batch_size=1,language_context=8,language_batches=1,validation_per_family=1,generation_per_family=1,eval_every=1,patience=3))
    assert report['steps']==2 and len(report['records'])==2 and report['updates']['grounding']==2
    assert report['retention_reference_sha256']==digest and 'retention_reference' in report
    assert file_hash(parent)==digest and (tmp_path/'fine-tune/best-model.pt').exists()
    assert not report['test_used'] and not report['production_ready']
    a={'retention':{'f':1.},'language_loss':1.,'exact_ppu_count':1,'grounding_loss':.5}
    b={**a,'exact_ppu_count':2,'grounding_loss':.6};assert retained(a,b,.01) and selection_key(b)>selection_key(a)
    assert not retained(a,{**b,'retention':{'f':1.02}},.01)
