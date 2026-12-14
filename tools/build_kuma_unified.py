"""Transplant the selected research competencies into one checkpoint."""

import argparse
import json
from pathlib import Path

import torch

from kuma_native.continuation import load_parent
from kuma_native.growth import parameter_count
from kuma_native.long_training import file_hash
from kuma_native.model import NativeLM
from tools.benchmark_quantity_curriculum import ACTION
from tools.kuma_contract_chat import open_profile


KAGGLE_PARENT = 'd54bb1fdd57ede80589b8c8a0843ec0496a5038ed209af17aefc8538b00bafca'
RECOVERY = 'a743fe282f935f6947af1b2558ea6be551e5cf9cb742d0a7ec4ce2e6ee2adc47'
WRITER = '8ccd4b07df4adda663581e2d0d56366cf63b9fed41e57256d12635812ee86335'
DELTAS = {
    'incorporated': '37272b252f740ea6547e4facf32844a2e94edbb0965bcaad148891d173b87a8e',
    'conflict': '8d40d64637347f636d31560367ac1b1544cab296b790b465d2a118d7b2180002',
}


def verified(path, expected):
    if file_hash(path) != expected:
        raise ValueError(f'Artifact checksum differs: {path}')
    return torch.load(path, weights_only=True, map_location='cpu')


@torch.no_grad()
def build(profile_path, expanded_path, adapter_path, writer_path, deltas, output):
    profile = json.loads(profile_path.read_bytes())
    # Reuse the established profile loader to verify the router and correction decisions.
    chat, _ = open_profile(profile_path)
    chat_state = {
        'selector': chat.selector.state_dict(),
        'clause_selector': chat.clause_selector.state_dict(),
        'clause_correction': chat.clause_correction.state_dict(),
        'clause_min_confidence': chat.clause_min_confidence,
        'retry_generation': chat.retry_generation,
    }
    del chat
    expanded_digest = file_hash(expanded_path)
    model, expansion = NativeLM.load(expanded_path)
    old_spec = profile['artifacts']['parent']
    old = load_parent(Path(old_spec['path']))
    recovery = verified(adapter_path, RECOVERY)
    writer = verified(writer_path, WRITER)
    if (expansion.get('base_sha256'), expansion.get('recovery_adapter_sha256'),
            writer.get('base_sha256'), writer.get('adapter_sha256')) != (
                old_spec['sha256'], RECOVERY, old_spec['sha256'], RECOVERY):
        raise ValueError('Expansion, inherited weights and writer have different lineage')
    if parameter_count(model) != 499_988_736 or parameter_count(old) != 198_597_888:
        raise ValueError('Unexpected backbone size')
    width = old.cfg.hidden
    adapter_roles = ('encoder', 'generator', 'location_generator', 'clause_generator')
    adapters = {}
    for name in adapter_roles:
        role = profile['artifacts'][name]
        saved = verified(Path(role['path']), role['sha256'])
        adapters[name] = {name: (pair['down.weight'], pair['up.weight'])
                          for name, pair in saved['weights'].items()}
    adapters['writer'] = {}
    model_state = model.state_dict()
    for name, tensor in old.state_dict().items():
        current = model_state[name]
        if name.endswith(('gate.weight', 'up.weight')):
            inherited = current[:width]
        elif name.endswith('down.weight'):
            inherited = current[:, :width]
            if torch.count_nonzero(current[:, width:]):
                raise ValueError(f'Expanded initialization has trained output columns: {name}')
        else:
            inherited = current
        projection = name.removesuffix('.weight')
        if projection in recovery['weights']:
            pair = recovery['weights'][projection]
            merged = tensor + pair['up.weight'] @ pair['down.weight']
            if not torch.equal(inherited, merged):
                raise ValueError(f'Rebuilt recovery projection differs: {name}')
            adapters['writer'][projection] = (inherited.clone(),)
            inherited.copy_(tensor)
        elif not torch.equal(tensor, inherited):
            raise ValueError(f'Inherited tensor differs: {name}')
    del old

    bands = {}
    index = len(model.blocks) - 1
    block = model.blocks[index]
    start = width
    for role, expected in DELTAS.items():
        saved = verified(deltas[role], expected)
        if (saved['parent_sha256'], saved['start'], saved['mode']) != (KAGGLE_PARENT, width, 'sequential'):
            raise ValueError(f'Unexpected training lineage for {role}')
        delta = saved['delta']
        if delta.shape != (model.cfg.width, 2048) or not torch.isfinite(delta).all():
            raise ValueError(f'Invalid delta for {role}')
        stop = start + delta.shape[1]
        if start != width:
            for key in ('gate', 'up'):
                matrix = getattr(block, key).weight
                matrix[start:stop].copy_(matrix[width:width + delta.shape[1]])
        block.down.weight[:, start:stop].copy_(delta)
        bands[role] = {index: (start, stop)}
        start = stop

    return save_checkpoint(model, output, {
        'unified_format': 1,
        'inherited_width': width,
        'adapters': adapters,
        'bands': bands,
        'writer_retry_routes': {role: role for role in DELTAS},
        'writer': writer,
        'chat': chat_state,
        'lineage': {
            'base_sha256': old_spec['sha256'], 'kaggle_parent_sha256': KAGGLE_PARENT,
            'local_reconstruction_sha256': expanded_digest,
            'recovery_sha256': RECOVERY, 'writer_sha256': WRITER, 'deltas_sha256': DELTAS,
            'conversation_artifacts': {role: data['sha256'] for role, data in profile['artifacts'].items()},
        },
    })


def save_checkpoint(model, path, metadata):
    if path.exists():
        raise FileExistsError(path)
    model.save(path, metadata)
    path.chmod(0o400)
    return {'checkpoint': str(path), 'sha256': file_hash(path), 'backbone_parameters': parameter_count(model)}


def quantity_weights(profile_path, metadata):
    profile = json.loads(profile_path.read_bytes())
    lineage = metadata['lineage']
    if (profile['base']['sha256'], profile['adapter']['sha256']) != (
        lineage['base_sha256'], lineage['recovery_sha256']
    ):
        raise ValueError('Quantity profile and model have different lineage')
    parent = profile['frozen_parent']
    fixed = verified(Path(parent['path']), parent['sha256'])
    if (fixed['base_sha256'], fixed['adapter_sha256']) != (lineage['base_sha256'], RECOVERY):
        raise ValueError('Unexpected frozen quantity writer lineage')
    stages = {}
    for stage in profile['stages']:
        payload = verified(Path(stage['path']), stage['sha256'])
        if (payload['base_sha256'], payload['adapter_sha256'], payload['parent_writer_sha256'],
                payload['route']) != (lineage['base_sha256'], RECOVERY, parent['sha256'], ACTION):
            raise ValueError(f"Unexpected quantity writer lineage: {stage['name']}")
        stages[stage['name']] = payload
    return {'fixed': fixed, 'stages': stages, 'action': ACTION,
            'profile_sha256': file_hash(profile_path)}


def draft_weights(profile_path, metadata):
    profile = json.loads(profile_path.read_bytes())
    artifacts = profile['artifacts']
    lineage = metadata['lineage']
    if (artifacts['parent']['sha256'], artifacts['reference_adapter']['sha256']) != (
        lineage['base_sha256'], lineage['recovery_sha256']
    ):
        raise ValueError('Draft profile and model have different lineage')
    source = artifacts['writer']
    return {'writer': verified(Path(source['path']), source['sha256']),
            'sha256': source['sha256'], 'name': profile['writer_name']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('profile', 'expanded', 'adapter', 'writer', 'incorporated', 'conflict', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    torch.set_num_threads(4)
    result = build(args.profile, args.expanded, args.adapter, args.writer,
                   {role: getattr(args, role) for role in DELTAS}, args.output)
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
