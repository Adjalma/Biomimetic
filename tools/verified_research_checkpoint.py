"""Bind a local candidate checkpoint to the independent evaluation that approved it."""
import json
from pathlib import Path

from kuma_native.long_training import file_hash


def require_verified_candidate(path, decision_path, workflow):
    decision = json.loads(decision_path.read_bytes())
    report = Path(decision['evaluation'])
    if (decision['workflow'] != workflow or decision['approved_for_research'] is not True
            or file_hash(report) != decision['evaluation_sha256']):
        raise ValueError('The candidate requires its verified research decision')
    evaluation = json.loads(report.read_bytes())
    if evaluation['candidate_sha256'] != file_hash(path):
        raise ValueError('The candidate differs from the weights evaluated in the decision')
    return evaluation
