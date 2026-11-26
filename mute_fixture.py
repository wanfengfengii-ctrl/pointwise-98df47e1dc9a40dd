import json
from tempfile import TemporaryDirectory

from demo import expect
from radio_http import PeerUnavailable
from tests.support import Bench, parameters, track


def prepare_evening(radio, held_beat=102):
    expect(200, radio.source(track("calls", "caller", 10, [71, 72, 73, 74])))
    expect(200, radio.source(track("ident", "station", 0, [90])))
    plan = expect(200, radio.program(parameters(start=99, end=103, delay=1, station_start=99)))
    assert [(row["beat"], row["position"]) for row in plan["beats"]] == [
        (99, 0), (100, 10), (101, 11), (102, 12), (103, 13),
    ]
    for beat in range(99, 104):
        if beat != held_beat:
            expect(200, radio.dispatch(beat))
    radio.to_air.server.arm("/internal/inbox", "hold")
    pending = expect(202, radio.dispatch(held_beat))
    expect(200, radio.play(99))
    return pending["command"]


def play_first_with_lost_reply(radio):
    radio.to_air.server.arm("/air", "drop_reply")
    try:
        radio.play(100, via_relay=True)
    except PeerUnavailable:
        return expect(200, radio.receipt("air-100"))
    raise AssertionError("expected the first caller response to be lost")


def exercise_v1(radio):
    held = prepare_evening(radio)
    first = play_first_with_lost_reply(radio)
    assert (first["position"], first["sample"]) == (10, 71)
    assert first == expect(200, radio.play(100))
    expect(404, radio.receipt("air-101"))
    queued = expect(200, radio.play(101))
    assert (queued["position"], queued["sample"]) == (11, 72)
    assert expect(202, radio.play(102))["status"] == "waiting"
    assert expect(202, radio.finish())["missing"] == [102, 103]
    assert expect(200, radio.to_air.server.release())["command"] == held
    assert expect(200, radio.dispatch(102))["command"] == held
    expect(200, radio.play(102))
    expect(200, radio.play(103))
    closed = expect(200, radio.finish())
    output = [event.frame.sample for event in radio.output()]
    assert output == [90, 71, 72, 73, 74]
    assert closed["duration_beats"] == len(output)
    assert [row["sample"] for row in closed["rows"]] == output
    return {"first_receipt": first, "held_original": held, "output": output, "closeout": closed}


def main():
    with TemporaryDirectory(prefix="radio-mute-fixture-") as folder:
        radio = Bench(folder)
        try:
            radio.start()
            print(json.dumps(exercise_v1(radio), ensure_ascii=False, indent=2))
        finally:
            radio.close()


if __name__ == "__main__":
    main()
