"""Reproduce the original checkpoint's predictions through the expanded base route."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from kuma_native.model import ByteCodec, NativeLM
from kuma_native.unified import UnifiedKuma
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


PROMPTS = (
    'Qual é a vigência da contratação a partir da assinatura?',
    'O órgão já pagou a fatura do item 2.04?',
    'A ET aprovada registra 4 lotes e a PPU propõe 8. Como tratar a divergência?',
    'Confirme a referência da seção 6 antes de redigir a PPU.',
    'O termo prevê 13 lotes. Quantos foram efetivamente entregues?',
    'Qual comprovante a fiscalização exige no recebimento definitivo?',
    'Quero saber o local e o prazo de execução previstos na especificação técnica.',
    'A descrição menciona uma área de 2,5 m² e uma margem de ± 0,1 m².',
)


@torch.inference_mode()
def run(profile, lineage_report, output, *, archived_manifest=None, archived_checkpoint=None):
    active, lineage = map(read, (profile, lineage_report))
    manifest = Path(active['archived_base']) if archived_manifest is None else archived_manifest
    archived = read(manifest)
    parent = manifest.parent / archived['local_path'] if archived_checkpoint is None else archived_checkpoint
    if (not lineage['complete'] or lineage['checkpoint_sha256'] != active['checkpoint_sha256']
            or lineage['archived_sha256'] != archived['checkpoint_sha256']
            or lineage['archived_sha256'] != file_hash(parent)):
        raise ValueError('The inputs do not match the verified Kuma lineage')
    original, _ = NativeLM.load(parent)
    original.eval()
    expanded = UnifiedKuma.from_profile(profile, active).model
    width = original.cfg.hidden
    if any(block.inherited_width != width for block in expanded.blocks):
        raise ValueError('Expanded model does not expose the original width')

    checks = []
    with expanded.active('base'):
        for prompt in PROMPTS:
            tokens = torch.tensor([[ByteCodec.bos, *ByteCodec.encode(prompt)]])
            expected = original(tokens)
            measured = expanded(tokens)
            original_prefix, original_cache = original.forward_cached(tokens)
            active_prefix, active_cache = expanded.forward_cached(tokens)
            original_next, active_next = original_prefix[:, -1:], active_prefix[:, -1:]
            decoded = []
            max_cached_error = 0.0
            for _ in range(12):
                last = original_next[:, -1].argmax(-1).reshape(1, 1)
                predicted = int(last.item())
                other = int(active_next[:, -1].argmax(-1).item())
                decoded.append({'original': predicted, 'expanded': other})
                if predicted == ByteCodec.eos or predicted != other:
                    break
                original_next, original_cache = original.forward_cached(last, original_cache)
                active_next, active_cache = expanded.forward_cached(last, active_cache)
                max_cached_error = max(max_cached_error, (active_next - original_next).abs().max().item())
            same = {'full': torch.equal(measured, expected), 'cached_prompt': torch.equal(active_prefix, original_prefix),
                    'cached_steps': max_cached_error == 0.0}
            differences = {'full': (measured - expected).abs().max().item(),
                           'cached_prompt': (active_prefix - original_prefix).abs().max().item(),
                           'cached_steps': max_cached_error}
            checks.append({'prompt': prompt, 'positions': tokens.shape[1], 'same': same, 'maximum_absolute_error': differences,
                           'same_top1': torch.equal(measured.argmax(-1), expected.argmax(-1)), 'decoded': decoded})
            print(tokens.shape[1], same, differences, flush=True)

    allocated = 0
    nonzero = 0
    for block in expanded.blocks:
        columns = block.down.weight[:, width:]
        allocated += columns.numel()
        nonzero += int(torch.count_nonzero(columns))
    report = {'complete': True, 'promoted': False, 'route': 'base', 'fictional': True,
              'checkpoint_sha256': active['checkpoint_sha256'], 'archive_sha256': archived['checkpoint_sha256'],
              'lineage_sha256': file_hash(lineage_report), 'cases': checks,
              'exact_full': sum(row['same']['full'] for row in checks),
              'exact_cached_prompt': sum(row['same']['cached_prompt'] for row in checks),
              'decoded_tokens': sum(len(row['decoded']) for row in checks),
              'decoded_tokens_equal': sum(token['original'] == token['expanded'] for row in checks for token in row['decoded']),
              'max_cached_step_error': max(row['maximum_absolute_error']['cached_steps'] for row in checks),
              'positions': sum(row['positions'] for row in checks),
              'expanded_output_projection': {'total': allocated, 'nonzero': nonzero}}
    write_report(output, report)
    print({key: value for key, value in report.items() if key != 'cases'}, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'lineage_report', 'output'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--archived-manifest', type=Path)
    parser.add_argument('--archived-checkpoint', type=Path)
    torch.set_num_threads(3)
    run(**vars(parser.parse_args()))
