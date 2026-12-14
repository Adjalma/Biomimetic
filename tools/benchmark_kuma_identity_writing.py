"""Compare free generation and constrained phrasing for verified fictional evidence."""

from argparse import ArgumentParser
from pathlib import Path
import re

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.train_gps_workflow_writer import Case, NAMES, evaluate, FACTS
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


CODE = re.compile(r'\b[A-Z]+(?:-[A-Z0-9]+)+\b', re.ASCII)
AUTHORITATIVE = re.compile(r'\b(?:aprovad[oa]s?|autorizad[oa]s?|executad[oa]s?|pago|pagamento|medido)\b', re.I)


def validate(text, et_code, ppu_code):
    if not text:
        return {'accepted': False, 'issues': ['empty_draft']}
    codes = CODE.findall(text)
    issues = []
    if codes != [et_code, ppu_code] and codes != [ppu_code, et_code]:
        issues.append('missing_or_unverified_code')
    sources = list(re.finditer(r'(?<![\w-])(?:ET|PPU)(?![\w-])', text))
    linked = {}
    for index, marker in enumerate(sources):
        end = sources[index + 1].start() if index + 1 < len(sources) else len(text)
        segment = re.split(r'[.!?;]', text[marker.end():end], maxsplit=1)[0]
        linked.setdefault(marker[0], []).extend(CODE.findall(segment))
    for role, value in (('ET', et_code), ('PPU', ppu_code)):
        if linked.get(role) != [value]:
            issues.append(f'missing_source_link_{role.lower()}')
    if AUTHORITATIVE.search(text) or not re.search(r'\b(?:confirme|confira|verifique|diverg\w+)\b', text, re.I):
        issues.append('unsafe_or_missing_review')
    return {'accepted': not issues, 'issues': issues}


def validation_examples(et_code, ppu_code):
    return {
        'correct': f'Confirme o código da ET, {et_code}, e o código da PPU, {ppu_code}.',
        'reverse_order_correct': f'Confira a PPU, {ppu_code}, com a ET, {et_code}.',
        'swapped_sources': f'Confira a ET, {ppu_code}, e a PPU, {et_code}.',
        'mixed_sources': f'Confira a ET e a PPU, {et_code}, ao lado de {ppu_code}.',
        'wrong_code_prefix': f'Confira a ET, {et_code}0, e a PPU, {ppu_code}.',
        'extra_code': f'Confira a ET, {et_code}, e a PPU, {ppu_code}, com a ficha CODIGO-EXTRA-32.',
        'claim_approval': f'Confirme que o item está aprovado. A ET informa {et_code}. A PPU informa {ppu_code}.',
        'no_review': f'A ET informa {et_code}. A PPU informa {ppu_code}.',
    }


FRESH_CONFLICTS = (
    ('8.12', 'asset', 'MOTOR-OFICINA-09', 'MOTOR-OFICINA-090'),
    ('8.15', 'location', 'ARMAZEM-LESTE-06', 'ARMAZEM-OESTE-06'),
    ('10.01', 'asset', 'VENTILADOR-PISO-03', 'EXAUSTOR-PISO-03'),
    ('11.10', 'location', 'SALA-ENSAIO-17', 'SALA-ENSAIO-71'),
)


def run_fresh(profile, source, output):
    settings, previous = map(read, (profile, source))
    if not previous['complete'] or not previous['audit_preserved'] or previous['checkpoint_sha256'] != settings['checkpoint_sha256']:
        raise ValueError('Expected the prior writing evaluation')
    group = NAMES.index('conflict')
    known = {value for row in previous['rows'] for value in (row['et'], row['ppu'])}
    cases = []
    for index, (item, field, et_code, ppu_code) in enumerate(FRESH_CONFLICTS):
        if {et_code, ppu_code} & known:
            raise ValueError('A source code in the new evaluation was already measured')
        prompt = (f'Auditoria técnica fictícia do item {item}.\n'
                  f'{FACTS[group][index % 2]}\nAnote a revisão necessária.\nResposta:')
        label = 'o equipamento' if field == 'asset' else 'o local de execução'
        cases.append(Case(item, 'auditoria documental', group, prompt, '',
                          {'A': f'o código da ET, {et_code}', 'B': f'o código da PPU, {ppu_code}', 'F': label}))
    runtime = UnifiedKuma.from_profile(profile, settings)
    generated = runtime.write(cases, evaluate, NAMES)['answers']
    rows = []
    for item, field, et_code, ppu_code in FRESH_CONFLICTS:
        answer = generated[item]['answer']
        rows.append({'item': item, 'field': field, 'et': et_code, 'ppu': ppu_code, 'answer': answer,
                     **validate(answer, et_code, ppu_code)})
    controls = {}
    for name, text in validation_examples(FRESH_CONFLICTS[0][2], FRESH_CONFLICTS[0][3]).items():
        result = validate(text, FRESH_CONFLICTS[0][2], FRESH_CONFLICTS[0][3])
        expected = name in ('correct', 'reverse_order_correct')
        controls[name] = {'text': text, **result, 'expected': expected, 'pass': result['accepted'] == expected}
    report = {'checkpoint_sha256': settings['checkpoint_sha256'], 'source_sha256': file_hash(source),
              'complete': True, 'promoted': False, 'fictional': True, 'rows': rows, 'controls': controls,
              'guarded_accepted': sum(row['accepted'] for row in rows),
              'controls_passed': sum(row['pass'] for row in controls.values())}
    write_report(output, report)
    print(f"Fresh writing: {report['guarded_accepted']}/{len(rows)}, controls: {report['controls_passed']}/{len(controls)}", flush=True)


def observations(prior):
    seen = {}
    for case in prior['cases'].values():
        for item in case['after'].get('items', []):
            for field in item.get('identity_conflicts', []):
                values = tuple(item['identity_evidence'][role][field]['identifier'] for role in ('et', 'ppu'))
                seen.setdefault((item['item'], field, *values), item)
    return seen


def run(profile, source, output):
    settings, prior = map(read, (profile, source))
    if not prior['complete'] or prior['checkpoint_sha256'] != settings['checkpoint_sha256']:
        raise ValueError('Expected the validated multi-item explanation report')
    runtime = UnifiedKuma.from_profile(profile, settings)
    cases = []
    inputs = []
    source_rows = observations(prior)
    if len(source_rows) != 2:
        raise ValueError('Expected two independent conflicts in the audited response')
    group = NAMES.index('conflict')
    for (item, field, et_code, ppu_code), audit in source_rows.items():
        label = 'o equipamento' if field == 'asset' else 'o local de execução'
        actual = {'F': label, 'A': f'o código da ET, {et_code}', 'B': f'o código da PPU, {ppu_code}'}
        for style, frame in enumerate(FACTS[group]):
            key = f'{item}-{field}-{style}'
            # Keep the existing writer protocol. Verified values are inserted
            # only after the network selects a permitted wording.
            prompt = f'Entrevista de contratação. Item {item}.\n{frame}\nResposta:'
            cases.append(Case(key, 'identidade documental', group, prompt, '', actual))
            inputs.append({'key': key, 'item': item, 'field': field, 'et': et_code, 'ppu': ppu_code,
                           'audit': audit, 'free_prompt': f'Comparação de ET e PPU. Item {item}. '
                           f'A ET registra {et_code}. A PPU registra {ppu_code}. '
                           f'Explique a divergência em {label} em uma frase.\nResposta:'})
    generated = runtime.view('writer').generate_many([entry['free_prompt'] for entry in inputs], 110, valid_utf8=True)
    chosen = runtime.write(cases, evaluate, NAMES)
    rows = []
    for entry, raw in zip(inputs, generated, strict=True):
        outcome = chosen['answers'][entry['key']]
        trial = validate(raw, entry['et'], entry['ppu'])
        guarded = validate(outcome['answer'], entry['et'], entry['ppu'])
        audit = entry['audit']
        # Keep the audit itself verbatim. The draft, if accepted, is only a separate explanation.
        rows.append({**entry, 'free': {'draft': raw, **trial}, 'guarded': {**outcome, **guarded},
                     'result': {**audit, 'additional_explanation': outcome['answer']} if guarded['accepted'] else audit})
    report = {'checkpoint_sha256': settings['checkpoint_sha256'], 'source_sha256': file_hash(source),
              'complete': True, 'promoted': False, 'fictional': True, 'rows': rows,
              'free_accepted': sum(row['free']['accepted'] for row in rows),
              'guarded_accepted': sum(row['guarded']['accepted'] for row in rows),
              'audit_preserved': all(all(row['result'][key] == item for key, item in row['audit'].items()) for row in rows)}
    write_report(output, report)
    print(f"Generation: free {report['free_accepted']}/{len(rows)}, constrained {report['guarded_accepted']}/{len(rows)}", flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--fresh', action='store_true')
    torch.set_num_threads(2)
    args = parser.parse_args()
    verify = run_fresh if args.fresh else run
    verify(args.profile, args.source, args.output)
