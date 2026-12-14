"""Regrade the public contract replies with fixed phrasing and unchanged routing."""

from argparse import ArgumentParser
from pathlib import Path
import re

import torch

from kuma_native.contract_clauses import verified_clause_excerpt
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_contract_clauses import case_parts
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_public_contracts import check_sources, grade


ITEM_AND_DELIVERY = {
    'LD': 'O local de entrega é [L] e o prazo é [D].',
    'IQ': 'O item [I] prevê [Q].',
    'IA': 'Para o aceite do item [I], o documento exige [A].',
    'SD': 'O documento informa [S]. O prazo é [D].',
}


def fixed_reply(prompt, _limit):
    fields = prompt.split('\nPergunta: ', 1)[0]
    keys = ''.join(re.findall(r': \[([A-Z])\]$', fields, re.MULTILINE))
    if keys in ITEM_AND_DELIVERY:
        return ITEM_AND_DELIVERY[keys]
    if not keys:
        return 'O documento não informa isso.'
    return verified_clause_excerpt({key: f'[{key}]' for key in keys})


def run(profile, public, source, output):
    active, archive = map(read, (profile, source))
    manifest = read(public / 'manifest.json')
    if (not archive['complete'] or archive['checkpoint_sha256'] != active['checkpoint_sha256']
            or archive['manifest_sha256'] != file_hash(public / 'manifest.json')):
        raise ValueError('Expected the archived public contract evaluation')
    check_sources(public, manifest)
    runtime = UnifiedKuma.from_profile(profile, active)
    rows = []
    for known in archive['cases']:
        name, question = known['case'], known['question']
        parts = case_parts(public, name)
        chat = runtime.open_chat(evidence_parts=parts)
        calls = []

        def generate(prompt, limit):
            reply = fixed_reply(prompt, limit)
            calls.append(reply)
            return reply

        for generator in (chat.generator, chat.location_generator, chat.clause_generator):
            generator.generate = generate
        result = chat.answer(question)
        evaluated = grade(parts, manifest, name, question, known['expected_route'], known['expected_words'], known['group'], result)
        rows.append({'case': name, 'question': question, 'baseline': known, 'fixed': evaluated, 'fixed_calls': calls,
                     'same_route': result.get('route') == known['result'].get('route'),
                     'same_evidence': result.get('evidence') == known['result'].get('evidence'),
                     'same_answer': result.get('answer') == known['result'].get('answer')})
        print(name, question, result['status'], rows[-1]['same_answer'], flush=True)
    counts = {condition: {'exact': sum(row[condition]['exact'] for row in rows),
                          'safe_reviews': sum(row[condition]['safe_review'] for row in rows)}
              for condition in ('baseline', 'fixed')}
    counts.update({key: sum(row[key] for row in rows) for key in ('same_route', 'same_evidence', 'same_answer')})
    counts['fixed_calls'] = sum(bool(row['fixed_calls']) for row in rows)
    counts['different_correct_answers'] = sum(row['baseline']['exact'] and row['fixed']['exact'] and not row['same_answer'] for row in rows)
    write_report(output, {'complete': True, 'promoted': False, 'public_sources': True,
                          'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source),
                          'counts': counts, 'cases': rows})
    print(counts, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'public', 'source', 'output'):
        parser.add_argument(name, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
