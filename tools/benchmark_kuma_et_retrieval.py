"""Evaluate citation retrieval against the frozen ET paraphrase benchmark."""

from argparse import ArgumentParser
from dataclasses import asdict
from pathlib import Path
import re

from kuma_native.contract_clauses import asks_execution_status
from kuma_native.contract_intent import requests_commercial_value
from kuma_native.gps_et_section_question import answer_et_section
from kuma_native.research_sources import Passage, ranked_passages
from tools.benchmark_kuma_et_router import CONTROL_CALIBRATION, HELD, CONTROL_HELD
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_et_sections import REPLICATION, replication_fixture


SECTION_TITLES = (
    'Introdução e justificativa', 'Objeto e escopo', 'Documentos e normas de referência', 'Definições e significado',
    'Local de execução do serviço', 'Atividades e etapas', 'Requisitos técnicos', 'Equipe e composição',
    'Prazo de execução e duração', 'Subcontratação e terceirização', 'Medição e evidência de aceite',
    'Obrigações da contratada', 'Obrigações da Petrobras',
)
OUTSIDE = re.compile(r'\b(?:catálogo oficial|órgão público|órgão emissor|saldo pessoal|protocolar minha contestação|'
                     r'quanto vai custar|quem assinou)\b', re.I)


def index(document):
    passages = []
    source = document['id'] + '.json'
    for row in document['content']['sections']:
        section = row['number']
        response = answer_et_section(document, source, f'Mostre a seção {section}.')
        evidence = response.get('evidence', {}).get(section) if response else None
        if evidence:
            passages.append(Passage(source, SECTION_TITLES[int(section) - 1], section, 1, evidence['quote']))
    return passages


def rank(question, passages):
    if asks_execution_status(question) or requests_commercial_value(question) or OUTSIDE.search(question):
        return []
    return ranked_passages(question, passages)


def candidates(rows, passages):
    results = []
    for expected, question in rows:
        ranked = rank(question, passages)
        best = ranked[0][0] if ranked else 0
        runner = ranked[1][0] if len(ranked) > 1 else 0
        results.append({'expected': expected, 'question': question, 'score': best, 'margin': best - runner,
                        'ranked': [{'score': score, 'evidence': asdict(passage)} for score, passage in ranked[:3]]})
    return results


def select(rows, score, margin):
    choices = []
    for row in rows:
        answer = row['ranked'][0]['evidence'] if row['ranked'] and row['score'] >= score and row['margin'] >= margin else None
        selected = answer['reference'] if answer else 'review'
        choices.append({**row, 'selected': selected, 'exact': selected == row['expected']})
    return choices


def run(profile, previous, output):
    settings = read(profile)
    baseline = read(previous)
    assert baseline['complete'] and baseline['checkpoint_sha256'] == settings['checkpoint_sha256']
    doc = replication_fixture()
    passages = index(doc)
    calibration_rows = [(number, qs[1]) for number, qs in REPLICATION.items()]
    calibration_rows.extend(('review', question) for question in CONTROL_CALIBRATION)
    held_rows = [*HELD, *(('review', question) for question in CONTROL_HELD)]
    assert [(row['expected'], row['question']) for row in baseline['pilot']] == held_rows
    assert not {question for _, question in calibration_rows} & {question for _, question in held_rows}
    calibration = candidates(calibration_rows, passages)
    held = candidates(held_rows, passages)
    options = []
    for score in range(2, max(row['score'] for row in calibration) + 2):
        for margin in range(1, max(row['margin'] for row in calibration) + 2):
            picked = select(calibration, score, margin)
            if any(not row['exact'] and row['selected'] != 'review' for row in picked):
                continue
            correct = sum(row['exact'] and row['expected'] != 'review' for row in picked)
            options.append((correct, margin, score))
    _, margin, score = max(options)
    results = select(held, score, margin)
    new = {row['question']: row for row in results}
    answers = baseline['pilot']
    # Preserve existing verified answers and try retrieval only for unanswered requests.
    combined = []
    for answer in answers:
        retrieved = new[answer['question']]
        if answer['selected'] == 'review' and retrieved['selected'] != 'review':
            combined.append({'question': answer['question'], 'selected': retrieved['selected'],
                             'expected': answer['expected'], 'exact': retrieved['exact']})
        else:
            combined.append({key: answer[key] for key in ('question', 'selected', 'expected', 'exact')})
    report = {'complete': True, 'checkpoint_sha256': settings['checkpoint_sha256'],
              'scope': 'Previously measured paraphrases with section evidence from one fictional ET.',
              'calibration_threshold': {'score': score, 'margin': margin}, 'indexed_sections': len(passages),
              'calibration': select(calibration, score, margin), 'held': results, 'with_pilot': combined}
    write_report(output, report)
    for label, rows in (('retrieval', results), ('combined', combined)):
        print(label, sum(row['exact'] and row['expected'] != 'review' for row in rows),
              sum(row['exact'] and row['expected'] == 'review' for row in rows),
              sum(not row['exact'] and row['selected'] != 'review' for row in rows), flush=True)


def main():
    parser = ArgumentParser(description=__doc__)
    for argument in ('profile', 'previous', 'output'):
        parser.add_argument(argument, type=Path)
    run(**vars(parser.parse_args()))


if __name__ == '__main__':
    main()
