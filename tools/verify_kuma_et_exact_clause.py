"""Replay exact ET clause requests against a fictional document with close distractors."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

from kuma_native.contract_intent import explicit_gps_contract_route
from kuma_native.gps_contract import gps_document_sha256
from kuma_native.gps_pilot import GpsPilot
from kuma_native.unified import UnifiedKuma
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_et_sections import replication_fixture


CONSTRAINTS = (
    ('3.4', 'complete', 'Norma MT-22, revisão 8. Considerar o procedimento MT-220 de apoio.'),
    ('3.4.1', 'complete', 'Norma MT-22, revisão 9.'),
    ('3.4.2', 'draft', 'Norma MT-22, revisão 10.'),
    ('3.5', 'complete', 'Norma MT-220, revisão 12.'),
    ('3.6.1', 'complete', 'Norma MT-25, revisão 4.'),
    ('4.4', 'complete', 'Estojo de guarda é o recipiente externo usado para transporte.'),
    ('4.4.1', 'complete', 'Estojo de guarda é a caixa de retenção interna própria do laboratório.'),
    ('7.1', 'complete', 'Entregar o catálogo principal em PDF/A com índice pesquisável.'),
    ('7.1.1', 'complete', 'Entregar as imagens auxiliares em TIFF sem compactação.'),
    ('7.1.2', 'draft', 'Entregar as imagens auxiliares em JPEG.'),
    ('7.2.1', 'complete', 'A cópia de consulta deve manter os identificadores do catálogo.'),
)


def run(profile, output):
    settings = read(profile)
    document = replication_fixture()
    document['content']['sections'].extend({'number': ref, 'status': status, 'content': content}
                                           for ref, status, content in CONSTRAINTS)
    source = document['id'] + '.json'
    runtime = UnifiedKuma.from_profile(profile, settings)
    conversation = runtime.open_chat(evidence_parts=({}, {}, []))
    conversation.intent_resolver = explicit_gps_contract_route

    def ask(question, *, doc=document, followup=None):
        return GpsPilot(conversation, lambda _: (doc, source)).answer(
            doc['id'], doc['updated_at'], question, followup=followup,
            expected_document_sha256=gps_document_sha256(doc),
        )

    cases = (
        ('plain_exact', 'Mostre a seção 7.1 da ET.', {'7.1'}, None),
        ('plain_nested', 'Mostre a seção 7.1.1 da ET.', {'7.1.1'}, None),
        ('plain_missing_with_descendant', 'Mostre a seção 7.2 da ET.', set(), 'evidence_missing'),
        ('plain_parent', 'Quais são os requisitos técnicos desta ET?', {'7', '7.1', '7.1.1', '7.2.1'}, None),
        ('reference_exact', 'Qual revisão da norma MT-22 está indicada na seção 3.4?', {'3.4'}, None),
        ('reference_nested', 'Qual revisão da norma MT-22 está indicada na seção 3.4.1?', {'3.4.1'}, None),
        ('reference_sibling', 'Qual revisão da norma MT-220 está indicada na seção 3.5?', {'3.5'}, None),
        ('reference_absent', 'Qual revisão da norma MT-220 está indicada na seção 3.4?', set(), 'evidence_missing'),
        ('reference_missing_with_descendant', 'Qual revisão da norma MT-25 está indicada na seção 3.6?', set(), 'evidence_missing'),
        ('reference_draft', 'Qual revisão da norma MT-22 está indicada na seção 3.4.2?', set(), 'evidence_missing'),
        ('definition_exact', 'O que significa estojo de guarda na seção 4.4?', {'4.4'}, None),
        ('definition_nested', 'O que significa estojo de guarda na seção 4.4.1?', {'4.4.1'}, None),
        ('actual_approval', 'A fiscalização já aprovou a regra da seção 7.1 na prática?', set(), 'execution_evidence_required'),
        ('external_version', 'Qual é a revisão vigente no catálogo da norma MT-22 na seção 3.4?', set(), 'uncertain_question'),
        ('two_sections', 'Mostre a seção 7.1 e a seção 7.1.1 da ET.', set(), 'ambiguous_question_scope'),
    )
    texts = {row['number']: row['content'] for row in document['content']['sections']}
    checks = {}
    for name, question, refs, reason in cases:
        result = ask(question)
        evidence = result.get('evidence', {})
        if refs:
            exact = (result['status'] == 'answered' and set(evidence) == refs
                     and all(span['source'] == source and span['quote'] in texts[ref] for ref, span in evidence.items()))
        else:
            exact = result.get('reason') == reason and not evidence
        checks[name] = {'pass': exact, 'expected_refs': sorted(refs), 'expected_reason': reason, 'result': result}

    ambiguous = ask('Qual revisão da norma MT-22 está indicada na ET?')
    followup = ambiguous.get('followup')
    selected = ask('3.4', followup=followup)
    changed = deepcopy(document)
    changed['content']['sections'][13]['content'] = 'Norma MT-22, revisão 18.'
    stale = ask('3.4', doc=changed, followup=followup)
    checks.update({
        'unscoped_conflict': {'pass': ambiguous.get('reason') == 'gps_et_reference_revision_ambiguous'
                              and {span['ref'] for span in ambiguous.get('conflicting_references', [])} == {'3', '3.4', '3.4.1'},
                              'result': ambiguous},
        'followup_exact': {'pass': set(selected.get('evidence', {})) == {'3.4'}, 'result': selected},
        'followup_stale': {'pass': stale.get('reason') == 'gps_snapshot_mismatch', 'result': stale},
    })
    passed = sum(row['pass'] for row in checks.values())
    report = {'checkpoint_sha256': settings['checkpoint_sha256'], 'complete': True,
              'passed': passed, 'total': len(checks), 'checks': checks, 'fictional': True}
    write_report(output, report)
    print(f'{passed}/{len(checks)} exact ET clause checks', flush=True)
    for name, row in checks.items():
        if not row['pass']:
            print(name, row['result'].get('reason'), sorted(row['result'].get('evidence', {})), flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))
