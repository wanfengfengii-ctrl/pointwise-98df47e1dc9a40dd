from dataclasses import dataclass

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
    mute: str | None = None

    def as_payload(self):
        row = {
            'beat': self.beat,
            'kind': self.kind,
            'source': self.source,
            'position': self.position,
            'sample': self.sample,
            'receipt': self.receipt,
            'request': self.request,
        }
        if self.mute is not None:
            row['mute'] = self.mute
        return row


@dataclass(frozen=True)
class CloseoutSummary:
    show: str
    rows: tuple[CloseoutLine, ...]

    def as_payload(self):
        return {'show': self.show, 'status': 'closed', 'duration_beats': len(self.rows),
                'rows': [row.as_payload() for row in self.rows]}


def summarize_closeout(show, check: EvidenceCheck):
    if check.missing:
        raise ValueError('cannot summarize a program with missing receipts')
    lines = tuple(
        CloseoutLine(
            beat=row.frame.beat,
            kind=row.frame.kind,
            source=row.frame.source,
            position=row.frame.position,
            sample=row.frame.sample,
            receipt=row.receipt,
            request=row.request,
            mute=row.mute,
        )
        for row in check.receipts
    )
    return CloseoutSummary(show, lines)
