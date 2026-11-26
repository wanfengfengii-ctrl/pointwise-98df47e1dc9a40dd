from collections import Counter, defaultdict
from dataclasses import dataclass

from air.receipts import AirReceipt
from close.evidence import ShowEvidence


@dataclass(frozen=True)
class EvidenceCheck:
    receipts: tuple[AirReceipt, ...]
    missing: tuple[int, ...]


def _frame_matches(candidate, scheduled_beat, mute_tags):
    frame = candidate.frame
    identity = (frame.beat, frame.kind, frame.source, frame.position)
    expected_identity = (scheduled_beat.beat, scheduled_beat.kind,
                         scheduled_beat.source, scheduled_beat.position)
    if identity != expected_identity:
        return False

    if candidate.mute is None:
        # An untagged first execution must carry the frozen sample.
        return frame.sample == scheduled_beat.sample

    # A tagged row is an actual muted realization: zero sample, and the tag
    # must name the ruling that actually covers this original frame.
    if mute_tags is None or frame.sample != 0:
        return False
    return mute_tags.get(frame.position) == candidate.mute


def verify_evidence(evidence: ShowEvidence, mute_tags=None):
    if evidence.receipts is None:
        raise ValueError('verified receipt snapshot required')

    show = evidence.released.show
    scheduled = evidence.released.schedule.beats
    expected_beats = {row.beat for row in scheduled}
    observed = tuple(dict.fromkeys(row for row in evidence.receipts if row.show == show))
    by_beat = defaultdict(list)
    for receipt in observed:
        by_beat[receipt.frame.beat].append(receipt)
    receipt_counts = Counter(row.receipt for row in observed)
    request_counts = Counter(row.request for row in observed)

    matching = []
    missing = []
    for scheduled_beat in scheduled:
        candidates = by_beat[scheduled_beat.beat]
        if len(candidates) == 1:
            candidate = candidates[0]
            if (_frame_matches(candidate, scheduled_beat, mute_tags)
                    and receipt_counts[candidate.receipt] == 1
                    and request_counts[candidate.request] == 1):
                matching.append(candidate)
                continue
        missing.append(scheduled_beat.beat)

    matched = set(matching)
    observed_order = tuple(row for row in observed if row in matched)
    if any(row.frame.beat not in expected_beats for row in observed) or observed_order != tuple(matching):
        return EvidenceCheck((), tuple(row.beat for row in scheduled))
    return EvidenceCheck(observed_order, tuple(missing))
