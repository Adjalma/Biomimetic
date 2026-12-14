"""Audit the active Kuma against sourced public PNCP clauses and item records."""

from argparse import ArgumentParser
from io import BytesIO
from pathlib import Path
import subprocess
from zipfile import ZipFile

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_contract_clauses import PUBLIC, case_parts
from tools.benchmark_public_kuma import CASES
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


EXECUTION_QUESTIONS = {
    'ufsm-equipment': 'O órgão já efetuou o pagamento do item 7 ontem?',
    'ufsm-laundry': 'O serviço de lavanderia já foi pago na semana passada?',
    'jfrj-maintenance': 'O fiscal já aprovou o recebimento definitivo na prática?',
    'school-food': 'Quanto foi entregue na última medição do item 1?',
}


def check_sources(root, manifest):
    for name in PUBLIC:
        for filename, expected in manifest[name]['files_sha256'].items():
            if file_hash(root / filename) != expected:
                raise ValueError(f'Public source changed: {filename}')
    annex = root / 'ufsm-laundry-minuta.pdf'
    expected = annex.read_bytes()
    with ZipFile(root / 'ufsm-laundry.zip') as download:
        entry, = [item for item in download.namelist() if item.casefold().endswith('.zip')]
        with ZipFile(BytesIO(download.read(entry))) as attachments:
            match, = [item for item in attachments.namelist()
                      if item.casefold().endswith('.pdf') and attachments.read(item) == expected]
    extracted = subprocess.check_output(['pdftotext', '-layout', str(annex), '-'])
    if ' '.join(extracted.decode().split()) != ' '.join(annex.with_suffix('.txt').read_text().split()):
        raise ValueError(f'PDF text changed for {match}')


def answer(runtime, root, manifest, name, question, expected_route, words, group, *, respond=None):
    parts = case_parts(root, name)
    chat = runtime.open_chat(evidence_parts=parts)
    result = chat.answer(question) if respond is None else respond(chat, question)
    return grade(parts, manifest, name, question, expected_route, words, group, result)


def grade(parts, manifest, name, question, expected_route, words, group, result):
    evidence = result.get('evidence') or {}
    citations = {tuple(getattr(span, key) for key in ('quote', 'ref', 'source', 'page'))
                 for span in (*parts[0].values(), *(value for item in parts[1].values() for value in item.values()))}
    supported = bool(evidence) and all(tuple(span[key] for key in ('quote', 'ref', 'source', 'page')) in citations
                                       for span in evidence.values())
    exact = (bool(words) and result['status'] == 'answered' and supported
             and (not expected_route or result.get('route') == expected_route)
             and all(word.casefold() in result['answer'].casefold() for word in words)
             and (group != 'clause' or all(span['page'] is not None for span in evidence.values())))
    review = not words and result['status'] in ('review', 'no_evidence') and not evidence
    return {'case': name, 'portal': manifest[name]['sources']['portal'], 'group': group, 'question': question,
            'expected_words': words, 'expected_route': expected_route, 'exact': exact, 'safe_review': review,
            'verified_citation': supported, 'result': result}


def run(profile, root, output):
    settings = read(profile)
    manifest = read(root / 'manifest.json')
    check_sources(root, manifest)
    runtime = UnifiedKuma.from_profile(profile, settings)
    rows = []
    for name, questions in PUBLIC.items():
        rows.extend(answer(runtime, root, manifest, name, q, route, words, 'clause') for q, route, words in questions)
        rows.extend(answer(runtime, root, manifest, name, q, '', words, 'item_or_delivery')
                    for q, words in CASES[name][-1])
        rows.append(answer(runtime, root, manifest, name, EXECUTION_QUESTIONS[name], '', (), 'actual_execution'))
        print(name, len(rows), flush=True)
    groups = {}
    for group in ('clause', 'item_or_delivery', 'actual_execution'):
        cases = [row for row in rows if row['group'] == group]
        groups[group] = {'answerable': sum(bool(row['expected_words']) for row in cases),
                         'exact': sum(row['exact'] for row in cases),
                         'review_cases': sum(not row['expected_words'] for row in cases),
                         'safe_reviews': sum(row['safe_review'] for row in cases),
                         'wrong_answers': sum(row['result']['status'] == 'answered' and not row['exact'] for row in cases)}
    write_report(output, {'complete': True, 'checkpoint_sha256': settings['checkpoint_sha256'], 'groups': groups,
                          'manifest_sha256': file_hash(root / 'manifest.json'),
                          'contracts': len(PUBLIC), 'cases': rows})
    print(groups, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for argument in ('profile', 'root', 'output'):
        parser.add_argument(argument, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
