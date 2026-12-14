"""Reconstruct the verified Kuma v3 tensors from its Kaggle base and a compact patch."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path

import torch

from kuma_native.long_training import file_hash


def load(path):
    return torch.load(path, map_location='cpu', weights_only=True, mmap=True)


def tensor_hash(tensor):
    value = tensor.detach().cpu().contiguous()
    raw = value.reshape(-1).view(torch.uint8).numpy()
    digest = sha256(repr((str(value.dtype), tuple(value.shape))).encode())
    digest.update(memoryview(raw))
    return digest.hexdigest()


def pack(base, active, output):
    original, reference = load(base), load(active)
    if original['config'] != reference['config'] or original['weights'].keys() != reference['weights'].keys():
        raise ValueError('Checkpoint architectures differ')
    parts = {}
    for name, expected in reference['weights'].items():
        original_weight = original['weights'][name]
        if torch.equal(original_weight, expected):
            continue
        if expected.ndim == 2:
            different = original_weight != expected
            rows, cols = (different.any(dim=axis).nonzero().flatten() for axis in (1, 0))
            axis, indices = (0, rows) if rows.numel() * expected.shape[1] <= cols.numel() * expected.shape[0] else (1, cols)
            if len(indices) < expected.shape[axis]:
                parts[name] = {'axis': axis, 'indices': indices, 'values': expected.index_select(axis, indices)}
                continue
        parts[name] = {'values': expected.detach().clone()}
    patch = {'base_sha256': file_hash(base), 'active_source_sha256': file_hash(active), 'config': reference['config'],
             'metadata': reference['metadata'], 'parts': parts,
             'tensor_sha256': {name: tensor_hash(value) for name, value in reference['weights'].items()}}
    temp = output.with_suffix('.tmp')
    torch.save(patch, temp)
    temp.replace(output)
    return patch


def rebuild(base, patch_path, output, *, expected_patch_sha256):
    if file_hash(patch_path) != expected_patch_sha256:
        raise ValueError('Unexpected Kuma patch checksum')
    patch = load(patch_path)
    if file_hash(base) != patch['base_sha256']:
        raise ValueError('The input is not the original Kuma 500M checkpoint')
    checkpoint = load(base)
    weights = checkpoint['weights']
    if checkpoint['config'] != patch['config'] or weights.keys() != patch['tensor_sha256'].keys():
        raise ValueError('Kuma checkpoint architecture differs')
    for name, part in patch['parts'].items():
        values = part['values']
        if 'axis' not in part:
            weights[name] = values
        else:
            weight = weights[name].clone()
            weight.index_copy_(part['axis'], part['indices'], values)
            weights[name] = weight
    for name, expected in patch['tensor_sha256'].items():
        if tensor_hash(weights[name]) != expected:
            raise ValueError(f'Unexpected rebuilt weight: {name}')
    checkpoint['metadata'] = patch['metadata']
    if output.exists():
        raise FileExistsError(output)
    temp = output.with_suffix('.tmp')
    try:
        torch.save(checkpoint, temp)
        temp.replace(output)
    finally:
        temp.unlink(missing_ok=True)
    return {'base_sha256': patch['base_sha256'], 'active_source_sha256': patch['active_source_sha256'],
            'reconstructed_sha256': file_hash(output), 'verified_tensors': len(weights),
            'changed_tensors': len(patch['parts'])}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('base', type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--pack-from', type=Path)
    mode.add_argument('--patch', type=Path)
    parser.add_argument('--patch-sha256')
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    torch.set_num_threads(2)
    if args.pack_from:
        patch = pack(args.base, args.pack_from, args.output)
        print(len(patch['parts']), args.output.stat().st_size, file_hash(args.output))
    elif args.patch_sha256:
        print(rebuild(args.base, args.patch, args.output, expected_patch_sha256=args.patch_sha256))
    else:
        parser.error('--patch-sha256 is required with --patch')


if __name__ == '__main__':
    main()
