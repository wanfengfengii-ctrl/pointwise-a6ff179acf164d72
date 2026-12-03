from dataclasses import asdict, dataclass

from close.verify import EvidenceCheck


@dataclass(frozen=True)
class CloseoutLine:
    beat: int
    kind: str
    source: str | None
    position: int | None
    sample: int
    receipt: str
    request: str


@dataclass(frozen=True)
class CloseoutSummary:
    show: str
    rows: tuple[CloseoutLine, ...]

    def as_payload(self):
        return {'show': self.show, 'status': 'closed', 'duration_beats': len(self.rows),
                'rows': [asdict(row) for row in self.rows]}


def summarize_closeout(show, check: EvidenceCheck):
    if check.missing:
        raise ValueError('cannot summarize a program with missing receipts')
    return CloseoutSummary(show, tuple(CloseoutLine(**row.frame.as_payload(),
                                                    receipt=row.receipt, request=row.request)
                                       for row in check.receipts))
