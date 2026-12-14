"""Avaliação final de gerações em exemplos reservados; não treina nem seleciona."""
import json
from pathlib import Path
import re
import time

import torch

from .continuation import load_parent
from .data import read_examples, validate_partition
from .long_training import file_hash


def table_rows(text):
    rows = []
    for line in text.splitlines():
        cells = [part.strip() for part in line.strip().strip('|').split('|')]
        if cells and re.fullmatch(r'\d+', cells[0]):
            rows.append(cells)
    return rows


def inspect_answer(target, answer, prompt):
    """Checagens conservadoras de formato/dados; não é auditoria semântica."""
    expected, actual = table_rows(target), table_rows(answer)
    refs = r'\b(?:ABNT\s+)?(?:NBR|ISO|NR)\s*[-:]?\s*\d+(?:[-:]\d+)*'
    supplied = {m.group().upper() for m in re.finditer(refs, prompt, re.I)}
    generated = {m.group().upper() for m in re.finditer(refs, answer, re.I)}
    money = bool(re.search(r'(?:R\$|US\$|\$|€|£)\s*\d|\b\d+(?:[.,]\d+)*\s*(?:real|reais|dólar(?:es)?|euros?)\b',
                           answer, re.I))
    priced_header = any(re.search(r'preço|valor\s+unitário|total\s+monetário', line, re.I)
                        for line in answer.splitlines() if '|' in line)
    return {'exact_target_match': answer.strip() == target.strip(),
            'ppu_expected': bool(expected),
            'ppu_rows_preserved_exactly': actual == expected if expected else None,
            'expected_ppu_rows': len(expected), 'generated_ppu_rows': len(actual),
            'monetary_amount_detected': money, 'price_column_detected': priced_header,
            'unprovided_reference_identifiers': sorted(generated - supplied),
            'semantic_correctness': 'not_automatically_certified'}


def evaluate(parent, reserved, reserved_root, training, training_root, output, *,
             device='cuda', limit_cases=16, max_new_bytes=1024, max_seconds=1800):
    if limit_cases < 1 or max_new_bytes < 1 or max_seconds <= 0 or device not in ('cpu', 'cuda'):
        raise ValueError('Configuração inválida')
    if device == 'cuda' and not torch.cuda.is_available():
        raise ValueError('CUDA indisponível')
    held = read_examples(reserved, reserved_root, allow_synthetic=True)
    seen = read_examples(training, training_root, allow_synthetic=True)
    if any(e.split != 'test' for e in held) or any(e.split == 'test' for e in seen):
        raise ValueError('Reservado deve conter somente test; treino não pode conter test')
    validate_partition(seen + held)
    # Round-robin across families prevents a small case budget covering just one.
    families = sorted({e.family for e in held})
    groups = {f: sorted([e for e in held if e.family == f], key=lambda e: e.id) for f in families}
    selected = [groups[f][i] for i in range(max(map(len, groups.values())))
                for f in families if i < len(groups[f])][:limit_cases]
    model = load_parent(parent).to(device).eval()
    output.mkdir(parents=True, exist_ok=False)
    report = {'parent_sha256': file_hash(parent), 'reserved_sha256': file_hash(reserved),
              'training_sha256': file_hash(training), 'device': device,
              'trained': False, 'used_for_selection': False, 'production_ready': False,
              'synthetic': any(e.provenance == 'synthetic_test' for e in held),
              'human_reviewed': all(e.provenance == 'human_reviewed' for e in held),
              'scope': 'curriculum_tasks_not_complete_contracts',
              'reserved_total': len(held), 'planned_cases': len(selected), 'cases': []}
    start = time.monotonic()
    def save():
        report['elapsed_seconds'] = time.monotonic() - start
        temp = output / 'report.tmp'
        temp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        temp.replace(output / 'report.json')
    save()
    for e in selected:
        if time.monotonic() - start >= max_seconds:
            break
        room = model.cfg.context - len(e.prompt.encode()) - 1
        if room < 1:
            row = {'id': e.id, 'family': e.family, 'status': 'prompt_exceeds_context'}
        else:
            limit = min(room, max_new_bytes)
            with torch.autocast(device, dtype=torch.float16, enabled=device == 'cuda'):
                answer = model.generate(e.prompt, limit=limit)
            row = {'id': e.id, 'family': e.family, 'contract': e.contract,
                   'prompt': e.prompt, 'target': e.target, 'answer': answer,
                   'generation_limit_bytes': limit, 'status': 'evaluated',
                   'checks': inspect_answer(e.target, answer, e.prompt)}
        report['cases'].append(row)
        save()
    report['completed_planned_cases'] = len(report['cases']) == len(selected)
    save()
    return report


if __name__ == '__main__':
    import argparse
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('parent', 'reserved', 'reserved-root', 'training', 'training-root', 'output'):
        p.add_argument('--' + name, type=Path, required=True)
    p.add_argument('--device', choices=('cuda', 'cpu'), default='cuda')
    p.add_argument('--limit-cases', type=int, default=16)
    p.add_argument('--max-new-bytes', type=int, default=1024)
    p.add_argument('--seconds', type=float, default=1800)
    a = p.parse_args()
    print(json.dumps(evaluate(a.parent, a.reserved, a.reserved_root, a.training, a.training_root,
                             a.output, device=a.device, limit_cases=a.limit_cases,
                             max_new_bytes=a.max_new_bytes, max_seconds=a.seconds), indent=2))
