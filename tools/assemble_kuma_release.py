"""Save the retained clauses and quantities in the same research model."""

import argparse
import json
from pathlib import Path

import torch

from kuma_native.gps_contract import gps_document_sha256, read_gps_export
from kuma_native.gps_draft import load_gps_draft
from kuma_native.gps_ppu_draft import draft_gps_ppu
from kuma_native.long_training import file_hash
from kuma_native.unified import UnifiedKuma
from tools.build_kuma_unified import save_checkpoint
from tools.kuma_technical_draft import clauses, unified_draft
from tools.train_kuma_unified import draft_check
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read, run as validate


def check_bound_journey(runtime, previous):
    source = previous / 'gps-et-13-secoes'
    path = source / 'et-aprovada-ficticia.json'
    export = read_gps_export(path)
    revision = {'expected_id': export['id'], 'expected_updated_at': export['updated_at'],
                'expected_document_sha256': gps_document_sha256(export)}
    document, snapshot, evidence = load_gps_draft(path, **revision)
    tasks, issues = clauses(document)
    answers = unified_draft(runtime, tasks)
    reference = read(source / 'minuta-relatorio.json')['result']['items']

    def texts(rows):
        return {(row['item'], part['group']): (part['technical_valid'], part['text'])
                for row in rows for part in row['parts']}

    ppu = draft_gps_ppu(export, et_version={**revision, 'source': str(path)},
                        ppu_id='ppu-ficticia-kuma-unificada', ppu_updated_at=export['updated_at'])
    count = len(ppu['document']['content']['ppu_items'])
    return {'same': texts(answers) == texts(reference.values()) and count == 2,
            'clauses': sum(part['technical_valid'] for row in answers for part in row['parts']), 'ppu_rows': count,
            'pending': issues, 'snapshot': snapshot, 'evidence': evidence, 'answers': answers, 'ppu': ppu}


def assemble(training_report, previous, draft_profile, output):
    training = read(training_report)
    if training['status'] != 'complete' or not training['quantities']['same']:
        raise ValueError('A completed, verified quantity transplant is required')
    artifact = training['artifact']
    source = Path(artifact['checkpoint'])
    if file_hash(source) != artifact['sha256']:
        raise ValueError('The completed training artifact changed')
    output.mkdir(parents=True, exist_ok=False)
    runtime = UnifiedKuma(source)
    draft = draft_check(runtime, previous, draft_profile)
    draft['journey'] = check_bound_journey(runtime, previous)
    draft['same'] = draft['same'] and draft['journey']['same']
    write_report(output / 'minutas.json', draft)
    if not draft['same']:
        raise ValueError('Technical draft retention failed')
    print('Technical draft retained', draft['valid_clauses'], flush=True)
    runtime.metadata['assembled_from'] = artifact['sha256']
    target = output / 'kuma-unificada-500m-v2.pt'
    release = save_checkpoint(runtime.model, target, runtime.metadata)
    del runtime
    retention = validate(target, previous, output / 'retencao.json')
    if not retention['retention_gate']:
        raise ValueError('Final checkpoint retention failed')
    write_report(output / 'manifesto.json', release)
    return release


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('training_report', 'previous', 'draft_profile', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    torch.set_num_threads(3)
    print(json.dumps(assemble(**vars(args)), indent=2))


if __name__ == '__main__':
    main()
