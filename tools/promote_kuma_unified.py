"""Register one verified research checkpoint as the active Kuma."""

import argparse
from hashlib import file_digest
import json
from pathlib import Path

import torch

from kuma_native.long_training import file_hash
from tools.train_procedure_staircase import write_report


def promote(active, checkpoint, training_report, retention_report, draft_report):
    previous = json.loads(active.read_bytes())
    attachment = json.loads(training_report.read_bytes())
    retention = json.loads(retention_report.read_bytes())
    draft = json.loads(draft_report.read_bytes())
    digest = file_hash(checkpoint)
    if (attachment['status'] != 'complete' or not attachment['quantities']['same']
            or not draft['same'] or not retention['retention_gate'] or retention['sha256'] != digest):
        raise ValueError('The release requires completed training, quantity, draft and retention checks')
    payload = torch.load(checkpoint, weights_only=True, map_location='cpu', mmap=True)
    meta = payload['metadata']
    parents = {previous['checkpoint_sha256'], attachment['artifact']['sha256']}
    if (meta.get('unified_format') != 1 or not meta.get('quantities') or not meta.get('technical_draft')
            or meta.get('assembled_from') not in parents):
        raise ValueError('The candidate is missing competencies or uses an unverified parent')
    if 'continued' in meta['bands'] and not attachment['selection'].get('promoted_band'):
        raise ValueError('The trained band has not demonstrated a retained gain')
    with Path(previous['kaggle_original']).open('rb') as stream:
        if file_digest(stream, 'sha256').hexdigest() != previous['kaggle_original_sha256']:
            raise ValueError('Kaggle original checksum differs')
    backup = active.parent / 'kuma-unificada' / f"manifesto-{previous['version']}.json"
    if not backup.exists():
        write_report(backup, previous)
        backup.chmod(0o400)
    next_settings = {**previous, 'version': '500m-v2', 'checkpoint': checkpoint.name,
                     'checkpoint_sha256': digest, 'bytes': checkpoint.stat().st_size,
                     'local_path': str(checkpoint.resolve()), 'retention_report': str(retention_report.resolve()),
                     'training_report': str(training_report.resolve()), 'draft_report': str(draft_report.resolve()),
                     'previous_active_manifest': str(backup), 'production_ready': False}
    write_report(active, next_settings)
    return next_settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('active', 'checkpoint', 'training_report', 'retention_report', 'draft_report'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    print(json.dumps(promote(**vars(args)), indent=2))


if __name__ == '__main__':
    main()
