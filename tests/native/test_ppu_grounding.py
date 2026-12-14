from tools.make_ppu_grounding import make_dataset
from tools.make_et_ppu_curriculum import CASES
from kuma_native.data import read_examples
from kuma_native.contract_evaluation import table_rows


def test_grounding_synthetic_partition_and_values(tmp_path):
    root=tmp_path/'grounding'; manifest=make_dataset(root,3,2)
    rows=read_examples(root/'examples.jsonl',root,True)
    assert manifest['counts']=={'train':48,'validation':8}
    assert not manifest['reserved_used']
    assert not ({e.family for e in rows}&{f for s,f,_,_ in CASES if s=='test'})
    for e in rows:
        items=table_rows(e.target)
        assert items and all(len(item)==4 for item in items)
        assert [int(item[0]) for item in items]==sorted(int(item[0]) for item in items)
        assert all(all(field in e.prompt for field in item[1:]) for item in items)
    other=tmp_path/'other'; assert make_dataset(other,3,2)==manifest
