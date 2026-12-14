"""Measure paired formatting and source-label changes on previously rejected cases."""

from argparse import ArgumentParser
from dataclasses import replace
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_gps_transfer import add_candidate
from tools.benchmark_kuma_identity_adaptation import GROUP, identity_valid
from tools.benchmark_kuma_transfer_few_shot import evaluate_projection
from tools.train_gps_workflow_writer import Case, WORDING, evaluate
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


VARIANTS = ('original', 'labels', 'inline', 'inline_labels', 'explicit_question')
FRESH_FAMILIES = ('manutenção de leitores de microformas', 'inspeção de bandejas de secagem',
                  'montagem de caixas para cerâmica', 'conservação de cavaletes de mapa',
                  'inventário de armários de lâminas', 'limpeza de lupas de bancada')
FRESH_QUESTIONS = ('Indique a pendência que a equipe precisa revisar.',
                   'Que conferência cabe antes de encaminhar a ficha?',
                   'Registre a providência técnica para este item.')


def layouts(row):
    heading, technical, proposal, question, ending = row.prompt.splitlines()
    if (technical, proposal, ending) != ('Fonte técnica: [A]', 'Proposta: [B]', 'Resposta:'):
        raise ValueError('Expected the original five-line format')
    labeled = ('ET: [A]', 'PPU: [B]')
    replacements = (row.prompt, '\n'.join((heading, *labeled, question, ending)),
                    f'{heading}\n{technical}. {proposal}.\n{question}\n{ending}',
                    f'{heading}\n{labeled[0]}. {labeled[1]}.\n{question}\n{ending}',
                    '\n'.join((heading, technical, proposal, 'Confirme a divergência entre as duas fontes para [F].', ending)))
    for name, prompt in zip(VARIANTS, replacements, strict=True):
        yield replace(row, key=f'{row.key}/{name}', prompt=prompt)


def fresh_cases():
    for index, family in enumerate(FRESH_FAMILIES, 1):
        for label, field in (('ATIVO', 'o equipamento'), ('LOCAL', 'o local de execução')):
            et, ppu = (f'FICTICIO-RESERVA-{label}-{role}-{index:02d}' for role in ('ET', 'PPU'))
            if label == 'ATIVO':
                sources = ('Fonte técnica: [A]', 'Proposta: [B]')
                named = ('ET: [A]', 'PPU: [B]')
            else:
                sources = ('Planilha recebida: [B]', 'Documento do serviço: [A]')
                named = ('PPU: [B]', 'ET: [A]')
            for variant, labels in (('original', sources), ('labels', named)):
                prompt = '\n'.join((f'Ficha de {family} | {index:02d} | [F]', *labels,
                                    FRESH_QUESTIONS[(index - 1) % len(FRESH_QUESTIONS)], 'Resposta:'))
                yield Case(f'reserva-{index}-{label}/{variant}', family, GROUP, prompt, WORDING[GROUP][0],
                           {'A': f'o código da ET, {et}', 'B': f'o código da PPU, {ppu}', 'F': field})


def run(profile, archive, previous, output, *, fresh_from=None):
    active, prior = read(profile), read(previous)
    gpu_path = archive / 'report.json'
    gpu = read(gpu_path)
    weights = archive / 'reptile.pt'
    if (not prior['complete'] or prior['checkpoint_sha256'] != active['checkpoint_sha256']
            or prior['source_sha256'] != file_hash(gpu_path)
            or gpu['arms']['reptile']['weights_sha256'] != file_hash(weights)):
        raise ValueError('Expected the matching few-shot experiment and Reptile weights')
    failed = [Case(**row) for task in prior['tasks']
              for row, outcome in zip(task['query'], task['methods']['reptile']['rows'], strict=True)
              if not outcome['before_exact']]
    if len(failed) != 3:
        raise ValueError('Expected three previous failures')
    if fresh_from is None:
        rows = [variant for case in failed for variant in layouts(case)]
        variants = VARIANTS
    else:
        diagnostic = read(fresh_from)
        if (not diagnostic['complete'] or diagnostic['source_sha256'] != file_hash(previous)
                or diagnostic['reptile_sha256'] != file_hash(weights)):
            raise ValueError('Expected the completed paired diagnostic')
        rows = list(fresh_cases())
        variants = ('original', 'labels')
        corpus = read(archive / 'cases.json')
        seen = {case['prompt'] for group in corpus.values() for case in group}
        seen.update(case['prompt'] for task in prior['tasks'] for split in ('support', 'query') for case in task[split])
        seen.update(case['prompt'] for case in diagnostic['cases'])
        if any(case.prompt in seen for case in rows):
            raise ValueError('The new cases must be disjoint from previous prompts')
    if len({row.prompt for row in rows}) != len(rows):
        raise ValueError('Expected unique test prompts')
    runtime = UnifiedKuma.from_profile(profile, active)
    start, stop, columns = add_candidate(runtime, 512)
    weight = torch.load(weights, map_location='cpu', weights_only=True)
    if [start, stop] != gpu['band'] or weight.shape != columns.shape or not torch.isfinite(weight).all():
        raise ValueError('The saved Reptile projection does not fit the checkpoint')
    arms = {'active': runtime.evaluate_writer(rows, evaluate),
            'reptile': evaluate_projection(runtime, rows, columns, weight)}
    results = [{'case': row.key, 'prompt': row.prompt, 'values': row.values,
                 'outcomes': {name: {**answers[row.key], 'exact': identity_valid(row, answers[row.key])}
                              for name, answers in arms.items()}} for row in rows]
    summary = {method: {variant: sum(row['outcomes'][method]['exact'] for row in results
                                    if row['case'].endswith(f'/{variant}')) for variant in variants}
               for method in arms}
    if torch.count_nonzero(columns) or (fresh_from is None and summary['reptile']['original']):
        raise ValueError('The projection was not restored or the baseline did not reproduce')
    report = {'complete': True, 'fictional': True, 'promoted': False,
              'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(previous),
              'reptile_sha256': file_hash(weights), 'families': len({row.family for row in rows}),
              'summary': summary, 'cases': results}
    if fresh_from is not None:
        report['diagnostic_sha256'] = file_hash(fresh_from)
        report['paired_changes'] = {}
        for arm in arms:
            changes = [(before['outcomes'][arm]['exact'], after['outcomes'][arm]['exact'])
                       for before, after in zip(results[::2], results[1::2], strict=True)]
            report['paired_changes'][arm] = {'recovered': changes.count((False, True)),
                                             'lost': changes.count((True, False))}
    write_report(output, report)
    print(summary, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'archive', 'previous', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--fresh-from', type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
