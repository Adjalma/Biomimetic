from tools.make_joint_contract_curriculum import make_dataset
from kuma_native.data import read_examples
from kuma_native.full_198_training import FullTrainingPlan, selection_key

def test_joint_contract_curriculum_has_paired_tasks_and_no_tests(tmp_path):
    root=tmp_path/'joint'
    result=make_dataset(root,2,1)
    rows=read_examples(root/'examples.jsonl',root,True)
    assert result['counts']=={'train':64,'validation':8}
    assert {r.split for r in rows}=={'train','validation'}
    assert not ({r.family for r in rows if r.split=='train'}&{r.family for r in rows if r.split=='validation'})
    assert {r.id.rsplit('-',1)[-1] for r in rows}=={'et','ppu'}

def test_selection_requires_both_tasks_and_full_plan():
    plan=FullTrainingPlan()
    assert plan.learning_rate==1e-5 and plan.eval_every==1000
    assert selection_key({'exact_ppu_count':1,'exact_et_count':1,'grounding_loss':2}) > selection_key({'exact_ppu_count':1,'exact_et_count':0,'grounding_loss':1})
