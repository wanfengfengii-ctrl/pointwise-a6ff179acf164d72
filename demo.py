import json
from tempfile import TemporaryDirectory

from radio_http import PeerUnavailable
from simulcast_fixture import run_simulcast
from tests.support import Bench, parameters, track


EXPECTED_ROWS = [
    [20, 'silence', None, None, 0], [21, 'silence', None, None, 0],
    [22, 'caller', 'calls', 10, 71], [23, 'station', 'ident', 0, 90],
    [24, 'station', 'ident', 1, 91], [25, 'caller', 'calls', 11, 0],
    [26, 'caller', 'calls', 12, 73], [27, 'silence', None, None, 0],
]


def expect(code, response):
    status, payload = response
    if status != code:
        raise AssertionError(f'HTTP {status}, expected {code}: {payload}')
    return payload


def rows_from(payload_rows):
    return [[row['beat'], row['kind'], row['source'], row['position'], row['sample']]
            for row in payload_rows]


def conduct_show(radio):
    caller = track('calls', 'caller', 10, [71, 0, 73])
    station = track('ident', 'station', 0, [90, 91])
    incomplete = {**caller, 'frames': caller['frames'][::2]}
    expect(422, radio.source(incomplete))
    expect(200, radio.source(caller))
    expect(200, radio.source(station))
    preview_spec = parameters(end=27, delay=2, station_start=23, mode='preview')
    expect(422, radio.program({**preview_spec, 'end': 25}))
    preview = expect(200, radio.program(preview_spec))
    release_spec = {**preview_spec, 'mode': 'release'}
    released = expect(200, radio.program(release_spec))
    actual_plan = rows_from(released['beats'])
    assert actual_plan == EXPECTED_ROWS == rows_from(preview['beats'])

    expect(200, radio.dispatch(21))
    radio.to_air.server.arm('/internal/inbox', 'hold')
    dispatch_pending = expect(202, radio.dispatch(20))
    air_pending = expect(202, radio.play(20))
    assert air_pending['status'] == 'waiting' and not radio.output()
    expect(404, radio.receipt('air-20'))
    delivered = expect(200, radio.to_air.server.release())
    assert delivered['command'] == dispatch_pending['command']
    assert expect(200, radio.dispatch(20)) == delivered

    for beat in range(22, 28):
        expect(200, radio.dispatch(beat))
    receipts = [expect(200, radio.play(beat)) for beat in range(20, 25)]
    radio.to_air.server.arm('/air', 'drop_reply')
    try:
        radio.play(25, via_relay=True)
    except PeerUnavailable:
        pass
    else:
        raise AssertionError('the walk at beat 25 should lose its reply')
    radio.stop_air()
    radio.start_air()
    recovered = expect(200, radio.receipt('air-25'))
    assert recovered == expect(200, radio.play(25))
    receipts.append(recovered)
    receipts.append(expect(200, radio.play(26)))

    missing = expect(202, radio.finish())['missing']
    assert missing == [27]
    expect(404, radio.closeout())
    receipts.append(expect(200, radio.play(27)))
    summary = expect(200, radio.finish())
    radio.restart()
    assert summary == expect(200, radio.closeout())
    assert recovered == expect(200, radio.receipt('air-25'))

    actual_output = rows_from([event.frame.as_payload() for event in radio.output()])
    actual_summary = rows_from(summary['rows'])
    assert actual_output == EXPECTED_ROWS == actual_summary
    assert summary['duration_beats'] == 8
    assert len({row['receipt'] for row in receipts}) == 8
    assert [row['receipt'] for row in summary['rows']] == [row['receipt'] for row in receipts]

    return {
        'case_id': 'preview_station_id.delay_and_empty',
        'input': {'caller': caller, 'station': station, 'program': release_spec},
        'expected': EXPECTED_ROWS,
        'actual': actual_plan,
        'downstream_expected': {'output': EXPECTED_ROWS, 'closeout': EXPECTED_ROWS,
                                'duration_beats': 8, 'missing_before_last': [27]},
        'downstream_actual': {'output': actual_output, 'closeout': actual_summary,
                              'duration_beats': summary['duration_beats'], 'missing_before_last': missing},
        'code_paths': ['program/windows.py', 'program/schedule.py', 'dispatch/delivery.py',
                       'air/clock.py', 'air/output.py', 'close/verify.py', 'close/summary.py'],
        'oracle': 'Hand tabulation: reserve 23 and 24 for the ID, place caller frames at 22, 25 and 26, then count the eight actual output rows including silence.',
    }


def main():
    with TemporaryDirectory(prefix='radio-demo-') as folder:
        radio = Bench(folder)
        try:
            radio.start()
            result = conduct_show(radio)
        finally:
            radio.close()
    simulcast = run_simulcast()
    print('POINTWISE_SCENARIO ' + json.dumps(result, ensure_ascii=False, separators=(',', ':')))
    print('SIMULCAST_DEMO ' + json.dumps(simulcast, ensure_ascii=False, separators=(',', ':')))


if __name__ == '__main__':
    main()
