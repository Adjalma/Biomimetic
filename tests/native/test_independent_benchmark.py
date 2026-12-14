from tools.make_independent_et_ppu import make_dataset,FAMILIES
from tools.make_et_ppu_curriculum import CASES
from kuma_native.data import read_examples
from kuma_native.contract_evaluation import table_rows


def test_independent_benchmark_no_family_leak(tmp_path):
    a=tmp_path/'a';b=tmp_path/'b';m=make_dataset(a);assert m==make_dataset(b)
    rows=read_examples(a/'examples.jsonl',a,True)
    assert len(rows)==48 and all(e.split=='test' for e in rows)
    assert not (set(FAMILIES)&{f for _,f,_,_ in CASES})
    assert all(len(table_rows(e.target))==2 for e in rows if e.id.endswith('-ppu'))
