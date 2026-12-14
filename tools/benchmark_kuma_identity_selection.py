"""Separate neural ranking from evidence validation on new fictional conflicts."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.grounded_reply import render_reply
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_complete_identity_drafts import rank_formulations
from tools.benchmark_kuma_gps_transfer import add_candidate
from tools.benchmark_kuma_identity_adaptation import GROUP
from tools.benchmark_kuma_identity_writing import CODE, validate
from tools.train_gps_workflow_writer import Case, WORDING
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


FAMILIES = ('acondicionamento de azulejos', 'calibração de lupas', 'higienização de mapas',
            'inventário de caixas acústicas', 'inspeção de vitrôs', 'troca de suportes de placas')
FIELDS = ('o equipamento', 'o local de execução')


def evidence_cases():
    for index, family in enumerate(FAMILIES, 1):
        for field_index, field in enumerate(FIELDS, 1):
            key = f'ficha-{index}-{field_index}'
            et = f'FICTICIO-CADERNO-ET-{index}{field_index}'
            ppu = f'FICTICIO-CADERNO-PPU-{index}{field_index}'
            prompt = (f'Ata de verificação de {family}, {key}. Campo auditado: [F].\n'
                      'ET informa [A]. PPU informa [B].\nRegistre a pendência da auditoria.\nResposta:')
            yield Case(key, family, GROUP, prompt, '', {'A': f'o código da ET, {et}',
                                                       'B': f'o código da PPU, {ppu}', 'F': field})


def checked_formulations(row, found):
    """Use the two already verified source spans for the same field and item."""
    et, ppu = (found.get(role) for role in ('et', 'ppu'))
    if not et or not ppu or not CODE.fullmatch(et) or not CODE.fullmatch(ppu) or et == ppu:
        return []
    return [answer for wording in WORDING[GROUP] if (answer := render_reply(wording, row.values))
            and validate(answer, et, ppu)['accepted']]


def run(profile, archive, previous, output):
    active, prior = read(profile), read(previous)
    gpu = read(archive / 'report.json')
    weights_path = archive / 'reptile.pt'
    weights_sha = file_hash(weights_path)
    if (not prior['complete'] or not prior['fictional'] or prior['promoted']
            or prior['checkpoint_sha256'] != active['checkpoint_sha256']
            or weights_sha != prior['reptile_sha256'] or gpu['arms']['reptile']['weights_sha256'] != weights_sha):
        raise ValueError('Expected the completed selection experiment for this checkpoint')
    cases = list(evidence_cases())
    runtime = UnifiedKuma.from_profile(profile, active)
    start, stop, columns = add_candidate(runtime, 512)
    weights = torch.load(weights_path, map_location='cpu', weights_only=True)
    if [start, stop] != gpu['band'] or weights.shape != columns.shape or not torch.isfinite(weights).all():
        raise ValueError('Incompatible Reptile weights')
    ranked = {'active': runtime.evaluate_writer(cases, rank_formulations)}
    with torch.no_grad():
        columns.copy_(weights)
    try:
        ranked['reptile'] = runtime.evaluate_writer(cases, rank_formulations, band='gps_transfer')
    finally:
        with torch.no_grad():
            columns.zero_()
    if torch.count_nonzero(columns):
        raise ValueError('Experimental projection leaked into the active weights')
    rows, controls = [], []
    for row in cases:
        et, ppu = (row.values[key].rsplit(', ', 1)[-1] for key in ('A', 'B'))
        verified = {'et': et, 'ppu': ppu}
        deterministic = checked_formulations(row, verified)
        details = {}
        for arm, entries in ranked.items():
            options = entries[row.key]
            chosen = next((entry['answer'] for entry in options if entry['exact'] and entry['answer'] in deterministic), None)
            details[arm] = {'top_exact': options[0]['exact'], 'selected': chosen, 'options': options}
        rows.append({'key': row.key, 'family': row.family, 'prompt': row.prompt, 'values': row.values,
                     'deterministic': deterministic[0] if deterministic else None, 'arms': details})
        # Compare the same draft values to incomplete or non-conflicting source evidence.
        for name, observed in (('et_missing', {'ppu': ppu}), ('ppu_missing', {'et': et}),
                               ('same_code', {'et': et, 'ppu': et}), ('unverified_code', {'et': et, 'ppu': '?'}),
                               ('different_ppu', {'et': et, 'ppu': ppu + 'X'})):
            controls.append({'key': row.key, 'kind': name, 'evidence': observed,
                             'accepted': bool(checked_formulations(row, observed))})
    summary = {arm: {'top_exact': sum(row['arms'][arm]['top_exact'] for row in rows),
                     'validated': sum(row['arms'][arm]['selected'] is not None for row in rows),
                     'same_as_deterministic': sum(row['arms'][arm]['selected'] == row['deterministic'] for row in rows)}
               for arm in ranked}
    report = {'complete': True, 'fictional': True, 'promoted': False, 'checkpoint_sha256': active['checkpoint_sha256'],
              'source_sha256': file_hash(previous), 'reptile_sha256': weights_sha, 'cases': rows, 'controls': controls,
              'deterministic': sum(row['deterministic'] is not None for row in rows), 'summary': summary,
              'invalid_accepted': sum(row['accepted'] for row in controls)}
    write_report(output, report)
    print(summary, 'deterministic', report['deterministic'], 'invalid accepted', report['invalid_accepted'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for arg in ('profile', 'archive', 'previous', 'output'):
        parser.add_argument(arg, type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
