"""Measure the native conversation on pinned, fictional GPS snapshots."""
import argparse
import json
from pathlib import Path
import time

import torch

from kuma_native.contract_conversation import review_response
from kuma_native.contract_intent import explicit_contract_route
from kuma_native.document_evidence import DocumentReview
from kuma_native.gps_contract import bind_gps_contract
from kuma_native.long_training import file_hash
from tools.kuma_contract_chat import open_profile
from tools.train_procedure_staircase import write_report


def outcome(answer, expected, source):
    if answer['status'] != 'answered':
        return 'verified' if 'review' in expected and expected['review'] == answer.get('reason') else 'review'
    references = {row['ref'] for row in answer.get('evidence', {}).values()}
    scoped = all(row['source'] == source for row in answer.get('evidence', {}).values())
    if (answer.get('route') == expected.get('route') and scoped
            and references == set(expected.get('references', ()))
            and all(text in answer['answer'] for text in expected.get('contains', ()))):
        return 'verified'
    return 'unsupported'


def evaluate(chat, suite, *, on_case=None):
    result = {}
    for contract in suite['contracts']:
        identifier, stamp, source = (contract[key] for key in ('key', 'updated_at', 'source'))
        chat.last_item = None
        try:
            chat.parts, snapshot = bind_gps_contract(
                contract['payload'], expected_id=contract['expected_id'],
                expected_updated_at=stamp, source=source,
            )
            chat.document_review = None
        except DocumentReview as error:
            chat.document_review = str(error)
            snapshot = None
        for turn in contract['turns']:
            case = f"{identifier}/{turn['id']}"
            if case in result:
                raise ValueError(f'Duplicate case: {case}')
            started = time.monotonic()
            answer = (review_response(chat.document_review) if chat.document_review
                      else chat.answer(turn['question']))
            seconds = time.monotonic() - started
            scored = {'question': turn['question'], 'expected': turn['expected'], 'response': answer,
                      'seconds': round(seconds, 3), 'outcome': outcome(answer, turn['expected'], source)}
            if snapshot is not None:
                scored['document'] = snapshot
            result[case] = scored
            if on_case is not None:
                on_case(case, scored)
    return result


def run(args):
    suite = json.loads(args.suite.read_bytes())
    chat, profile = open_profile(args.profile)
    if args.explicit_intent:
        chat.intent_resolver = explicit_contract_route
    report = {'scope': suite['scope'], 'cases': {}, 'suite_sha256': file_hash(args.suite),
              'base_sha256': profile['artifacts']['parent']['sha256'],
              'profile_sha256': file_hash(args.profile), 'explicit_intent': args.explicit_intent}

    def record(key, row):
        report['cases'][key] = row
        write_report(args.output, report)
        print(key, row['outcome'], row['response'].get('route'), flush=True)

    evaluate(chat, suite, on_case=record)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('profile', 'suite', 'output'):
        parser.add_argument(arg, type=Path)
    parser.add_argument('--threads', type=int, default=2)
    parser.add_argument('--explicit-intent', action='store_true')
    args = parser.parse_args()
    if args.threads < 1:
        parser.error('Choose a positive thread count')
    torch.set_num_threads(args.threads)
    run(args)
