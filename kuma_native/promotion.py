"""Decide whether a local research candidate protects individual verified cases."""


def compare_results(baseline, candidate, *, historical_outputs_preserved):
    """Compare external evaluations keyed by the same immutable scenario identifiers."""
    allowed = {'verified', 'review', 'unsupported'}
    if not baseline or baseline.keys() != candidate.keys():
        raise ValueError('Baseline and candidate must use the same nonempty verified case set')
    if any(value not in allowed for outcome in (baseline, candidate) for value in outcome.values()):
        raise ValueError('Every case needs a verified, review, or unsupported outcome')
    gains = [key for key in baseline if baseline[key] != 'verified' and candidate[key] == 'verified']
    regressions = [key for key in baseline if baseline[key] == 'verified' and candidate[key] != 'verified']
    unsupported = [key for key, value in candidate.items() if value == 'unsupported']
    return {
        'approved_for_research': bool(gains) and not regressions and not unsupported and historical_outputs_preserved,
        'cases': len(baseline),
        'baseline_correct': sum(value == 'verified' for value in baseline.values()),
        'candidate_correct': sum(value == 'verified' for value in candidate.values()),
        'gains': sorted(gains),
        'regressions': sorted(regressions),
        'unsupported': sorted(unsupported),
        'historical_outputs_preserved': historical_outputs_preserved,
    }
