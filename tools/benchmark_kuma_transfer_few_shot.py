"""Measure adaptation from the two Kaggle transfer projections with matched support."""

from argparse import ArgumentParser
from dataclasses import asdict, replace
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.benchmark_kuma_few_shot import DOSES, adapt
from tools.benchmark_kuma_gps_transfer import add_candidate
from tools.train_gps_workflow_writer import Case, NAMES, WORDING, evaluate, normalize_historical_case
from tools.train_kuma_unified import cache
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


FAMILIES = {
    'calibration': ('limpeza de lanternas de latão', 'manutenção de caixas de termógrafo'),
    'held': ('triagem de matrizes de linóleo', 'organização de fichas de meteorologia'),
}
SUPPORT = (
    'Registro de {family}. A revisão encerrada traz [H] como [F]. A revisão em elaboração aguarda confirmação.',
    'Histórico de {family}. Campo [F] preenchido com [H] no expediente anterior. O campo atual está em branco.',
    'Ficha anterior de {family}: [F] = [H]. Nova ficha: campo aberto para validação.',
    'Memória de {family}. O lançamento [H] foi usado em [F]. O dado vigente ainda está pendente.',
)
QUERY = (
    'Passagem de serviço em {family}. Leia a coluna de origem. [F] tem como única referência [H] de um processo encerrado.',
    'Ata de transição para {family}. [H] consta como [F] no encerramento da ordem anterior. A nova ordem ainda não registra o valor.',
    'Extrato fictício de {family}. Campo em aberto no pedido corrente: [F]. Campo na ficha arquivada: [H].',
    'Caderno de revisão de {family}. Área demandante ainda sem posição sobre [F]. A nota antiga informa [H].',
)
GROUP = NAMES.index('historic')


def partition(split):
    for family_index, family in enumerate(FAMILIES[split], 1):
        support_values = (('o local de apoio', 'Oficina Carmim'), ('o prazo de triagem', '11 dias úteis'),
                          ('a unidade de controle', 'envelopes'), ('o documento de aceite', 'ficha da remessa anterior'))
        query_values = (('o identificador da ordem anterior', f'0004{family_index}07'),
                        ('o prazo de entrega', f'{family_index + 26} dias corridos'),
                        ('o local da inspeção', f'Depósito Azulado {family_index}'),
                        ('a unidade de medição', f'caixas de {family_index + 4} peças'))
        groups = []
        for phase, layouts, values in (('support', SUPPORT, support_values), ('query', QUERY, query_values)):
            rows = []
            for index, (layout, (field, reference)) in enumerate(zip(layouts, values, strict=True), 1):
                prompt = layout.format(family=family)
                rows.append(Case(f'{split}-{family_index}-{phase}-{index}', family, GROUP,
                                 f'{prompt}\nQual confirmação deve ser registrada?\nResposta:',
                                 WORDING[GROUP][0], {'F': field, 'H': reference}))
            groups.append(rows)
        yield family, *groups


def evaluate_projection(runtime, rows, columns, weight):
    with torch.no_grad():
        columns.copy_(weight)
    try:
        return runtime.evaluate_writer(rows, evaluate, band='gps_transfer')
    finally:
        with torch.no_grad():
            columns.zero_()


def metrics(reference, outputs):
    return {'correct': sum(row['answer'] is not None for row in outputs.values()),
            'lost_or_changed': sum(row['answer'] is not None and row['answer'] != outputs[key]['answer']
                                   for key, row in reference.items()),
            'answers': outputs}


def select_dose(tasks, method):
    baseline = sum(task['methods'][method]['0']['correct'] for task in tasks)
    eligible = []
    for dose in DOSES[1:]:
        changed = [task['methods'][method][str(dose)] for task in tasks]
        gain = sum(row['correct'] for row in changed) - baseline
        if gain > 0 and not any(row['lost_or_changed'] or row['control_changes'] for row in changed):
            eligible.append((gain, -dose))
    return -max(eligible)[1] if eligible else 0


def diagnose_wording(runtime, columns, weights, reference_report):
    rows = []
    for task in reference_report['held']:
        for entry in task['query']:
            row = Case(**entry)
            if task['methods']['reptile']['0']['answers'][row.key]['answer'] is not None:
                continue
            for wording, prompt in (('original', row.prompt), ('normalizada', normalize_historical_case(row).prompt)):
                for suffix, value in (('numerico', row.values['H']), ('alfanumerico', 'OS-24-A'),
                                      ('texto', 'ficha Azul do expediente anterior')):
                    rows.append(replace(row, key=f'{row.key}-{wording}-{suffix}', prompt=prompt,
                                        values={**row.values, 'H': value}))
    if not rows:
        raise ValueError('Expected held Reptile refusals for the paired diagnostic')
    outputs = {'v3': runtime.write(rows, evaluate, NAMES)['answers']}
    for method, weight in weights.items():
        outputs[method] = evaluate_projection(runtime, rows, columns, weight)
    results = {}
    for name, answers in outputs.items():
        cases = []
        for row in rows:
            response = answers[row.key]
            literal = response['answer'] is not None and all(value in response['answer'] for value in row.values.values())
            cases.append({'case': asdict(row), 'response': response, 'exact_evidence': literal})
        results[name] = cases
        print(name, {label: sum(f'-{label}-' in row['case']['key'] and row['exact_evidence'] for row in cases)
                     for label in ('original', 'normalizada')}, flush=True)
    return results


def run(profile, source, previous, output, *, diagnose=None):
    settings = read(profile)
    kaggle, reconstruction = read(source / 'report.json'), read(source / 'reconstruction.json')
    if (kaggle['status'] != 'complete' or reconstruction['active_source_sha256'] != settings['checkpoint_sha256']
            or kaggle['checkpoint_sha256'] != reconstruction['reconstructed_sha256']):
        raise ValueError('The Kaggle weights must derive from the unmodified active checkpoint')
    bins = {split: list(partition(split)) for split in FAMILIES}
    archived = read(source / 'cases.json')
    archived_prompts = {row['prompt'] for corpus in (archived, read(previous)) for rows in corpus.values() for row in rows}
    prompts = [row.prompt for tasks in bins.values() for _, support, query in tasks for row in support + query]
    if len(set(prompts)) != len(prompts) or set(prompts) & archived_prompts:
        raise ValueError('Support and query prompts must be new')
    controls = [Case(**row) for row in archived['controls'] if row['group'] == GROUP][:2]
    if len(controls) != 2:
        raise ValueError('Expected two archived historical controls per task')
    runtime = UnifiedKuma.from_profile(profile, settings)
    start, stop, columns = add_candidate(runtime, 512)
    if [start, stop] != kaggle['band']:
        raise ValueError('Candidate band differs from the Kaggle run')
    weights = {}
    for method, arm in kaggle['arms'].items():
        path = source / f'{method}.pt'
        if file_hash(path) != arm['weights_sha256']:
            raise ValueError(f'Unexpected weights for {method}')
        weight = torch.load(path, map_location='cpu', weights_only=True)
        if weight.shape != columns.shape or not torch.isfinite(weight).all():
            raise ValueError(f'Invalid projection for {method}')
        weights[method] = weight
    if diagnose is not None:
        reference = read(diagnose)
        if not reference['complete'] or reference['checkpoint_sha256'] != settings['checkpoint_sha256']:
            raise ValueError('The diagnostic must build upon the completed matched benchmark')
        arms = diagnose_wording(runtime, columns, weights, reference)
        if torch.count_nonzero(columns):
            raise ValueError('The active research projection was changed')
        write_report(output, {'complete': True, 'checkpoint_sha256': settings['checkpoint_sha256'],
                              'source': str(diagnose), 'scope': 'Diagnostic on previously rejected held prompts.',
                              'cases': len(arms['v3']), 'arms': arms})
        return
    report = {'complete': False, 'checkpoint_sha256': settings['checkpoint_sha256'],
              'selection_rule': 'Choose the smallest positive dose among equally best calibration gains without losses. '
                                'Held doses are diagnostics and cannot change selection.',
              'support_per_family': 4, 'query_per_family': 4, 'doses': DOSES,
              'controls': [asdict(row) for row in controls], 'calibration': [], 'held': [], 'selection': {}}
    write_report(output, report)
    for split, tasks in bins.items():
        for family, support, query in tasks:
            encoding, = cache(runtime, [support], start, stop)
            rows = query + controls
            control_keys = [row.key for row in controls]
            base = runtime.write(query, evaluate, NAMES)['answers']
            pending = [normalize_historical_case(row) for row in query if base[row.key]['answer'] is None]
            normalized = runtime.evaluate_writer(pending, evaluate) if pending else {}
            task = {'family': family, 'support': [asdict(row) for row in support], 'query': [asdict(row) for row in query],
                    'v3': metrics(base, base), 'normalized_v3_correct': sum(row['answer'] is not None for row in base.values())
                    + sum(row['answer'] is not None for row in normalized.values()), 'methods': {}}
            for method, initial in weights.items():
                variants, losses = adapt(runtime, initial, encoding, GROUP)
                reference = evaluate_projection(runtime, rows, columns, initial)
                query_reference = {row.key: reference[row.key] for row in query}
                doses = {}
                for dose, variant in variants.items():
                    tested = evaluate_projection(runtime, rows, columns, variant) if dose else reference
                    doses[str(dose)] = {**metrics(query_reference, {row.key: tested[row.key] for row in query}),
                                        'control_changes': sum(tested[key]['answer'] != reference[key]['answer']
                                                               for key in control_keys)}
                task['methods'][method] = doses
                task.setdefault('support_loss', {})[method] = losses
            report[split].append(task)
            write_report(output, report)
            print(split, family, {method: {dose: row['correct'] for dose, row in doses.items()}
                                  for method, doses in task['methods'].items()}, flush=True)
        if split == 'calibration':
            report['selection'] = {method: select_dose(report['calibration'], method) for method in weights}
            write_report(output, report)
    if torch.count_nonzero(columns):
        raise ValueError('The active research projection was changed')
    report['complete'] = True
    write_report(output, report)


def main():
    parser = ArgumentParser(description=__doc__)
    for argument in ('profile', 'source', 'previous', 'output'):
        parser.add_argument(argument, type=Path)
    parser.add_argument('--diagnose', type=Path, help='Run a paired wording diagnostic on the completed report')
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))


if __name__ == '__main__':
    main()
