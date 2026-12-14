"""One research backbone with transplanted language adapters and isolated FFN bands."""

from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from threading import RLock

import torch
from torch import nn
from torch.nn import functional as F

from .clause_correction import ClauseCorrection
from .conditioned_procedure import ConditionedProcedure
from .contract_conversation import ContractConversation
from .long_training import file_hash
from .model import Block, NativeLM
from .procedure_growth import ProcedureGrowth
from .question_selector import hybrid_question_vector


class RoutedBlock(Block):
    def feed_forward(self, value):
        start, stop = self.route.get()[1].get(self.index, (0, 0))
        width = self.inherited_width
        if start == width:
            return self._band(value, slice(0, stop))
        output = self._band(value, slice(0, width))
        if stop:
            output = output + self._band(value, slice(start, stop))
        return output

    def _band(self, value, columns):
        gate = F.linear(value, self.gate.weight[columns])
        up = F.linear(value, self.up.weight[columns])
        return F.linear(F.silu(gate) * up, self.down.weight[:, columns])


class RoutedLinear(nn.Linear):
    @classmethod
    def wrap(cls, original, role, states):
        with torch.device('meta'):
            layer = cls(original.in_features, original.out_features, bias=False)
        layer.weight = original.weight
        layer.role = role
        layer.states = states
        return layer

    def forward(self, value):
        role, _ = self.role.get()
        pair = self.states.get(role)
        if pair is None:
            return F.linear(value, self.weight)
        if len(pair) == 1:
            return F.linear(value, pair[0])
        down, up = pair
        return F.linear(value, self.weight) + F.linear(F.linear(value, down), up)


class RoutedLM(NativeLM):
    block_type = RoutedBlock

    def install_routes(self, metadata):
        root = self.embedding.weight
        self.route = ContextVar('kuma_route', default=('base', {}))
        self.bands = metadata['bands']
        inherited = metadata['inherited_width']
        if not 0 < inherited <= self.cfg.hidden:
            raise ValueError('Invalid inherited feed-forward width')
        for band in self.bands.values():
            if any(not 0 <= index < len(self.blocks) or not inherited <= start < stop <= self.cfg.hidden
                   for index, (start, stop) in band.items()):
                raise ValueError('Invalid specialist feed-forward band')
        for index, block in enumerate(self.blocks):
            block.route = self.route
            block.index = index
            block.inherited_width = inherited
        for role, projections in metadata['adapters'].items():
            if role == 'writer' and any(len(pair) != 1 for pair in projections.values()):
                raise ValueError('Expected merged writer projections')
        names = {name for states in metadata['adapters'].values() for name in states}
        for name in sorted(names):
            owner, _, attr = name.rpartition('.')
            parent = self.get_submodule(owner)
            projection = getattr(parent, attr)
            states = {}
            for role, weights in metadata['adapters'].items():
                if name in weights:
                    pair = tuple(value.to(root) for value in weights[name])
                    if len(pair) == 1:
                        valid_shape = pair[0].shape == projection.weight.shape
                    else:
                        down, up = pair
                        valid_shape = (down.ndim == up.ndim == 2 and
                                       (down.shape[1], up.shape[0], up.shape[1]) ==
                                       (projection.in_features, projection.out_features, down.shape[0]))
                    if not valid_shape or any(not torch.isfinite(value).all() for value in pair):
                        raise ValueError(f'Invalid projection: {role}/{name}')
                    states[role] = pair
            setattr(parent, attr, RoutedLinear.wrap(projection, self.route, states))

    @contextmanager
    def active(self, role, band=None):
        token = self.route.set((role, {} if band is None else self.bands[band]))
        try:
            yield
        finally:
            self.route.reset(token)


class ModelView:
    """A role over the same model, scoped around all autoregressive steps."""

    def __init__(self, model, role, lock):
        self.model, self.role, self.lock = model, role, lock
        self.cfg = model.cfg

    def generate(self, *args, **kwargs):
        with self.lock, self.model.active(self.role):
            return self.model.generate(*args, **kwargs)

    def generate_many(self, *args, **kwargs):
        with self.lock, self.model.active(self.role):
            return self.model.generate_many(*args, **kwargs)


def make_selector(data):
    weights = data['weight']
    selector = nn.Linear(weights.shape[1], weights.shape[0], bias='bias' in data)
    selector.load_state_dict(data, strict=True)
    return selector.eval().requires_grad_(False)


class UnifiedKuma:
    @classmethod
    def from_profile(cls, profile_path, settings, *, device='cpu'):
        path = Path(settings['local_path'])
        if not path.is_absolute():
            path = profile_path.parent / path
        if file_hash(path) != settings['checkpoint_sha256']:
            raise ValueError('Invalid unified Kuma checkpoint')
        return cls(path, device=device)

    def __init__(self, checkpoint, *, device='cpu'):
        model, metadata = RoutedLM.load(checkpoint)
        if metadata.get('unified_format') != 1:
            raise ValueError('Expected a unified Kuma research checkpoint')
        self.model = model.to(device).eval().requires_grad_(False)
        self.model.install_routes(metadata)
        self.metadata = metadata
        self.lock = RLock()
        self.writer = self.conditioned_writer(metadata['writer'])
        self.install_quantities()

    def install_quantities(self):
        self.quantity_writers = {}
        if 'quantities' in self.metadata:
            quantities = self.metadata['quantities']
            fixed = self.conditioned_writer(quantities['fixed'])
            action = quantities['action']
            for name, state in quantities['stages'].items():
                writer = ProcedureGrowth(fixed, self.model.cfg.width, state['inserted_width'], (action,))
                writer.load_state_dict(state['state'], strict=True)
                self.quantity_writers[name] = writer.to(self.model.embedding.weight).eval().requires_grad_(False)

    def view(self, name):
        return ModelView(self.model, name, self.lock)

    def conditioned_writer(self, state):
        writer = ConditionedProcedure(self.model.norm, self.model.cfg.width, state['rank'], state['routes'])
        writer.load_state_dict(state['state'], strict=True)
        return writer.to(self.model.embedding.weight).eval().requires_grad_(False)

    def open_chat(self, source='', *, evidence_parts=None):
        chat = self.metadata['chat']
        selector = make_selector(chat['selector'])
        clause_selector = make_selector(chat['clause_selector'])
        correction = ClauseCorrection(clause_selector, chat['clause_correction']['project.weight'].shape[0])
        correction.load_state_dict(chat['clause_correction'], strict=True)
        correction.eval().requires_grad_(False)

        def features(view, question):
            with view.lock, view.model.active(view.role):
                return hybrid_question_vector(view.model, question)

        return ContractConversation(
            source, self.view('encoder'), selector, self.view('generator'),
            featurizer=features, retry_generation=chat['retry_generation'], evidence_parts=evidence_parts,
            location_generator=self.view('location_generator'), clause_selector=clause_selector,
            clause_generator=self.view('clause_generator'), clause_min_confidence=chat['clause_min_confidence'],
            clause_correction=correction,
        )

    @torch.inference_mode()
    def evaluate_writer(self, rows, evaluate, *, band=None, writer=None):
        with self.lock, self.model.active('writer', band):
            norm = self.model.norm
            try:
                return evaluate(self.model, self.writer if writer is None else writer, rows)
            finally:
                self.model.norm = norm

    def write(self, rows, evaluate, states, *, routes=None):
        rows = list(rows)
        if len({row.key for row in rows}) != len(rows) or any(not 0 <= row.group < len(states) for row in rows):
            raise ValueError('Writing requires unique cases and supported states')
        base = self.evaluate_writer(rows, evaluate)
        answers = dict(base)
        retries = {}
        routes = self.metadata['writer_retry_routes'] if routes is None else routes
        for state, bands in routes.items():
            choices = (bands,) if isinstance(bands, str) else bands
            for band in choices:
                pending = [row for row in rows if states[row.group] == state and answers[row.key]['answer'] is None]
                if not pending:
                    break
                outcomes = self.evaluate_writer(pending, evaluate, band=band)
                retries.setdefault(state, {}).update(outcomes)
                answers.update((key, value) for key, value in outcomes.items() if value['answer'] is not None)
        return {'answers': answers, 'base_answers': base, 'retries': retries}

    def write_quantities(self, rows, measure):
        pending = list(rows)
        if (not self.quantity_writers or len({row.values['I'] for row in pending}) != len(pending)
                or any(row.group != self.metadata['quantities']['action'] for row in pending)):
            raise ValueError('Quantity writing requires a verified unique discrepancy per item')
        final, attempts = {}, {}
        for name, writer in self.quantity_writers.items():
            if not pending:
                break
            result = self.evaluate_writer(pending, measure, writer=writer)
            final.update(result)
            attempts[name] = result
            pending = [row for row in pending if result[row.values['I']]['accepted'] is None]
        return {'attempts': attempts, 'final': final}
