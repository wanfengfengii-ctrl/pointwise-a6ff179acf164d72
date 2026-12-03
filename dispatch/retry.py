from dataclasses import dataclass

from dispatch.commands import DispatchCommand
from radio_http import APIError, PeerUnavailable, request_json


@dataclass(frozen=True)
class AdmissionResult:
    command: DispatchCommand | None

    @property
    def accepted(self):
        return self.command is not None


def send_original_command(air_url, command):
    try:
        status, response = request_json(air_url, '/internal/inbox', command.as_payload())
        if status == 200 and response.get('status') == 'accepted':
            accepted = DispatchCommand.from_payload(response.get('command'))
            if accepted == command:
                return AdmissionResult(accepted)
    except (PeerUnavailable, APIError):
        pass
    return AdmissionResult(None)
