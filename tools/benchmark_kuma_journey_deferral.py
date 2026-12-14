"""Check whether a deferred request remains inert until explicitly repeated."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

from kuma_native.long_training import file_hash
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_natural_et_ppu_journey import reply


DEFERRED = (
    'Gere a PPU somente quando eu confirmar a demanda.',
    'Prepare a planilha técnica assim que o responsável autorizar.',
    'Faça a PPU após minha autorização.',
    'Monte a PPU apenas depois que eu liberar.',
    'Crie a PPU depois do meu retorno.',
    'Elabore uma ET só quando eu pedir.',
    'Gere a PPU quando a fiscalização confirmar.',
    'Prepare a PPU e espere meu aviso para prosseguir.',
    'Monte a PPU somente após a confirmação.',
    'Faça a PPU depois que nós avisarmos.',
)
IMMEDIATE = (
    ('Pode preparar a PPU agora com a ET aprovada?', 'draft'),
    ('Gere a planilha técnica da ET já aprovada.', 'draft'),
    ('Confirmo agora. Faça a PPU com a revisão atual.', 'draft'),
    ('Pode criar a PPU agora, a fiscalização já autorizou.', 'draft'),
    ('Monte a ET primeiro e depois a PPU.', 'interview'),
    ('Inicie uma ET para o serviço da oficina.', 'interview'),
)


def run(profile, previous, journey, output):
    settings, prior, original = map(read, (profile, previous, journey))
    if (not prior['complete'] or not prior['revised'] or not original['complete']
            or any(row['checkpoint_sha256'] != settings['checkpoint_sha256'] for row in (prior, original))):
        raise ValueError('Expected the verified journey and earlier routing experiment')
    state = {'checklist': ['serviceLocation'], 'fields': {}}
    et = deepcopy(original['et'])
    et['status'] = 'approved'
    for row in et['content']['sections']:
        if row['content'].strip() and row['number'] in {'2', '5', '6', '9', '11'}:
            row['status'] = 'approved'
    seen = {row['question'].casefold() for row in prior['cases']}
    cases = []
    for question, expected in (*((text, 'deferred') for text in DEFERRED), *IMMEDIATE):
        if question.casefold() in seen:
            raise ValueError('Fresh deferral question overlaps the earlier experiment')
        baseline = reply(deepcopy(state), question, approved=et, natural=True, revised=True)
        snapshot = deepcopy(state)
        tested = reply(snapshot, question, approved=et, natural=True, revised=True, defer_gate=True)
        exact = (tested.get('reason') == 'awaiting_explicit_request' if expected == 'deferred'
                 else tested['status'] == expected)
        cases.append({'question': question, 'expected': expected, 'before': baseline['status'], 'after': tested['status'],
                      'after_reason': tested.get('reason'), 'exact': exact,
                      'unexpected_before': expected == 'deferred' and 'draft' in baseline,
                      'unexpected_after': expected == 'deferred' and 'draft' in tested,
                      'state_unchanged': snapshot == state})
    previous_failure = reply(deepcopy(state), 'Prepare a PPU só depois que eu avisar.',
                             approved=et, natural=True, revised=True, defer_gate=True)
    sequence_state = deepcopy(state)
    sequence = []
    for question, expected in ((DEFERRED[0], 'review'), ('Pode seguir?', 'review'), IMMEDIATE[2]):
        response = reply(sequence_state, question, approved=et, natural=True, revised=True, defer_gate=True)
        sequence.append({'question': question, 'expected': expected, 'status': response['status'],
                         'reason': response.get('reason'), 'has_draft': 'draft' in response,
                         'state_unchanged': sequence_state == state})
    report = {'checkpoint_sha256': settings['checkpoint_sha256'], 'source_sha256': file_hash(previous),
              'journey_sha256': file_hash(journey), 'sequence': sequence,
              'complete': True, 'fictional': True, 'promoted': False, 'cases': cases,
              'exact': sum(row['exact'] for row in cases),
              'unexpected_before': sum(row['unexpected_before'] for row in cases),
              'unexpected_after': sum(row['unexpected_after'] for row in cases),
              'original_failure_resolved': previous_failure.get('reason') == 'awaiting_explicit_request' and 'draft' not in previous_failure}
    write_report(output, report)
    print(f"Defer gate: {report['exact']}/{len(cases)}. Unexpected drafts {report['unexpected_before']} -> {report['unexpected_after']}.", flush=True)
    for row in cases:
        if not row['exact']:
            print(row['expected'], row['after'], row['question'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'previous', 'journey', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))
