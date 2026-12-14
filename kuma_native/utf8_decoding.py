"""Finite-state UTF-8 validation for an optional byte-decoding mode."""
import torch


class Utf8Continuation:
    def __init__(self):
        self.pending = 0
        self.low = 0x80
        self.high = 0xBF

    def allowed_logits(self, logits, budget, *, eos=2, offset=3):
        """Mask invalid bytes without changing the scores of allowed tokens."""
        allowed = torch.full_like(logits, -torch.inf)

        def include(first, last):
            allowed[first + offset:last + offset + 1] = logits[first + offset:last + offset + 1]

        if self.pending:
            include(self.low, self.high)
        else:
            allowed[eos] = logits[eos]
            include(0x20, 0x7E)
            include(0x09, 0x0A)
            if budget >= 2:
                include(0xC2, 0xDF)
            if budget >= 3:
                include(0xE0, 0xEF)
            if budget >= 4:
                include(0xF0, 0xF4)
        return allowed

    def choose(self, logits, budget, *, eos=2, offset=3):
        allowed = self.allowed_logits(logits, budget, eos=eos, offset=offset)
        choice = int(allowed.argmax())
        if not torch.isfinite(allowed[choice]):
            raise ValueError('No finite UTF-8 continuation available')
        if choice != eos:
            self.consume(choice - offset)
        return choice

    def consume(self, byte):
        if self.pending:
            if not self.low <= byte <= self.high:
                raise ValueError('Invalid UTF-8 continuation byte')
            self.pending -= 1
            self.low, self.high = 0x80, 0xBF
        elif 0xC2 <= byte <= 0xDF:
            self.pending = 1
        elif 0xE0 <= byte <= 0xEF:
            self.pending = 2
            if byte == 0xE0:
                self.low = 0xA0
            if byte == 0xED:
                self.high = 0x9F
        elif 0xF0 <= byte <= 0xF4:
            self.pending = 3
            if byte == 0xF0:
                self.low = 0x90
            if byte == 0xF4:
                self.high = 0x8F
        elif not 0 <= byte <= 0x7F:
            raise ValueError('Invalid UTF-8 leading byte')
