from dataclasses import dataclass

from air.receipts import AirReceipt
from program.release import ReleasedShow, read_released_show
from radio_http import APIError, PeerUnavailable, request_json


@dataclass(frozen=True)
class ShowEvidence:
    released: ReleasedShow
    receipts: tuple[AirReceipt, ...] | None


def collect_evidence(db, air_url, show):
    released = read_released_show(db, show)
    if released is None:
        raise APIError(404, 'released program not found')

    try:
        status, response = request_json(air_url, f'/internal/receipts/{show}')
        rows = response.get('receipts')
        if status == 200 and response.get('show') == show and isinstance(rows, list):
            return ShowEvidence(released, tuple(AirReceipt.from_payload(row) for row in rows))
    except (PeerUnavailable, APIError):
        pass
    return ShowEvidence(released, None)
