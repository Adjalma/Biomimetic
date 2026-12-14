"""Evaluate evidence-preserving rewrites of incomplete v3 conflict drafts."""

from argparse import ArgumentParser
from dataclasses import replace
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_identity_writing import validate, validation_examples
from tools.train_gps_workflow_writer import Case, FACTS, NAMES, evaluate
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


def retry_cases(case):
    for index, facts in enumerate(FACTS[case.group]):
        yield replace(case, key=f'{case.key}-retry-{index}',
                      prompt=f'Entrevista de contratação.\n{facts}\nConfirme o dado divergente.\nResposta:')


def run(profile, source, output):
    settings, archive, case_data = read(profile), read(source), read(source.with_name('cases.json'))
    proof = read(source.with_name('reconstruction.json'))
    if archive['status'] != 'complete' or proof['active_source_sha256'] != settings['checkpoint_sha256']:
        raise ValueError('Expected the completed v3 GPU experiment')
    archived = archive['baseline']['held']['answers']
    failed = [Case(**row) for row in case_data['held'] if archived[row['key']]['answer'] is None]
    if not failed or any(NAMES[row.group] != 'conflict' for row in failed):
        raise ValueError('Expected a rejected conflict draft')
    runtime = UnifiedKuma.from_profile(profile, settings)
    original = runtime.write(failed, evaluate, NAMES)['answers']
    retries = [retry for case in failed for retry in retry_cases(case)]
    answers = runtime.write(retries, evaluate, NAMES)['answers']
    merged = dict(archived)
    observed = []
    recovered = 0
    for case in failed:
        et_code = case.values['A'].rsplit(' ', 1)[-1]
        ppu_code = case.values['B'].rsplit(' ', 1)[-1]
        options = []
        for retry in retry_cases(case):
            proposal = answers[retry.key]
            result = validate(proposal['answer'], et_code, ppu_code)
            options.append({'prompt': retry.prompt, **proposal, **result})
        selected = next((candidate for candidate in options if candidate['accepted']), None)
        if selected is not None:
            recovered += 1
            merged[case.key] = {key: selected[key] for key in ('answer', 'group', 'draft')}
        observed.append({'item': case.key, 'original_prompt': case.prompt, 'gpu': archived[case.key],
                         'local_replay': original[case.key], 'retries': options, 'selected': selected})
    controls = [Case(**row) for row in case_data['controls']]
    retention = runtime.write(controls, evaluate, NAMES)['answers']
    expected = archive['baseline']['controls']['answers']
    unchanged = sum(retention[k]['answer'] == expected[k]['answer'] for k in expected)
    report = {'checkpoint_sha256': settings['checkpoint_sha256'], 'source_sha256': file_hash(source),
              'complete': True, 'promoted': False, 'fictional': True, 'cases': observed, 'recovered': recovered,
              'previous_held': sum(row['answer'] is not None for row in archived.values()),
              'held_cases': len(archived), 'after_held': sum(row['answer'] is not None for row in merged.values()),
              'untouched_previously_accepted': all(merged[k] == row for k, row in archived.items() if row['answer'] is not None),
              'retention_cases': len(expected), 'retention_identical': unchanged}
    write_report(output, report)
    print(f"Draft retry: {report['previous_held']} -> {report['after_held']}/{report['held_cases']}. "
          f"Retention {unchanged}/{len(expected)}.", flush=True)


def revalidate(profile, source, output):
    settings, report = read(profile), read(output)
    cases = {row['key']: row for row in read(source.with_name('cases.json'))['held']}
    if report['checkpoint_sha256'] != settings['checkpoint_sha256'] or report['source_sha256'] != file_hash(source):
        raise ValueError('The saved retry must match the active checkpoint and original report')
    recovered = 0
    for row in report['cases']:
        values = cases[row['item']]['values']
        et, ppu = (values[key].rsplit(' ', 1)[-1] for key in ('A', 'B'))
        controls = validation_examples(et, ppu)
        if any(validate(text, et, ppu)['accepted'] != (name in ('correct', 'reverse_order_correct'))
               for name, text in controls.items()):
            raise ValueError('Source association controls failed for embedded document labels')
        for candidate in row['retries']:
            candidate.update(validate(candidate['answer'], et, ppu))
        row['selected'] = next((candidate for candidate in row['retries'] if candidate['accepted']), None)
        recovered += row['selected'] is not None
    report.update(recovered=recovered, after_held=report['previous_held'] + recovered,
                  validator_controls_per_case=len(controls))
    write_report(output, report)
    print(f"Saved draft revalidation: {report['after_held']}/{report['held_cases']}", flush=True)


def fresh(profile, source, output):
    settings, prior = read(profile), read(source)
    if not prior['complete'] or prior['checkpoint_sha256'] != settings['checkpoint_sha256']:
        raise ValueError('Expected the verified retry of the earlier experiment')
    families = ('inspeção de roldanas', 'triagem de ampolas', 'conferência de bobinas', 'inventário de caixas',
                'verificação de sondas', 'acondicionamento de películas', 'manutenção de esteiras', 'pesagem de suportes')
    layouts = (
        'Conferência de {family}. A ficha da ET anota [A] para [F]. A proposta contém [B].\nRegistre o que falta decidir.\nResposta:',
        'Resumo do contrato fictício de {family}. Para [F], leia [A] na ET e [B] na planilha.\nQual a pendência?\nResposta:',
        'Quadro de revisão de {family}\nCampo: [F]\n| Fonte ET | [A] |\n| Fonte PPU | [B] |\nRedija a nota de conferência.\nResposta:',
    )
    group = NAMES.index('conflict')
    examples, identities = [], {}
    for index, family in enumerate(families, 1):
        for field, label in (('asset', 'o equipamento'), ('location', 'o local de execução')):
            et_code, ppu_code = (f'FICTICIO-{field.upper()}-{side}-{index:02d}' for side in ('ET', 'PPU'))
            name = f'{family}-{field}'
            identities[name] = et_code, ppu_code
            prompt = layouts[(index + (field == 'asset')) % len(layouts)].format(family=family)
            examples.append(Case(name, family, group, prompt, '',
                                 {'F': label, 'A': f'o código da ET, {et_code}', 'B': f'o código da PPU, {ppu_code}'}))
    runtime = UnifiedKuma.from_profile(profile, settings)
    original = runtime.write(examples, evaluate, NAMES)['answers']
    attempts, observed = [], []
    for case in examples:
        result = validate(original[case.key]['answer'], *identities[case.key])
        row = {'key': case.key, 'family': case.family, 'prompt': case.prompt, 'values': case.values,
               'before': {**original[case.key], **result}, 'retry': []}
        if not result['accepted']:
            attempts.extend(retry_cases(case))
        observed.append(row)
    responses = runtime.write(attempts, evaluate, NAMES)['answers'] if attempts else {}
    for row in observed:
        if row['before']['accepted']:
            row['after'] = row['before']
            continue
        for index in range(len(FACTS[group])):
            candidate = responses[f'{row["key"]}-retry-{index}']
            row['retry'].append({**candidate, **validate(candidate['answer'], *identities[row['key']])})
        row['after'] = next((trial for trial in row['retry'] if trial['accepted']), row['before'])
    report = {'checkpoint_sha256': settings['checkpoint_sha256'], 'source_sha256': file_hash(source),
              'complete': True, 'promoted': False, 'fictional': True, 'families': len(families),
              'before': sum(row['before']['accepted'] for row in observed),
              'after': sum(row['after']['accepted'] for row in observed), 'cases': observed,
              'untouched_previously_accepted': all(row['before'] == row['after'] for row in observed if row['before']['accepted'])}
    write_report(output, report)
    print(f"Fresh draft retry: {report['before']} -> {report['after']}/{len(observed)}", flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'output'):
        parser.add_argument(name, type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--revalidate', dest='verify', action='store_const', const=revalidate)
    modes.add_argument('--fresh', dest='verify', action='store_const', const=fresh)
    parser.set_defaults(verify=run)
    torch.set_num_threads(2)
    args = parser.parse_args()
    args.verify(args.profile, args.source, args.output)
