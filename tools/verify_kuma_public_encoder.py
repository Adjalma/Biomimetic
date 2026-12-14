"""Measure the public contract selector with either feature input masked."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.question_selector import lexical_features, LEXICAL_WIDTH
from kuma_native.unified import UnifiedKuma
from tools.benchmark_contract_clauses import case_parts
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_public_contracts import check_sources, grade


def run(profile, public, source, trace, output):
    active, archive, traced = map(read, (profile, source, trace))
    manifest = read(public / 'manifest.json')
    if (not archive['complete'] or not traced['complete']
            or active['checkpoint_sha256'] != archive['checkpoint_sha256']
            or active['checkpoint_sha256'] != traced['checkpoint_sha256']
            or archive['manifest_sha256'] != file_hash(public / 'manifest.json')
            or traced['source_sha256'] != file_hash(source)):
        raise ValueError('Expected a traced evaluation of the active checkpoint')
    check_sources(public, manifest)
    runtime = UnifiedKuma.from_profile(profile, active)
    rows = []
    for known, baseline in zip(archive['cases'], traced['cases'], strict=True):
        name, question = known['case'], known['question']
        if (baseline['case'], baseline['question'], baseline['result']) != (name, question, known['result']):
            raise ValueError(f'Trace differs for {question}')
        parts = case_parts(public, name)
        outcomes = {'full': known}
        for condition in ('lexical_only', 'transformer_only'):
            chat = runtime.open_chat(evidence_parts=parts)
            original_features = chat.featurizer
            if condition == 'lexical_only':
                def featurizer(encoder, text):
                    lexical = lexical_features(text)
                    return torch.cat((lexical.new_zeros(2 * encoder.cfg.width), lexical))
            else:
                def featurizer(encoder, text):
                    vector = original_features(encoder, text)
                    return torch.cat((vector[:-LEXICAL_WIDTH], vector.new_zeros(LEXICAL_WIDTH)))
            chat.featurizer = featurizer
            result = chat.answer(question)
            outcomes[condition] = grade(parts, manifest, name, question, known['expected_route'],
                                        known['expected_words'], known['group'], result)
        used_classifier = bool(baseline['classifier_calls'])
        if not used_classifier and any(row['result'] != known['result'] for row in outcomes.values()):
            raise ValueError(f'A non-classified control changed for {question}')
        rows.append({'case': name, 'question': question, 'used_classifier': used_classifier, 'outcomes': outcomes})
        print(name, question, [row['result']['status'] for row in outcomes.values()], flush=True)

    counts = {}
    for condition in ('full', 'lexical_only', 'transformer_only'):
        subset = [row['outcomes'][condition] for row in rows if row['used_classifier']]
        counts[condition] = {'classifier_cases': len(subset),
                             'correct_answers': sum(row['exact'] for row in subset),
                             'correct_reviews': sum(row['safe_review'] for row in subset),
                             'wrong_answers': sum(row['result']['status'] == 'answered' and not row['exact'] for row in subset),
                             'missed_answers': sum(bool(row['expected_words']) and row['result']['status'] != 'answered' for row in subset),
                             'unchanged_controls': sum(not row['used_classifier'] for row in rows)}
    write_report(output, {'complete': True, 'promoted': False, 'public_sources': True,
                          'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source),
                          'trace_sha256': file_hash(trace), 'counts': counts, 'cases': rows})
    print(counts, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'public', 'source', 'trace', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
