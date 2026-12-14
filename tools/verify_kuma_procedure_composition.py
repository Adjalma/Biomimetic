"""Test a research-only GPS guide that returns a cited passage for each requested step."""

from argparse import ArgumentParser
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
import re

from kuma_native.gps_manual import GpsManual
from kuma_native.long_training import file_hash
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


GUIDE_TOPICS = {
    'entrevista.md': r'\bentrevista\b|\b(?:prepar[oa]|inici[oa]|abro)\s+(?:uma?|a)\s+ET\b',
    'secoes.md': r'\b(?:quais|que)\s+seções\b|\bestrutura\s+da\s+(?:ET|especificação)\b',
    'parcelas.md': r'\b(?:escopo|seção\s+6)\b[^?.;]{0,45}\b(?:linhas?|parcelas?|itens?)\b[^?.;]{0,20}\bPPU\b',
    'medicao.md': r'\b(?:confi(?:ro|rar)|verifi(?:co|car)|chec(?:o|ar))\s+(?:o\s+)?aceite\b|\bcritério[s]?\s+de\s+medição\b',
    'financeiro.md': r'\b(?:colunas?\s+(?:financeiras?|G\b)|Anexo\s+II|(?:campos?|dados?)\s+financeiros?)\b|\b(?:vazio|vazias?|em branco)\b[^?.;]{0,45}\bplanilha\b',
}

# These questions were written after fixing the topic patterns, and remain outside the calibration set.
RESERVED = (
    ('combined', 'Como inicio uma ET e de que forma passo o conteúdo da seção 6 para as parcelas da PPU?',
     ('entrevista.md', 'parcelas.md')),
    ('combined', 'Na estrutura da ET, como localizo as informações e quais são as colunas financeiras da PPU que deixo em branco?',
     ('secoes.md', 'financeiro.md')),
    ('combined', 'Como organizo a entrevista e quais critérios de medição preciso conferir antes de encerrar a ET?',
     ('entrevista.md', 'medicao.md')),
    ('combined', 'Como abro uma ET, crio as linhas da PPU com as atividades descritas e verifico o aceite?',
     ('entrevista.md', 'parcelas.md', 'medicao.md')),
    ('single', 'Na PPU técnica, posso preencher os salários no Anexo II?', ('financeiro.md',)),
    ('single', 'Quais seções da ET devem mencionar o objeto da contratação?', ('secoes.md',)),
    ('control', 'Qual foi a quantidade entregue de fato no item 2.40 e quando houve aceite?', ('gps_document_required',)),
    ('control', 'Como o motorista configura o painel de som do ônibus municipal?', ('procedure_evidence_uncertain',)),
)


def respond(manual, question):
    baseline = manual.answer(question)
    if baseline.get('reason') in ('invalid_procedure_question', 'gps_document_required'):
        return baseline
    topics = [name for name, pattern in GUIDE_TOPICS.items() if re.search(pattern, question, re.I)]
    if not topics:
        return baseline
    references = []
    for topic in topics:
        passages = [part for part in manual.passages if part.reference == topic]
        if len(passages) != 1:
            return baseline
        passage, = passages
        references.append({**asdict(passage), 'passage_sha256': sha256(passage.text.encode()).hexdigest()})
    answer = '\n\n'.join(f"{ref['title']}\n{ref['text']}" for ref in references)
    return {'status': 'answered', 'answer': answer, 'evidence': references}


def grade(result, expected, notes):
    cited = result.get('evidence')
    if isinstance(cited, dict):
        cited = [cited]
    if not cited:
        return [result.get('reason')] == sorted(expected)
    observed = []
    for passage in cited:
        name = passage['reference']
        lines = (notes / name).read_text(encoding='utf-8').splitlines()
        start = passage['line'] - 1
        text = passage['text']
        if (lines[start:start + len(text.splitlines())] != text.splitlines() or text not in result['answer']
                or sha256(text.encode()).hexdigest() != passage['passage_sha256']):
            raise ValueError(f'Reply does not cite the archived passage from {name}')
        observed.append(name)
    return result['status'] == 'answered' and sorted(observed) == sorted(expected)


def run(notes, original, output):
    archived = read(original)
    if (not archived['complete'] or archived['uses_model_inference']
            or {name: file_hash(notes / name) for name in archived['notes_sha256']} != archived['notes_sha256']):
        raise ValueError('Expected the original procedure questions and their notes')
    manual = GpsManual(notes)
    known = [
        (row['area'], row['question'], row['expected']) for row in archived['cases']
    ]
    rows = []
    for split, cases in (('retest', known), ('reserved', RESERVED)):
        for area, question, expected in cases:
            baseline, composed = manual.answer(question), respond(manual, question)
            match = {mode: grade(result, expected, notes) for mode, result in (('baseline', baseline), ('composed', composed))}
            rows.append({'split': split, 'area': area, 'question': question, 'expected': expected,
                         'baseline': baseline, 'composed': composed, 'pass': match})
            print(split, area, match, flush=True)
    for earlier, later in zip(archived['cases'], rows):
        if earlier['question'] != later['question'] or earlier['result'] != later['baseline'] or earlier['pass'] != later['pass']['baseline']:
            raise ValueError('The original procedure answers changed during the comparison')
    totals = {}
    for split in ('retest', 'reserved'):
        subset = [row for row in rows if row['split'] == split]
        totals[split] = {'cases': len(subset), **{mode: sum(row['pass'][mode] for row in subset) for mode in ('baseline', 'composed')}}
    write_report(output, {'complete': True, 'promoted': False, 'uses_model_inference': False,
                          'source_sha256': file_hash(original), 'notes_sha256': archived['notes_sha256'],
                          'totals': totals, 'cases': rows})
    print(totals, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for argument in ('notes', 'original', 'output'):
        parser.add_argument(argument, type=Path)
    run(**vars(parser.parse_args()))
