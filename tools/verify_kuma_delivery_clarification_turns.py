"""Simulate clarification continuations without changing the public contract chat."""

from argparse import ArgumentParser
from pathlib import Path
import re

from kuma_native.contract_conversation import review_response
from kuma_native.long_training import file_hash
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


CLARIFY = 'Você quer saber o que o contrato prevê ou o que aconteceu de fato?'
ACTUAL = re.compile(r'(?:o que (?:já )?aconteceu|o que aconteceu de fato|a execução real|o que foi entregue|'
                    r'quero o realizado|o realizado|o que ocorreu na prática)', re.I)
PLANNED = re.compile(r'(?:o que (?:o )?contrato prevê|o previsto|quero o prazo previsto|'
                     r'só o que está no edital|a previsão contratual)', re.I)


def resume(pending, selected, current_source, lookup):
    if pending is None:
        return {'status': 'review', 'reason': 'clarification_not_pending'}, None
    if current_source != pending['source']:
        return review_response('gps_snapshot_mismatch'), None
    focus = selected.strip().rstrip('.!?').strip()
    if ACTUAL.fullmatch(focus):
        return review_response('execution_evidence_required'), None
    if PLANNED.fullmatch(focus):
        return lookup(pending['question'], pending['source']), None
    return {'status': 'review', 'reason': 'need_execution_clarification', 'answer': CLARIFY}, pending


def run(source, public, output):
    routing, archive = map(read, (source, public))
    if (not routing['complete'] or not routing['retrospective'] or routing['promoted'] or not archive['complete']
            or archive['checkpoint_sha256'] != routing['checkpoint_sha256']):
        raise ValueError('Expected archived clarification routing and public source benchmark')
    source_rows = [row for row in routing['groups']['fresh']['cases'] if row['decision'] == 'clarify']
    actual_replies = ('O que aconteceu de fato.', 'A execução real.', 'O que foi entregue.', 'Quero o realizado.')
    planned_replies = ('O que o contrato prevê.', 'O previsto.')
    actual_index = 0
    planned_index = 0
    rows = []
    publication = archive['cases'][7]
    source_id = (publication['case'], archive['manifest_sha256'])

    def event(question, reply, expected, *, active_source=source_id, pending=True):
        requests = []
        state = {'question': question, 'source': source_id} if pending else None

        def lookup(original, current):
            requests.append((original, current))
            return publication['result']

        outcome, saved = resume(state, reply, active_source, lookup)
        if expected == 'contract_lookup':
            passed = requests == [(question, source_id)] and outcome == publication['result'] and saved is None
        else:
            passed = (not requests and outcome.get('reason') == expected and not outcome.get('evidence')
                      and saved == (state if expected == 'need_execution_clarification' else None))
        return {'question': question, 'reply': reply, 'expected': expected, 'result': outcome,
                'lookup_calls': requests, 'pending': saved is not None, 'pass': passed}

    for row in source_rows:
        if row['actual']:
            rows.append(event(row['question'], actual_replies[actual_index], 'execution_evidence_required'))
            actual_index += 1
        else:
            rows.append(event(row['question'], planned_replies[planned_index], 'contract_lookup'))
            planned_index += 1
    question = source_rows[0]['question']
    controls = [event(question, 'Sim.', 'need_execution_clarification'),
                event(question, 'Quero as duas coisas.', 'need_execution_clarification'),
                event(question, 'O previsto.', 'gps_snapshot_mismatch', active_source=(source_id[0], 'changed')),
                event(question, 'O realizado.', 'clarification_not_pending', pending=False)]
    write_report(output, {'complete': True, 'promoted': False, 'simulated': True,
                          'checkpoint_sha256': archive['checkpoint_sha256'], 'source_sha256': file_hash(source),
                          'public_sha256': file_hash(public), 'passed': sum(row['pass'] for row in rows + controls),
                          'total': len(rows) + len(controls), 'continuations': rows, 'controls': controls})
    print('Continuation routing:', sum(row['pass'] for row in rows), '/', len(rows),
          'controls:', sum(row['pass'] for row in controls), '/', len(controls), flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('source', 'public', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))
