"""Check archived rejected drafts against the generator's stopping condition."""

from argparse import ArgumentParser
from pathlib import Path
from runpy import run_path

from kuma_native.grounded_reply import exact_reply_prefix
from kuma_native.long_training import file_hash
from tools.train_gps_workflow_writer import NAMES, WORDING
from tools.train_procedure_staircase import write_report
from tools.validate_kuma_unified import read


def run(source, output):
    archived = read(source)
    if not archived['complete'] or archived['promoted']:
        raise ValueError('Expected the archived value and template analysis')
    paired = run_path(str(source.with_name('comparar-metodos-pareados.py')))
    if paired['audit_values_and_templates'](paired['TRIALS']) != archived:
        raise ValueError('The archived draft data changed')
    rows = []
    budget = 168
    for version, report, fixture in paired['TRIALS']:
        original, _ = paired['read'](report)
        inputs, _ = paired['read'](fixture)
        baseline = original['reference'] if 'reference' in original else original['baseline']['held']['answers']
        for method in ('baseline', *paired['ARMS']):
            changes = {} if method == 'baseline' else original['arms'][method]['held']['changes']
            for example in inputs['held']:
                key = example['key']
                result = changes[key]['measured'] if key in changes else baseline[key]
                if result['answer'] is not None:
                    continue
                draft = result['draft']
                rule = exact_reply_prefix(WORDING[NAMES.index(result['group'])])
                size = len(draft.encode('utf-8'))
                mismatch = next((i for i in range(1, len(draft) + 1) if not rule(draft[:i])), None)
                classification = ('prefix_rejected' if mismatch == len(draft) and size < budget
                                  else 'budget_reached' if size == budget else 'unresolved')
                rows.append({'version': version, 'method': method, 'key': key, 'draft': draft, 'bytes': size,
                             'first_incompatible_character': mismatch, 'classification': classification})
    counts = {reason: sum(row['classification'] == reason for row in rows)
              for reason in ('prefix_rejected', 'budget_reached', 'unresolved')}
    write_report(output, {'complete': True, 'promoted': False, 'retrospective': True,
                          'source_sha256': file_hash(source), 'generation_budget': budget,
                          'counts': counts, 'cases': rows})
    print(counts, flush=True)


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    for name in ('source', 'output'):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))
