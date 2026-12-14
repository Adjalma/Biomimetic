import torch

from kuma_native.utf8_decoding import Utf8Continuation


def choose(machine, preferred, backup, budget):
    actual = torch.full((259,), -100.)
    actual[preferred+3] = 9
    actual[backup+3] = 8
    return machine.choose(actual,budget)-3


def test_guard_rejects_lonely_continuations_and_incomplete_final_characters():
    state = Utf8Continuation()
    assert choose(state,0xA7,0x43,3)==0x43
    assert choose(state,0xC3,0x45,1)==0x45
    assert choose(state,0xC3,0x45,2)==0xC3
    assert choose(state,0x41,0xA7,1)==0xA7
    assert state.pending==0
    assert bytes((0xC3,0xA7)).decode()=='ç'


def test_guard_excludes_overlong_surrogates_and_out_of_range_characters():
    for header, invalid, valid in ((0xE0,0x81,0xA0),(0xED,0xA1,0x9F),
                                  (0xF0,0x89,0x90),(0xF4,0x90,0x8F)):
        state=Utf8Continuation()
        assert choose(state,header,0x41,4)==header
        assert choose(state,invalid,valid,3)==valid
