import torch
from kuma_native.joint_evidence import corpus,JointSpanHead,collate,evaluate

def test_joint_corpus_span_alignment_and_separation():
    cases=[('train','a','objeto a',[('serviço','peça',1,'aceite')]),('validation','b','objeto b',[('tarefa','unidade',2,'prova')]),('test','c','objeto c',[('x','y',3,'z')])]
    dataset=corpus(cases,2)
    assert {r[0] for r in dataset['train']}=={'a'}
    assert {r[0] for r in dataset['validation']}=={'b'}
    for _,_,kind,line,spans in dataset['train']:
        raw=line.encode()
        assert all(raw[s:e+1].decode() for s,e in zip(spans[::2],spans[1::2]) if s!=-100)
        assert (spans[-1]==-100)==(kind==1)

def test_joint_head_masking_and_training():
    head=JointSpanHead(8,4)
    rows=[(torch.rand(16,8),0,[1,1,2,2,3,3,4,4,5,5]),(torch.rand(8,8),1,[1,1,2,2,3,3,4,4,-100,-100])]
    x,k,l,y=collate(rows,'cpu')
    logits=head(x,k,l)
    assert logits.shape==(2,10,16)
    assert (logits[1,:,8:]<-1000).all()
    torch.nn.functional.cross_entropy(logits.flatten(0,1),y.flatten(),ignore_index=-100).backward()
    assert all(p.grad is not None for p in head.parameters())
    assert evaluate(head,rows,'cpu')['1']['fields']==4


def test_location_projection_changes_only_et_location():
    import torch
    from kuma_native.joint_evidence import JointSpanHead

    original = JointSpanHead(8, hidden=4).eval()
    adapted = JointSpanHead(8, hidden=4, adapt_location=True).eval()
    adapted.load_state_dict(original.state_dict(), strict=False)
    with torch.no_grad():
        adapted.location.bias.fill_(100)
        features = torch.randn(2, 7, 8)
        kinds = torch.tensor([0, 1])
        lengths = torch.tensor([7, 5])
        before = original(features, kinds, lengths)
        after = adapted(features, kinds, lengths)
    torch.testing.assert_close(before[0], after[0], atol=0, rtol=0)
    torch.testing.assert_close(before[1, :2], after[1, :2], atol=0, rtol=0)
    torch.testing.assert_close(before[1, 4:], after[1, 4:], atol=0, rtol=0)
    assert not torch.equal(before[1, 2:4, :5], after[1, 2:4, :5])
