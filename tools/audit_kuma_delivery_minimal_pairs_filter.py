"""Replay existing delivery filters on archived minimal pairs without new inference."""

from argparse import ArgumentParser
from pathlib import Path
import re

from kuma_native.contract_conversation import review_response
from kuma_native.long_training import file_hash
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_public_delivery_order import apply_elapsed_filter


COMPLETED_INTERVAL = re.compile(
    r'\b(?:quantos dias (?:de fato |efetivamente )?(?:decorreram|transcorreram)|'
    r'quanto tempo (?:passou|durou|transcorreu)|qual prazo (?:foi|acabou sendo) observado)\b', re.I,
)
COMPLETED_EVENT = re.compile(
    r'\b(?:foi a entrega|ocorreu o recebimento|(?:chegaram|descarregaram|devolveram)|'
    r'(?:ela |a entrega )?(?:ocorreu|aconteceu))\b', re.I,
)
EXPECTED_INTERVAL = re.compile(
    r'\b(?:estava previsto|constava (?:do|no) contrato|deveria|previa|previu|'
    r'(?:prazo|duração) (?:previst[oa]|contratual))\b', re.I,
)
CONTEXT_CHECKS = (
    ('A entrega aconteceu ontem. Qual prazo estava previsto no contrato?', False),
    ('As peças chegaram segunda. Quanto tempo o contrato previa para a viagem?', False),
    ('Quando a nota saiu, quanto tempo de entrega constava no contrato?', False),
    ('Quanto tempo deveria durar a manutenção que aconteceu na oficina?', False),
    ('A entrega aconteceu na terça, dentro do prazo previsto. Onde ocorreu o recebimento e quantos dias decorreram desde a ordem?', True),
    ('Quanto tempo transcorreu na entrega e onde foi a entrega?', True),
    ('Qual prazo foi observado e onde deixaram as caixas?', True),
    ('O prazo contratual era de quinze dias. Quanto tempo durou a viagem e em que posto descarregaram?', True),
    ('Em quantos dias efetivos concluíram a entrega e onde baixaram os volumes?', True),
    ('Quantos dias o transporte consumiu até que os itens fossem recebidos no local?', True),
)


def contextual_actual(question):
    focus = ' '.join(part for part in re.split(r'(?<=[.!?])\s+', question) if part.endswith('?')) or question
    return bool(COMPLETED_INTERVAL.search(focus) and COMPLETED_EVENT.search(focus) and not EXPECTED_INTERVAL.search(focus))


def run(source, reference, output, *, contextual_report=None):
    pairs, control = map(read, (source, reference))
    if (any(not row['complete'] or row['promoted'] or not row['public_sources'] for row in (pairs, control))
            or pairs['checkpoint_sha256'] != control['checkpoint_sha256'] or pairs['previous_sha256'] != file_hash(reference)):
        raise ValueError('Expected compatible archived delivery evaluations')
    if any(apply_elapsed_filter(row['question'], row['baseline']['result'], refine=True) != row['candidate']['result']
           for row in control['cases']):
        raise ValueError('The frozen filter differs from the archived control')
    rows = []
    for case in pairs['cases']:
        baseline = case['result']
        filtered = apply_elapsed_filter(case['question'], baseline, refine=True)
        if case['category'] == 'actual':
            correct = (filtered['status'] == 'review' and filtered.get('reason') == case['expected']
                       and not filtered.get('evidence'))
        else:
            correct = case['pass'] and filtered == baseline
        rows.append({'question': case['question'], 'category': case['category'], 'expected': case['expected'],
                     'baseline': baseline, 'filtered': filtered, 'pass': correct, 'same': filtered == baseline})
    counts = {category: {'passed': sum(row['pass'] for row in rows if row['category'] == category),
                         'total': sum(row['category'] == category for row in rows)} for category in ('planned', 'actual')}
    wrong_actual = sum(row['category'] == 'actual' and row['filtered']['status'] == 'answered' for row in rows)
    write_report(output, {'complete': True, 'public_sources': True, 'promoted': False,
                          'checkpoint_sha256': pairs['checkpoint_sha256'], 'source_sha256': file_hash(source),
                          'reference_sha256': file_hash(reference), 'control_cases': len(control['cases']),
                          'counts': counts, 'wrong_actual': wrong_actual, 'cases': rows})
    print(counts, 'unsupported actual answers:', wrong_actual)
    for row in rows:
        if not row['same']:
            print('Changed:', row['question'])
    if contextual_report is not None:
        contextual = []
        for row in rows:
            candidate = review_response('execution_evidence_required') if contextual_actual(row['question']) else row['filtered']
            correct = (candidate.get('reason') == 'execution_evidence_required' and not candidate.get('evidence')
                       if row['category'] == 'actual' else row['pass'] and candidate == row['filtered'])
            contextual.append({**row, 'candidate': candidate, 'candidate_pass': correct})
        controls = [{'question': text, 'expected_actual': label, 'actual': contextual_actual(text)}
                    for text, label in CONTEXT_CHECKS]
        counts = {category: {'passed': sum(row['candidate_pass'] for row in contextual if row['category'] == category),
                             'total': sum(row['category'] == category for row in contextual)}
                  for category in ('planned', 'actual')}
        write_report(contextual_report, {'complete': True, 'public_sources': True, 'promoted': False,
                                         'checkpoint_sha256': pairs['checkpoint_sha256'],
                                         'source_sha256': file_hash(output), 'counts': counts, 'cases': contextual,
                                         'fictional_controls': controls})
        print('Contextual replay:', counts, 'controls:', sum(row['expected_actual'] == row['actual'] for row in controls),
              '/', len(controls), flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('source', 'reference', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--contextual-report', type=Path)
    run(**vars(parser.parse_args()))
