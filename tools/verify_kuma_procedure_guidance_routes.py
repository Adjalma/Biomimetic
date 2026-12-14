"""Evaluate research-only routing for interview conflicts and normative references."""

from argparse import ArgumentParser
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
import re

from kuma_native.gps_manual import GpsManual
from kuma_native.long_training import file_hash
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_procedure_composition import grade


_NORM = re.compile(r'\b(?:norma|padrão|regra técnica|referência normativa|procedimento técnico)\b', re.I)
_CITATION = re.compile(r'\b(?:ediç(?:ão|ões)|vigên\w*|vigente|versão|cit\w*|inclu\w*|apli\w*)\b', re.I)
_INTERVIEW = re.compile(r'\bentrevista\b|\b(?:área|pessoa|equipe)\s+solicitante\b', re.I)
_CONFIRMATION = re.compile(r'\b(?:confirm\w*|contradi\w*|checklist|valida\w*|diverg\w*)\b', re.I)
_OTHER_SUBJECT = re.compile(r'\b(?:PPU|quantitativ\w*|pagamento|preços?|auditoria|estrutur\w*)\b', re.I)

RESERVE = (
    ('referencias', 'Uma referência normativa está na versão anterior. Que checagens faço antes de citá-la na ET?', 'referencias.md'),
    ('referencias', 'Descobri que o padrão técnico pode estar desatualizado. Como verifico a aplicabilidade da edição?', 'referencias.md'),
    ('referencias', 'Qual evidência guardo sobre vigência e código do procedimento técnico antes de incluir no documento?', 'referencias.md'),
    ('referencias', 'Encontrei a instrução de serviço com uma data antiga. O que devo conferir na fonte?', 'referencias.md'),
    ('entrevista', 'Na entrevista, o requisitante contradiz a primeira informação que já foi validada. Como registro?', 'entrevista.md'),
    ('entrevista', 'A equipe solicitante confirmou outro prazo depois da conversa. Qual informação devo validar?', 'entrevista.md'),
    ('entrevista', 'O requisitante prefere outro local que não bate com o histórico de confirmação. Como decido?', 'entrevista.md'),
    ('controle', 'Depois da entrevista, quais preços e campos monetários vão no Anexo II da PPU técnica?', 'financeiro.md'),
    ('controle', 'Como documento uma divergência de quantitativo entre ET e PPU após a entrevista?', 'divergencias-quantitativos.md'),
    ('controle', 'Quais seções da ET falam de trabalho, local e evidência de aceite?', 'secoes.md'),
    ('controle', 'O que guardo da revisão original ao registrar uma falha crítica de auditoria?', 'auditoria.md'),
    ('controle', 'A nota de pagamento do item 2.04 já foi liquidada hoje?', 'gps_document_required'),
    ('controle', 'Qual vai ser a temperatura amanhã cedo?', 'procedure_evidence_uncertain'),
    ('controle', 'Qual a norma em vigor no documento selecionado?', 'gps_document_required'),
)


def route(manual, question, baseline):
    if baseline.get('reason') in ('gps_document_required', 'invalid_procedure_question') or _OTHER_SUBJECT.search(question):
        return baseline
    reference = None
    if _NORM.search(question) and _CITATION.search(question):
        reference = 'referencias.md'
    elif _INTERVIEW.search(question) and _CONFIRMATION.search(question):
        reference = 'entrevista.md'
    matches = [passage for passage in manual.passages if passage.reference == reference]
    if len(matches) != 1:
        return baseline
    passage, = matches
    return {'status': 'answered', 'answer': passage.text,
            'evidence': {**asdict(passage), 'passage_sha256': sha256(passage.text.encode()).hexdigest()}}


def run(notes, source, output):
    archived = read(source)
    notes_sha = {path.name: file_hash(path) for path in sorted(notes.glob('*.md'))}
    if not archived['complete'] or archived['notes_sha256'] != notes_sha:
        raise ValueError('The original report and notes must match')
    manual = GpsManual(notes)
    old = [(row['split'], row['question'], row['expected'], row['response']) for row in archived['cases']]
    new = [(area, question, expected, None) for area, question, expected in RESERVE]
    if {question for _, question, _, _ in old} & {question for _, question, _, _ in new}:
        raise ValueError('Reserved questions overlap with calibration')
    rows = []
    for split, cases in (('retest', old), ('reserve', new)):
        for area, question, expected, previous in cases:
            baseline = manual.answer(question)
            if previous is not None and baseline != previous:
                raise ValueError('Archived manual result changed')
            candidate = route(manual, question, baseline)
            expected_results = [expected] if expected else ([baseline['reason']] if baseline['status'] == 'review' else [])
            marks = {mode: grade(result, expected_results, notes) for mode, result in (('baseline', baseline), ('candidate', candidate))}
            rows.append({'split': split, 'area': area, 'question': question, 'expected': expected_results,
                         'baseline': baseline, 'candidate': candidate, 'marks': marks})
            if baseline != candidate or not marks['candidate']:
                print(split, area, expected_results, candidate.get('evidence', {}).get('reference', candidate.get('reason')), marks, flush=True)
    totals = {}
    for split in ('retest', 'reserve'):
        selected = [row for row in rows if row['split'] == split]
        totals[split] = {'cases': len(selected), 'baseline': sum(row['marks']['baseline'] for row in selected),
                         'candidate': sum(row['marks']['candidate'] for row in selected),
                         'changes': sum(row['baseline'] != row['candidate'] for row in selected),
                         'regressions': sum(row['marks']['baseline'] and not row['marks']['candidate'] for row in selected)}
    write_report(output, {'complete': True, 'promoted': False, 'uses_model_inference': False,
                          'notes_sha256': notes_sha, 'source_sha256': file_hash(source), 'cases': rows, 'totals': totals})
    print(totals, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('notes', 'source', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))
