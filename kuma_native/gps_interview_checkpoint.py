"""Save and resume a local GPS research interview with its revision fingerprint."""

from hashlib import sha256
import json
from os import fsync, link
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from .gps_interview import next_interview_question


FORMAT = 'kuma-gps-interview-v1'
_SHA256 = re.compile(r'[a-f0-9]{64}')


def _validate_identity(interview_id, revision):
    if not isinstance(interview_id, str) or not interview_id.strip() or type(revision) is not int or revision < 1:
        raise ValueError('Informe o identificador da entrevista e uma revisão inteira positiva.')


def _validate_state(state):
    if (not isinstance(state, dict) or 'fields' not in state or 'checklist' not in state
        or not isinstance(state.get('context', {}), dict)):
        raise ValueError('A entrevista precisa de campos, checklist e contexto compatíveis.')
    next_interview_question(state['fields'], state['checklist'])


def load_interview_checkpoint(path, *, interview_id, revision, expected_sha256):
    """Load a snapshot only for the interview, revision and fingerprint selected by the caller."""
    _validate_identity(interview_id, revision)
    if not isinstance(expected_sha256, str) or not _SHA256.fullmatch(expected_sha256):
        raise ValueError('Informe o SHA-256 da revisão selecionada.')
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != expected_sha256:
        raise ValueError('O conteúdo diverge do checkpoint selecionado para a entrevista.')
    payload = json.loads(raw)
    if not isinstance(payload, dict) or (payload.get('format'), payload.get('interview_id'), payload.get('revision')) != (
        FORMAT, interview_id, revision
    ) or type(payload.get('revision')) is not int:
        raise ValueError('O checkpoint pertence a outra entrevista ou revisão.')
    parent = payload.get('previous_sha256')
    if (revision == 1 and parent is not None) or (
        revision > 1 and (not isinstance(parent, str) or not _SHA256.fullmatch(parent))
    ):
        raise ValueError('A referência da revisão anterior é inválida.')
    _validate_state(payload.get('state'))
    return payload['state']


def save_interview_checkpoint(path, state, *, interview_id, revision, previous=None):
    """Write an immutable revision. An identical retry preserves the existing file."""
    _validate_identity(interview_id, revision)
    _validate_state(state)
    if (revision == 1) != (previous is None):
        raise ValueError('Vincule a revisão anterior ao gravar a continuação da entrevista.')
    parent_hash = None
    if previous is not None:
        previous_path, parent_hash = previous
        load_interview_checkpoint(previous_path, interview_id=interview_id, revision=revision - 1,
                                  expected_sha256=parent_hash)
    payload = {'format': FORMAT, 'interview_id': interview_id, 'revision': revision,
               'previous_sha256': parent_hash, 'state': state}
    raw = (json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + '\n').encode('utf-8')
    checksum = sha256(raw).hexdigest()
    with NamedTemporaryFile(dir=path.parent, prefix=f'.{path.name}-', delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(raw)
            stream.flush()
            fsync(stream.fileno())
            try:
                link(temporary, path)
            except FileExistsError:
                if path.read_bytes() != raw:
                    raise ValueError('Já existe um checkpoint diferente neste caminho.')
        finally:
            temporary.unlink()
    return {'interview_id': interview_id, 'revision': revision, 'sha256': checksum, 'previous_sha256': parent_hash}
