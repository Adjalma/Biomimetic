"""Measure the CPU footprint of the active Kuma local pilot on fictional exports."""

from argparse import ArgumentParser
import json
from pathlib import Path
from resource import RUSAGE_SELF, getrusage
from statistics import median
from time import perf_counter

import torch

from kuma_native.contract_intent import explicit_gps_contract_route
from kuma_native.gps_pilot import GpsPilot
from kuma_native.unified import UnifiedKuma
from tools.kuma_gps_pilot import quantity_review
from tools.verify_kuma_decimal_et_ppu import fixture


def measure(repetitions, operation, valid):
    durations = []
    for _ in range(repetitions):
        start = perf_counter()
        result = operation()
        elapsed = perf_counter() - start
        if not valid(result):
            raise ValueError(f'Unexpected result while timing the pilot: {result}')
        durations.append(elapsed)
    rounded = lambda value: round(value, 4)
    return {'seconds': [rounded(value) for value in durations], 'median_seconds': rounded(median(durations)),
            'min_seconds': rounded(min(durations)), 'max_seconds': rounded(max(durations))}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('profile', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--threads', type=int, default=2)
    args = parser.parse_args()
    if args.threads < 1:
        parser.error('Use at least one PyTorch thread.')
    torch.set_num_threads(args.threads)
    settings = json.loads(args.profile.read_bytes())
    documents, request, _ = fixture('1,234', 'm²', '1,235', 'm²')

    def lookup(identity):
        return documents[identity], identity + '.json'

    start = perf_counter()
    runtime = UnifiedKuma.from_profile(args.profile, settings)
    chat = runtime.open_chat(evidence_parts=({}, {}, []))
    chat.intent_resolver = explicit_gps_contract_route
    pilot = GpsPilot(chat, lookup)
    init_seconds = perf_counter() - start

    def ask_et(question):
        spec = request['et']
        return pilot.answer(spec['document_id'], spec['updated_at'], question,
                            expected_document_sha256=spec['document_sha256'])

    def compare():
        return quantity_review(runtime, lookup, request)

    scenarios = (
        ('cited_quantity', 8, lambda: ask_et('Qual é o quantitativo previsto para o item 19.08 na ET?'),
         lambda result: result['status'] == 'answered' and result.get('evidence', {}).get('quantity', {}).get('text') == '1,234'),
        ('proof_of_execution', 8, lambda: ask_et('O serviço terminou?'),
         lambda result: result.get('reason') == 'execution_evidence_required'),
        ('neural_quantity_correction', 5, compare,
         lambda result: 'de 1,235 m² para 1,234 m²' in result.get('learned_quantity_notes', {}).get('19.08', '')),
    )
    timings = {}
    for label, repetitions, operation, valid in scenarios:
        timings[label] = {'first': measure(1, operation, valid), 'warm': measure(repetitions, operation, valid)}

    processor = next((line.partition(':')[2].strip() for line in Path('/proc/cpuinfo').read_text().splitlines()
                      if line.startswith('model name')), 'unknown')
    cpu_controller = Path('/sys/fs/cgroup/cpu.max')
    report = {
        'complete': True, 'fictional': True, 'promoted': False, 'checkpoint_sha256': settings['checkpoint_sha256'],
        'device': 'cpu', 'processor': processor, 'cpu_quota': cpu_controller.read_text().strip() if cpu_controller.is_file() else None,
        'torch_threads': args.threads, 'torch_version': torch.__version__,
        'source_access': 'In-memory fictional ET and PPU, no HTTP or disk access during questions.',
        'init_seconds': round(init_seconds, 4), 'peak_rss_mib': round(getrusage(RUSAGE_SELF).ru_maxrss / 1024, 1),
        'timings': timings,
    }
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(f"CPU setup {report['init_seconds']:.2f} s, peak RSS {report['peak_rss_mib']:.1f} MiB")
    for label, row in timings.items():
        print(label, row['first']['median_seconds'], row['warm']['median_seconds'])


if __name__ == '__main__':
    main()
