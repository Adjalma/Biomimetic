"""Verify the installed quantity adapters against the archived training artifacts."""

from argparse import ArgumentParser
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


def run(profile, archive, experiment, output):
    active, archived, observed = map(read, (profile, archive, experiment))
    checkpoint = profile.parent / active['local_path']
    digest = active['checkpoint_sha256']
    if (file_hash(checkpoint) != digest or observed['checkpoint_sha256'] != digest
            or not observed['complete'] or not observed['fictional'] or observed['promoted']):
        raise ValueError('Expected the active checkpoint and its archived drafting evaluation')
    metadata = torch.load(checkpoint, mmap=True, weights_only=True, map_location='cpu')['metadata']
    quantities = metadata['quantities']['stages']
    verified = {}
    for name, installed in quantities.items():
        source = archived['checkpoints'][name]
        path = archive.parent / source['path']
        if file_hash(path) != source['sha256']:
            raise ValueError(f'Archived adapter changed: {name}')
        original = torch.load(path, mmap=True, weights_only=True, map_location='cpu')
        tensors = installed['state']
        if (original['state'].keys() != tensors.keys() or original.keys() != installed.keys()
                or any(original[key] != installed[key] for key in original.keys() - {'state'})
                or any(not torch.equal(value, tensors[key]) for key, value in original['state'].items())):
            raise ValueError(f'Installed adapter differs from the archive: {name}')
        verified[name] = {'path': source['path'], 'sha256': source['sha256'], 'tensors_exact': len(tensors),
                          'inserted_width': installed['inserted_width'],
                          'projection_parameters': sum(value.numel() for key, value in tensors.items()
                                                       if key.startswith('project_'))}
    recovered = {name: sorted(item for item, trial in attempts.items() if trial['exact'])
                 for name, attempts in observed['groups']['handoff']['attempts'].items()}
    if set(recovered) != set(verified) or recovered['reference'] or recovered['reptile-4'] or len(recovered['reptile-13']) != 2:
        raise ValueError('The archived handoff evaluation does not match the verified adapter sequence')
    report = {'complete': True, 'promoted': False, 'checkpoint_sha256': digest,
              'archive_sha256': file_hash(archive), 'experiment_sha256': file_hash(experiment),
              'verification_sha256': file_hash(Path(__file__)),
              'quantity_stages': verified, 'handoff_exact_by_stage': recovered,
              'interview_projection_role': metadata['learned_band']['role']}
    write_report(output, report)
    print({name: (row['tensors_exact'], row['projection_parameters']) for name, row in verified.items()}, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'archive', 'experiment', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))
