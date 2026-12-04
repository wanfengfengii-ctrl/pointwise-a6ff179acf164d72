"""Shared HTTP inputs and a runnable comparison against ordinary broadcasts."""
import argparse
import json
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

from air.service import build_air_server
from program.director import build_director_server
from radio_http import request_json
from tests.support import FaultRelay, RunningServer, parameters, track


SITES = (("north", "A", "A-old"), ("south", "B", "B-old"))
BEATS = (20, 21, 22, 23)


def expect(code, result):
    status, body = result
    if status != code:
        raise AssertionError(f"expected HTTP {code}, got {status}: {body}")
    return body


def frame(source, position):
    return {"source": source, "position": position}


def registration(no_match=False, request="morning-pair"):
    def opening(name, tails):
        return {"id": name, "frame": frame(name, 0),
                "tails": [frame(tail, 7) for tail in tails]}

    return {"request": request, "legs": [
        {"site": "north", "show": "A", "opening_beat": 21,
         "openings": [opening("A1", "XYW"), opening("A2", "Z")]},
        {"site": "south", "show": "B", "opening_beat": 21,
         "openings": [opening("B1", "XWZ"), opening("B2", "Y" if no_match else "YZ")]},
    ]}


def seed(director_url):
    tracks = [track("calls", "caller", 10, [71]),
              track("A-old", "station", 0, [11, 55]),
              track("B-old", "station", 0, [22, 55])]
    tracks.extend(track(name, "station", 0, [sample]) for name, sample in
                  (("A1", 11), ("A2", 12), ("B1", 21), ("B2", 22)))
    tracks.extend(track(name, "station", 7, [55]) for name in "XYZW")
    for payload in tracks:
        expect(200, request_json(director_url, "/sources", payload))
    for _, show, station in SITES:
        expect(200, request_json(director_url, "/programs",
                                 parameters(show=show, station=station)))


def run_ordinary():
    with TemporaryDirectory(prefix="radio-ordinary-pair-") as folder, ExitStack() as stack:
        def run(server):
            started = RunningServer(server)
            stack.callback(started.close)
            return started

        to_air = run(FaultRelay())
        to_director = run(FaultRelay())
        root = Path(folder)
        director = run(build_director_server(root / "director.sqlite", to_air.url))
        stations = {site: run(build_air_server(root / f"{site}.sqlite", to_director.url))
                    for site, _, _ in SITES}
        seed(director.url)

        for site, show, _ in SITES:
            to_air.server.point_at(stations[site].url)
            for beat in (22, 20, 23, 21):
                expect(200, request_json(director.url, "/dispatches",
                                         {"show": show, "beat": beat, "request": f"send-{beat}"}))

        rows = []
        for site, show, station_source in SITES:
            air_url = stations[site].url
            played = [expect(200, request_json(air_url, "/air",
                       {"show": show, "beat": beat, "request": f"air-{beat}"})) for beat in BEATS]
            assert [row["beat"] for row in played] == list(BEATS)
            opening, tail = played[1:3]
            assert opening["sample"] == (11 if site == "north" else 22)
            assert (tail["source"], tail["position"], tail["sample"]) == (station_source, 1, 55)
            to_air.server.point_at(air_url)
            signed = expect(200, request_json(director.url, "/closeouts", {"show": show}))
            assert signed["duration_beats"] == 4
            assert [row["receipt"] for row in signed["rows"]] == [row["receipt"] for row in played]
            rows.append({"site": site, "show": show, "opening": opening, "tail": tail,
                         "ordinary_closeout": signed["status"]})
        assert rows[0]["tail"]["source"] != rows[1]["tail"]["source"]
        return rows


def run_simulcast():
    with TemporaryDirectory(prefix="radio-simulcast-pair-") as folder, ExitStack() as stack:
        def run(server):
            started = RunningServer(server)
            stack.callback(started.close)
            return started

        to_air = run(FaultRelay())
        to_director = run(FaultRelay())
        site_relays = {site: run(FaultRelay()) for site, _, _ in SITES}
        root = Path(folder)
        director = run(build_director_server(
            root / "director.sqlite", to_air.url,
            air_sites={site: relay.url for site, relay in site_relays.items()}))
        stations = {site: run(build_air_server(root / f"{site}.sqlite", to_director.url,
                                               site=site))
                    for site, _, _ in SITES}
        for site, relay in site_relays.items():
            relay.server.point_at(stations[site].url)
        to_director.server.point_at(director.url)
        seed(director.url)

        registered = expect(200, request_json(director.url, "/simulcasts", registration()))
        assert registered == {"simulcast": "morning-pair", "policy": "at_desk"}
        for site in stations:
            expect(200, request_json(stations[site].url, "/simulcasts/morning-pair/install",
                                     {"request": f"install-{site}"}))

        ordinary_dispatch = {}
        for site, show, _ in SITES:
            to_air.server.point_at(stations[site].url)
            for beat in (20, 23):
                ordinary_dispatch[(show, beat)] = expect(200, request_json(
                    director.url, "/dispatches",
                    {"show": show, "beat": beat, "request": f"{show}-send-{beat}"}))
        for show in ("A", "B"):
            for beat in (21, 22):
                assert request_json(director.url, "/dispatches",
                                    {"show": show, "beat": beat,
                                     "request": f"{show}-blocked-{beat}"})[0] == 409

        played = []
        for site, show, _ in SITES:
            played.append(expect(200, request_json(
                stations[site].url, "/air",
                {"show": show, "beat": 20, "request": f"{show}-air-20"})))

        openings = {}
        for site, show in (("north", "A"), ("south", "B")):
            receipt = expect(200, request_json(
                stations[site].url, "/air",
                {"show": show, "beat": 21, "request": f"{show}-air-21",
                 "opening": "A1" if site == "north" else "B2"}))
            openings[site] = receipt
            assert (receipt["source"], receipt["sample"]) == \
                (("A1", 11) if site == "north" else ("B2", 22))
            waiting = expect(202, request_json(
                stations[site].url, "/air",
                {"show": show, "beat": 22, "request": f"{show}-air-22"}))
            assert waiting["status"] == "waiting"

        decision = expect(200, request_json(
            director.url, "/simulcasts/morning-pair/decision",
            {"request": "decide", "tail": {"source": "Y", "position": 7}}))
        assert (decision["tail"]["source"], decision["tail"]["sample"]) == ("Y", 55)

        tails = {}
        for site, show in (("north", "A"), ("south", "B")):
            prepared = expect(200, request_json(
                stations[site].url, "/simulcasts/morning-pair/prepare-tail",
                {"request": f"prepare-{site}"}))
            assert prepared["decision"] == decision["decision"]
            tails[site] = expect(200, request_json(
                stations[site].url, "/air",
                {"show": show, "beat": 22, "request": f"{show}-air-22"}))

        pending = expect(202, request_json(
            director.url, "/simulcasts/morning-pair/closeout", {"request": "sign"}))
        assert pending["missing"] == [23]

        for site, show, _ in SITES:
            expect(200, request_json(
                stations[site].url, "/air",
                {"show": show, "beat": 23, "request": f"{show}-air-23"}))
        signed = expect(200, request_json(
            director.url, "/simulcasts/morning-pair/closeout", {"request": "sign"}))
        assert signed["decision"] == decision["decision"] and signed["tail"] == decision["tail"]
        assert [leg["site"] for leg in signed["legs"]] == ["north", "south"]
        assert signed["legs"][0]["opening_receipt"]["opening"] == "A1"
        assert signed["legs"][1]["opening_receipt"]["opening"] == "B2"
        return {"registration": registered, "openings": openings, "tails": tails,
                "decision": decision, "closeout": signed}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registration", choices=("all-pairs", "no-match"))
    parser.add_argument("--mode", choices=("ordinary", "simulcast"), default="ordinary")
    arguments = parser.parse_args()
    if arguments.registration is not None:
        print(json.dumps(registration(no_match=arguments.registration == "no-match")))
    elif arguments.mode == "simulcast":
        print("SIMULCAST " + json.dumps(run_simulcast(), ensure_ascii=False))
    else:
        rows = run_ordinary()
        print("ORDINARY_TAILS " + json.dumps(rows, ensure_ascii=False))


if __name__ == "__main__":
    main()
