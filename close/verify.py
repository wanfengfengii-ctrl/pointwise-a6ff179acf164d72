from collections import Counter, defaultdict
from dataclasses import dataclass

from air.receipts import AirReceipt
from close.evidence import ShowEvidence


@dataclass(frozen=True)
class EvidenceCheck:
    receipts: tuple[AirReceipt, ...]
    missing: tuple[int, ...]


def verify_evidence(evidence: ShowEvidence):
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
            if (candidate.frame == scheduled_beat and receipt_counts[candidate.receipt] == 1
                    and request_counts[candidate.request] == 1):
                matching.append(candidate)
                continue
        missing.append(scheduled_beat.beat)

    matched = set(matching)
    observed_order = tuple(row for row in observed if row in matched)
    if any(row.frame.beat not in expected_beats for row in observed) or observed_order != tuple(matching):
        return EvidenceCheck((), tuple(row.beat for row in scheduled))
    return EvidenceCheck(observed_order, tuple(missing))
