"""Replay the same question as an ET, its linked PPU and the read-only catalog change."""

from argparse import ArgumentParser
from pathlib import Path

from kuma_native.gps_contract import gps_document_sha256
from kuma_native.long_training import file_hash
from tools.benchmark_kuma_document_extraction import ITEM, SERVICES, fixture
from tools.kuma_gps_pilot import pair_quantity
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read
from tools.verify_kuma_mixed_session import revision


QUESTION = 'Quais os quantitativos do item 2.04 na ET e na PPU?'


def snapshots(count):
    initial_et, initial_ppu, original = fixture('linha', SERVICES[0])
    excerpt = original['scope_quote'].rsplit(' ', 1)[0] + f' {count}'
    initial_et['content']['sections'][5]['content'] = excerpt
    initial_ppu['content']['ppu_items'][0].update(estimatedQuantity=count, sourceSection6Excerpt=excerpt)
    initial_ppu['content']['sourceETRevision'] = revision(initial_et)
    return initial_et, initial_ppu


def run(profile, source, output):
    active, prior = map(read, (profile, source))
    if not prior['complete'] or prior['checkpoint_sha256'] != active['checkpoint_sha256']:
        raise ValueError('Expected the archived ET and PPU revision audit')
    exports = {}

    def publish(pair):
        exports.update((document['id'], document) for document in pair)

    def lookup(identifier):
        return exports[identifier], identifier + '.json'

    def ask(pair, question=QUESTION):
        et, ppu = pair
        return pair_quantity(lookup, {'kind': 'pair_quantity', 'et': revision(et), 'ppu': revision(ppu),
                                      'item': ITEM, 'question': question})

    pairs = [snapshots(count) for count in (8, 9, 12)]
    turns = []

    def record(name, result, *, quantity=None, reason=None, pair=None):
        if quantity is not None:
            status_ok = result['status'] == 'answered' and result.get('comparison') == 'matched_quantity'
            docs = result.get('documents', {})
            wanted = str(quantity)
            hashes = all(docs.get(role, {}).get('document_sha256') == gps_document_sha256(document)
                         for role, document in zip(('et', 'ppu'), pair, strict=True))
            evidence = all(result.get('evidence', {}).get(role, {}).get('quantity', {}).get('text') == wanted
                           for role in ('et', 'ppu'))
            passed = status_ok and evidence and hashes
        else:
            passed = result['status'] == 'review' and result.get('reason') == reason and 'evidence' not in result
        turns.append({'name': name, 'quantity': quantity, 'reason': reason, 'result': result, 'pass': passed})

    for index, (count, pair) in enumerate(zip((8, 9, 12), pairs, strict=True)):
        if index:
            last = pairs[index - 1]
            publish((pair[0],))
            record(f'old_et_pointer_{count}', ask(last), reason='gps_snapshot_mismatch')
            record(f'current_et_and_prior_ppu_{count}', ask((pair[0], last[1])), reason='gps_item_guidance_requires_review')
        publish(pair)
        record(f'current_pair_{count}', ask(pair), quantity=count, pair=pair)
        record(f'executed_{count}', ask(pair, 'Quantas turmas foram efetivamente executadas no item 2.04?'),
               reason='execution_evidence_required')
        if index:
            record(f'old_ppu_pointer_{count}', ask((pair[0], pairs[index - 1][1])), reason='gps_snapshot_mismatch')
    publish(pairs[0])
    record('archived_pair_explicitly_restored', ask(pairs[0]), quantity=8, pair=pairs[0])
    passed = sum(turn['pass'] for turn in turns)
    write_report(output, {'complete': True, 'fictional': True, 'promoted': False,
                          'checkpoint_sha256': active['checkpoint_sha256'], 'source_sha256': file_hash(source),
                          'question': QUESTION, 'timestamps_identical': len({d['updated_at'] for p in pairs for d in p}) == 1,
                          'passed': passed, 'total': len(turns), 'turns': turns})
    print(f'Revision sequence checks: {passed}/{len(turns)}', flush=True)
    for turn in turns:
        if not turn['pass']:
            print(turn['name'], turn['result'], flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('profile', 'source', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))
