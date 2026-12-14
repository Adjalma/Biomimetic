"""Check example-based suggestions only after the GPS manual asks for clarification."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.gps_manual import GpsManual
from kuma_native.long_training import file_hash
from kuma_native.question_selector import lexical_features
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_procedure_examples import best_example
from tools.verify_kuma_procedure_retrieval import ranking


CONTROLS = (
    'Quanto já foi entregue no item 2.40 na semana passada?',
    'Quanto o órgão pagou ontem no item 2.4?',
    'Qual é o prazo da ET selecionada?',
    'Qual é a quantidade prevista na PPU desta contratação?',
    'Como trocar o toque do telefone?',
    'Qual é a temperatura prevista em Curitiba?',
    'Como fazer café?',
    'Qual time venceu o campeonato estadual?',
)


def suggestions(response, source_order):
    baseline = [candidate['reference'] for candidate in response.get('candidates', ())]
    if response.get('reason') != 'procedure_evidence_uncertain' or not baseline:
        return baseline, baseline
    # Only suggest an example-backed note already found in the lexical search.
    best = next(name for name in source_order if name in baseline)
    return baseline, list(dict.fromkeys((baseline[0], best, *baseline)))[:2]


def run(notes, source, output):
    previous = read(source)
    digest = {path.name: file_hash(path) for path in sorted(notes.glob('*.md'))}
    if not previous['complete'] or previous['notes_sha256'] != digest:
        raise ValueError('Expected the archived manual and example evaluation')
    manual = GpsManual(notes)
    rows = []
    names = tuple(previous['support'])
    vectors = torch.stack([torch.stack([lexical_features(question) for question in group])
                           for group in previous['support'].values()])
    cases = [(row['split'], row['question'], row['expected'], row['orders']['lexical_examples']) for row in previous['cases']]
    for question in CONTROLS:
        scores = dict(zip(names, best_example(vectors, lexical_features(question)), strict=True))
        cases.append(('controls', question, None, ranking(scores, names)))
    for split, question, expected, source_order in cases:
        response = manual.answer(question)
        before, after = suggestions(response, source_order)
        rows.append({'split': split, 'question': question, 'expected': expected, 'response': response,
                     'fixed_shortlist': before[:2], 'example_shortlist': after[:2], 'original_candidates': before})
    totals = {}
    for split in ('retest', 'reserved', 'fresh', 'controls'):
        group = [row for row in rows if row['split'] == split]
        answered = [row for row in group if row['response']['status'] == 'answered']
        review = [row for row in group if row['response']['status'] == 'review']
        totals[split] = {'cases': len(group), 'answered': len(answered), 'review': len(review),
                         'correct_answers': sum(row['response']['evidence']['reference'] == row['expected'] for row in answered),
                         'original_top3': sum(row['expected'] in row['original_candidates'] for row in review),
                         'fixed_shortlist': sum(row['expected'] in row['fixed_shortlist'] for row in review),
                         'example_shortlist': sum(row['expected'] in row['example_shortlist'] for row in review),
                         'changed_shortlists': sum(row['fixed_shortlist'] != row['example_shortlist'] for row in review),
                         'controls_with_suggestions': sum(row['expected'] is None and bool(row['example_shortlist']) for row in review)}
    write_report(output, {'complete': True, 'promoted': False, 'uses_model_inference': False,
                          'source_sha256': file_hash(source), 'notes_sha256': digest,
                          'keeps_reply_verbatim': True, 'totals': totals, 'cases': rows})
    print(totals, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('notes', 'source', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))
