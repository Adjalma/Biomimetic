"""Check literal before-and-after comparisons of two approved fictional ET exports."""

from argparse import ArgumentParser
from collections import defaultdict
from copy import deepcopy
from pathlib import Path
import re

from kuma_native.contract_conversation import review_response
from kuma_native.document_evidence import DocumentReview
from kuma_native.gps_contract import gps_document_sha256, gps_sections, select_gps_snapshot
from kuma_native.gps_et_section_question import answer_et_section
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_et_sections import replication_fixture


ROUTE = 'ET-revision-comparison'
SECTION = re.compile(r'(?:1[0-3]|[1-9])(?:\.[0-9]+)*')


def verified_revisions(before, after, before_hash, after_hash):
    revisions = {}
    for side, (document, source, identity), digest in (
        ('before', before, before_hash), ('after', after, after_hash),
    ):
        if not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest):
            raise DocumentReview('gps_invalid_request')
        verified, snapshot = select_gps_snapshot(document, source=source, expected_document_sha256=digest, **identity)
        if verified['document_type'] not in ('ET', 'especificacao_tecnica'):
            raise DocumentReview('gps_invalid_document')
        sections = {ref for ref, _ in gps_sections(verified['content'])}
        revisions[side] = (verified, snapshot, sections)
    if revisions['before'][1]['id'] != revisions['after'][1]['id']:
        raise DocumentReview('gps_revision_document_mismatch')
    return revisions


def clause_delta(revisions, section):
    excerpts = {}
    for side, (document, snapshot, sections) in revisions.items():
        if section not in sections:
            continue
        result = answer_et_section(document, snapshot['source'], f'Mostre a seção {section} da ET.',
                                   selected_subsection=section)
        if result['status'] != 'answered':
            raise DocumentReview(result['reason'])
        excerpts[side] = result['evidence'][section]
    if not excerpts:
        raise DocumentReview('evidence_missing')

    if 'before' not in excerpts:
        kind = 'added'
        answer = f'A seção {section} aparece apenas na segunda revisão. Depois: “{excerpts["after"]["quote"]}”'
    elif 'after' not in excerpts:
        kind = 'removed'
        answer = f'A seção {section} aparece apenas na primeira revisão. Antes: “{excerpts["before"]["quote"]}”'
    else:
        old, new = (excerpts[side]['quote'] for side in ('before', 'after'))
        if old == new:
            kind = 'unchanged'
            answer = f'O trecho da seção {section} é igual nas duas revisões. “{old}”'
        else:
            kind = 'modified'
            answer = f'O trecho da seção {section} mudou. Antes: “{old}” Depois: “{new}”'
    return {'status': 'answered', 'route': ROUTE, 'change': kind, 'section': section, 'answer': answer,
            'documents': {side: snapshot for side, (_, snapshot, _) in revisions.items()}, 'evidence': excerpts}


def compare(before, after, section, *, before_hash, after_hash):
    """Compare a numbered section from explicitly ordered snapshots of the same ET."""
    if not isinstance(section, str) or not SECTION.fullmatch(section):
        return review_response('gps_invalid_request', route=ROUTE)
    try:
        return clause_delta(verified_revisions(before, after, before_hash, after_hash), section)
    except DocumentReview as error:
        return review_response(str(error), route=ROUTE)


def reconcile_moved_sections(revisions, changes):
    unmatched = {'before': defaultdict(list), 'after': defaultdict(list)}
    for row in changes:
        if row['change'] in ('removed', 'added'):
            side, = row['evidence']
            unmatched[side][row['evidence'][side]['quote']].append(row)
    before, after = (unmatched[side] for side in ('before', 'after'))
    moved, ambiguous, consumed = [], [], set()
    for quote, removed in before.items():
        added = after.get(quote)
        if not added:
            continue
        # Include appearances in unchanged and unresolved sections when testing uniqueness.
        occurrences = {
            side: [ref for ref, row in gps_sections(document['content'])
                   if isinstance(row.get('content'), str) and quote in row['content'].replace('\r\n', '\n')]
            for side, (document, _, _) in revisions.items()
        }
        if any(len(refs) != 1 for refs in occurrences.values()):
            ambiguous.append(occurrences)
            continue
        previous, following = removed[0], added[0]
        old_ref, new_ref = previous['section'], following['section']
        consumed.update((old_ref, new_ref))
        moved.append({'before_section': old_ref, 'after_section': new_ref,
                      'answer': f'O mesmo trecho aparece na seção {old_ref} da primeira revisão e '
                                f'na seção {new_ref} da segunda. “{quote}”',
                      'evidence': {**previous['evidence'], **following['evidence']}})
    return [row for row in changes if row['section'] not in consumed], moved, ambiguous


def compare_document(before, after, *, before_hash, after_hash, match_renumbered=False):
    """Compare every numbered clause in the pair of verified snapshots."""
    try:
        revisions = verified_revisions(before, after, before_hash, after_hash)
    except DocumentReview as error:
        return review_response(str(error), route=ROUTE)
    refs = set.union(*(sections for _, _, sections in revisions.values()))
    if not refs:
        return review_response('evidence_missing', route=ROUTE)
    changes, pending = [], []
    counts = dict.fromkeys(('modified', 'added', 'removed', 'unchanged', 'review'), 0)
    for ref in sorted(refs, key=lambda value: (tuple(int(part) for part in value.split('.')), value)):
        try:
            if not SECTION.fullmatch(ref):
                raise DocumentReview('unsupported_section_number')
            delta = clause_delta(revisions, ref)
        except DocumentReview as error:
            counts['review'] += 1
            pending.append({'section': ref, 'reason': str(error)})
            continue
        kind = delta['change']
        counts[kind] += 1
        if kind != 'unchanged':
            changes.append({key: delta[key] for key in ('section', 'change', 'answer', 'evidence')})
    answer = (f'Comparei {len(refs)} seções. Alteradas: {counts["modified"]}. Adicionadas: {counts["added"]}. '
              f'Removidas: {counts["removed"]}. Iguais: {counts["unchanged"]}. Para revisão: {counts["review"]}.')
    summary = {'status': 'partial' if pending else 'answered', 'route': ROUTE, 'answer': answer, 'counts': counts,
               'documents': {side: snapshot for side, (_, snapshot, _) in revisions.items()},
               'changes': changes, 'pending': pending}
    if match_renumbered:
        remaining, moved, ambiguous = reconcile_moved_sections(revisions, changes)
        summary.update(changes=remaining, renumbered=moved, ambiguous_renumbering=ambiguous)
        summary['answer'] = (f'Comparei {len(refs)} seções. Alteradas: {counts["modified"]}. '
                             f'Adicionadas: {counts["added"] - len(moved)}. Removidas: {counts["removed"] - len(moved)}. '
                             f'Iguais: {counts["unchanged"]}. Renumerações: {len(moved)}. Para revisão: {counts["review"]}.')
        counts['renumbered'] = len(moved)
        counts['added'] -= len(moved)
        counts['removed'] -= len(moved)
        if ambiguous:
            summary['status'] = 'partial'
    return summary


def run(profile, output):
    current = read(profile)
    older = replication_fixture()
    newer = deepcopy(older)
    newer['updated_at'] = '2026-12-13T17:00:00Z'
    old_rule = 'Entregar a tabela de matrizes em CSV com delimitador vírgula.'
    new_rule = 'Entregar a tabela de matrizes em CSV com delimitador ponto e vírgula.'
    older['content']['sections'].extend((
        {'number': '7.1', 'status': 'complete', 'content': old_rule},
        {'number': '7.2', 'status': 'complete', 'content': 'Entregar uma cópia para recepção.'},
    ))
    newer['content']['sections'].extend((
        {'number': '7.1', 'status': 'complete', 'content': new_rule},
        {'number': '7.1.1', 'status': 'complete', 'content': 'Entregar miniaturas em PNG.'},
        {'number': '7.3', 'status': 'complete', 'content': 'Emitir uma lista de verificação.'},
        {'number': '7.4', 'status': 'draft', 'content': 'Rascunho de embalagem ainda em discussão.'},
        {'number': '7.5', 'status': 'complete', 'content': 'Preço de referência: R$ 50.'},
    ))

    def compare_fixture(section, before=older, after=newer, after_hash=None, *, after_identity=None):
        older_id = {'expected_id': before['id'], 'expected_updated_at': before['updated_at']}
        newer_id = after_identity or {'expected_id': after['id'], 'expected_updated_at': after['updated_at']}
        return compare((before, 'et-versao-anterior.json', older_id), (after, 'et-versao-posterior.json', newer_id), section,
                       before_hash=gps_document_sha256(before), after_hash=after_hash or gps_document_sha256(after))

    other_et = {**newer, 'id': 'et-distinta'}
    ppu = {**newer, 'document_type': 'PPU'}
    changed_same_time = {**newer, 'updated_at': older['updated_at']}
    duplicate = deepcopy(newer)
    duplicate['content']['sections'].append({'number': '7.1', 'status': 'complete', 'content': old_rule})
    cases = {
        'modified': compare_fixture('7.1'), 'unchanged': compare_fixture('2'),
        'added': compare_fixture('7.3'), 'removed': compare_fixture('7.2'),
        'same_timestamp_verified': compare_fixture('7.1', after=changed_same_time),
        'stale_hash': compare_fixture('7.1', after=changed_same_time, after_hash=gps_document_sha256(older)),
        'stale_date': compare_fixture('7.1', after_identity={'expected_id': newer['id'], 'expected_updated_at': older['updated_at']}),
        'other_et': compare_fixture('7.1', after=other_et), 'wrong_document_type': compare_fixture('7.1', after=ppu),
        'draft_section': compare_fixture('7.4'), 'draft_document': compare_fixture('7.1', after={**newer, 'status': 'draft'}),
        'commercial_section': compare_fixture('7.5'), 'duplicated_section': compare_fixture('7.1', after=duplicate),
        'absent_in_both': compare_fixture('7.6'), 'invalid_section': compare_fixture('7.*'),
    }
    checks = {}
    for name, expected, sides in (
        ('modified', 'modified', {'before', 'after'}), ('unchanged', 'unchanged', {'before', 'after'}),
        ('added', 'added', {'after'}), ('removed', 'removed', {'before'}),
        ('same_timestamp_verified', 'modified', {'before', 'after'}),
    ):
        row = cases[name]
        checks[name] = row.get('change') == expected and set(row.get('evidence', {})) == sides and all(
            span['ref'] == row['section'] and span['source'] == row['documents'][side]['source']
            and span['quote'] in row['answer'] for side, span in row.get('evidence', {}).items()
        )
    checks['modified'] &= [span['quote'] for span in cases['modified']['evidence'].values()] == [old_rule, new_rule]
    reasons = {
        'stale_hash': 'gps_snapshot_mismatch', 'stale_date': 'gps_snapshot_mismatch', 'other_et': 'gps_revision_document_mismatch',
        'wrong_document_type': 'gps_invalid_document', 'draft_section': 'evidence_missing',
        'draft_document': 'gps_document_unapproved', 'commercial_section': 'evidence_missing',
        'duplicated_section': 'gps_conflicting_section', 'absent_in_both': 'evidence_missing', 'invalid_section': 'gps_invalid_request',
    }
    checks.update({name: cases[name].get('reason') == expected and 'evidence' not in cases[name]
                   for name, expected in reasons.items()})
    passed = sum(checks.values())
    write_report(output, {'checkpoint_sha256': current['checkpoint_sha256'], 'complete': all(checks.values()),
                          'fictional': True, 'promoted': False, 'passed': passed, 'checks': checks, 'cases': cases})
    print(f'ET revision comparisons: {passed}/{len(checks)}', flush=True)
    return all(checks.values())


def run_document(profile, output):
    current = read(profile)
    older = replication_fixture()
    newer = deepcopy(older)
    old_text = 'Entregar planilha com a posição original das matrizes.'
    new_text = 'Entregar planilha com a posição validada das matrizes.'
    older['content']['sections'].extend((
        {'number': '7.2', 'status': 'complete', 'content': old_text},
        {'number': '7.2.1', 'status': 'complete', 'content': 'Anexar lista numerada de caixas.'},
        {'number': '7.10', 'status': 'complete', 'content': 'Entregar comprovante de recebimento.'},
        {'number': '7.11', 'status': 'complete', 'content': 'Entregar um índice técnico.'},
    ))
    newer['content']['sections'].extend((
        {'number': '7.2', 'status': 'complete', 'content': new_text},
        {'number': '7.3', 'status': 'complete', 'content': 'Anexar matriz de rastreabilidade.'},
        {'number': '7.10', 'status': 'draft', 'content': 'Comprovante de recebimento em revisão.'},
        {'number': '7.11', 'status': 'complete', 'content': 'Entregar um índice técnico.'},
        {'number': '7.11', 'status': 'complete', 'content': 'Entregar dois índices técnicos.'},
        {'number': '14', 'status': 'complete', 'content': 'Anexar dados completos da auditoria.'},
    ))

    def fixture(before, after, *, after_hash=None):
        return compare_document(
            (before, 'et-anterior.json', {'expected_id': before['id'], 'expected_updated_at': before['updated_at']}),
            (after, 'et-posterior.json', {'expected_id': after['id'], 'expected_updated_at': after['updated_at']}),
            before_hash=gps_document_sha256(before), after_hash=after_hash or gps_document_sha256(after),
        )

    mixed = fixture(older, newer)
    same = fixture(older, older)
    stale = fixture(older, newer, after_hash=gps_document_sha256(older))
    other = fixture(older, {**newer, 'id': 'et-fora-do-par'})
    reverse = fixture(newer, older)
    changed = mixed['changes']
    pending = mixed['pending']
    checks = {
        'mixed_counts': mixed['status'] == 'partial'
        and mixed['counts'] == {'modified': 1, 'added': 1, 'removed': 1, 'unchanged': 13, 'review': 3},
        'natural_summary': all(text in mixed['answer'] for text in ('19 seções', 'Alteradas: 1', 'Para revisão: 3')),
        'numeric_order': [row['section'] for row in changed] == ['7.2', '7.2.1', '7.3'],
        'exact_quote': [row['quote'] for row in changed[0]['evidence'].values()] == [old_text, new_text],
        'side_and_reference': all(span['source'] == mixed['documents'][side]['source'] and span['ref'] == row['section']
                                  for row in changed for side, span in row['evidence'].items()),
        'pending_not_removed_or_added': pending == [
            {'section': '7.10', 'reason': 'evidence_missing'}, {'section': '7.11', 'reason': 'gps_conflicting_section'},
            {'section': '14', 'reason': 'unsupported_section_number'},
        ],
        'same_date_two_snapshots': mixed['documents']['before']['updated_at'] == mixed['documents']['after']['updated_at']
        and mixed['documents']['before']['document_sha256'] != mixed['documents']['after']['document_sha256'],
        'same_snapshot': same['status'] == 'answered' and same['counts']['unchanged'] == 17 and not same['changes'],
        'stale_snapshot': stale.get('reason') == 'gps_snapshot_mismatch' and 'changes' not in stale,
        'different_document': other.get('reason') == 'gps_revision_document_mismatch' and 'changes' not in other,
        'explicit_order': [(row['section'], row['change']) for row in reverse['changes']]
        == [('7.2', 'modified'), ('7.2.1', 'added'), ('7.3', 'removed')],
    }
    passed = sum(checks.values())
    write_report(output, {'checkpoint_sha256': current['checkpoint_sha256'], 'complete': all(checks.values()),
                          'fictional': True, 'promoted': False, 'passed': passed, 'checks': checks,
                          'cases': {'mixed': mixed, 'same': same, 'stale': stale, 'other': other, 'reverse': reverse}})
    print(f'ET full document comparison: {passed}/{len(checks)}', flush=True)
    return all(checks.values())


def run_renumbering(profile, output):
    current = read(profile)
    older = replication_fixture()
    newer = deepcopy(older)
    newer['updated_at'] = '2026-12-13T17:00:00Z'
    moved_text = 'Anexar um inventário autenticado de todas as matrizes de teste.'
    repeated = 'Encaminhar os comprovantes ao gestor documental.'
    stock = 'Registrar os lotes com identificação individual.'
    sentences = (
        (older, '7.2', moved_text, 'complete'), (newer, '7.4', moved_text, 'complete'),
        (older, '7.3', repeated, 'complete'), (newer, '7.5', repeated, 'complete'),
        (older, '12.1', repeated, 'complete'), (newer, '12.1', repeated, 'complete'),
        (older, '7.6', 'Enviar o catálogo a cada 20 dias úteis.', 'complete'),
        (newer, '7.7', 'Enviar o catálogo a cada 30 dias úteis.', 'complete'),
        (older, '7.8', stock, 'complete'), (newer, '7.9', stock, 'draft'),
    )
    for document, section, content, status in sentences:
        document['content']['sections'].append({'number': section, 'status': status, 'content': content})

    def fixture(before, after, *, renumbering=True, after_hash=None):
        return compare_document(
            (before, 'et-anterior.json', {'expected_id': before['id'], 'expected_updated_at': before['updated_at']}),
            (after, 'et-posterior.json', {'expected_id': after['id'], 'expected_updated_at': after['updated_at']}),
            before_hash=gps_document_sha256(before), after_hash=after_hash or gps_document_sha256(after),
            match_renumbered=renumbering,
        )

    previous = fixture(older, newer, renumbering=False)
    result = fixture(older, newer)
    reverse = fixture(newer, older)
    stale = fixture(older, newer, after_hash=gps_document_sha256(older))
    moves = result['renumbered']
    remaining = {row['section']: row['change'] for row in result['changes']}
    checks = {
        'one_unique_move': [(row['before_section'], row['after_section']) for row in moves] == [('7.2', '7.4')],
        'literal_dual_evidence': [(span['ref'], span['source'], span['quote']) for span in moves[0]['evidence'].values()]
        == [('7.2', 'et-anterior.json', moved_text), ('7.4', 'et-posterior.json', moved_text)],
        'reconciles_counts': result['counts']['renumbered'] == 1
        and all(result['counts'][key] + 1 == previous['counts'][key] for key in ('added', 'removed')),
        'duplicate_unresolved': result['ambiguous_renumbering'] == [{'before': ['7.3', '12.1'], 'after': ['7.5', '12.1']}]
        and result['status'] == 'partial' and remaining['7.3'] == 'removed' and remaining['7.5'] == 'added',
        'near_match_kept_as_two_events': remaining['7.6'] == 'removed' and remaining['7.7'] == 'added',
        'draft_unresolved': result['pending'] == [{'section': '7.9', 'reason': 'evidence_missing'}]
        and remaining['7.8'] == 'removed',
        'same_number_retention': result['counts']['unchanged'] == previous['counts']['unchanged'] == 14,
        'explicit_order': [(row['before_section'], row['after_section']) for row in reverse['renumbered']] == [('7.4', '7.2')],
        'stale_snapshot': stale.get('reason') == 'gps_snapshot_mismatch' and 'renumbered' not in stale,
    }
    passed = sum(checks.values())
    write_report(output, {'checkpoint_sha256': current['checkpoint_sha256'], 'complete': all(checks.values()),
                          'fictional': True, 'promoted': False, 'passed': passed, 'checks': checks,
                          'cases': {'previous': previous, 'renumbering': result, 'reverse': reverse, 'stale': stale}})
    print(f'ET renumbering comparison: {passed}/{len(checks)}', flush=True)
    return all(checks.values())


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'output'):
        parser.add_argument(name, type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--whole-document', dest='verify', action='store_const', const=run_document)
    modes.add_argument('--renumbering', dest='verify', action='store_const', const=run_renumbering)
    parser.set_defaults(verify=run)
    args = parser.parse_args()
    if not args.verify(args.profile, args.output):
        raise SystemExit(1)
