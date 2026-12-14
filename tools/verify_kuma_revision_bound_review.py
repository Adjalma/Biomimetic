"""Exercise a research-only memory of human reviews bound to exact ET/PPU revisions."""

from argparse import ArgumentParser
from copy import deepcopy
from pathlib import Path

from tools.benchmark_kuma_document_extraction import ITEM, SERVICES, fixture
from tools.kuma_gps_pilot import pair_quantity
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_mixed_session import revision


def scope(result):
    documents = result['documents']
    return (result['item'], *(documents[role][field] for role in ('et', 'ppu')
                               for field in ('id', 'updated_at', 'document_sha256')))


def decision(result, human_review):
    if human_review not in ('equivalent_text', 'different_service'):
        raise ValueError('Explicit human review required')
    if not any(row['code'] == 'ppu_description_mismatch' for row in result.get('findings', [])):
        raise ValueError('The selected item has no description review')
    return {'scope': scope(result), 'human_review': human_review}


def recall(result, notes):
    if 'documents' not in result or 'item' not in result:
        return result
    matched = [note for note in notes if note['scope'] == scope(result)]
    if not matched:
        return result
    selected = {note['human_review'] for note in matched}
    return {**result, 'description_review': next(iter(selected)) if len(selected) == 1 else 'conflicting_reviews'}


def comparison_cases():
    et, ppu, expected = fixture('negrito', SERVICES[0])
    row = ppu['content']['ppu_items'][0]
    row.update(description='Transcrever as atas do acervo', estimatedQuantity=int(expected['et_quantity']))
    documents = {d['id']: d for d in (et, ppu)}

    def lookup(identifier):
        return documents[identifier], identifier + '.json'

    def ask(*, source=et, plan=ppu, item=ITEM):
        return pair_quantity(lookup, {'kind': 'pair_quantity', 'et': revision(source),
                                      'ppu': revision(plan), 'item': item})

    original = ask()
    changed_ppu = deepcopy(ppu)
    changed_ppu['content']['ppu_items'][0]['description'] = 'Digitalizar os relatórios do acervo'
    documents[ppu['id']] = changed_ppu
    stale_ppu = ask()
    new_ppu = ask(plan=changed_ppu)
    documents[ppu['id']] = ppu
    changed_et = deepcopy(et)
    changed_et['content']['sections'][5]['content'] = changed_et['content']['sections'][5]['content'].replace(
        expected['service'], 'revisão de atas do acervo')
    documents[et['id']] = changed_et
    stale_et = ask()
    new_et = ask(source=changed_et)
    documents[et['id']] = et
    neighbor = ask(item='2.99')
    second_ppu = {**deepcopy(ppu), 'id': 'ppu-duplicada-com-outro-id'}
    documents[second_ppu['id']] = second_ppu
    other_pair = ask(plan=second_ppu)
    return original, {'stale_ppu': stale_ppu, 'new_ppu': new_ppu, 'stale_et': stale_et, 'new_et': new_et,
                      'neighbor': neighbor, 'other_pair': other_pair}


def run(profile, output):
    settings = read(profile)
    original, cases = comparison_cases()
    note = decision(original, 'equivalent_text')
    unlike = decision(original, 'different_service')
    same = recall(original, [note])
    conflicting = recall(original, [note, unlike])
    results = {'same': same, 'conflicting': conflicting, **{name: recall(result, [note]) for name, result in cases.items()}}
    checks = {'same': same.get('description_review') == 'equivalent_text' and same['status'] == 'review',
              'conflicting': conflicting.get('description_review') == 'conflicting_reviews',
              'stale_ppu': results['stale_ppu'].get('reason') == 'gps_snapshot_mismatch',
              'stale_et': results['stale_et'].get('reason') == 'gps_snapshot_mismatch',
              'neighbor': results['neighbor'].get('reason') == 'item_not_found'}
    checks.update({name: results[name]['status'] == 'review' and 'description_review' not in results[name]
                   for name in ('new_ppu', 'new_et', 'other_pair')})
    report = {'checkpoint_sha256': settings['checkpoint_sha256'], 'complete': all(checks.values()),
              'passed': sum(checks.values()), 'scope': 'Research-only annotation over real pilot responses; no workflow mutation.',
              'promoted': False, 'checks': checks, 'results': results}
    write_report(output, report)
    print(f"Revision-bound review: {report['passed']}/{len(checks)}", flush=True)
    return report['complete']


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('profile', type=Path)
    parser.add_argument('output', type=Path)
    if not run(**vars(parser.parse_args())):
        raise SystemExit(1)
