"""Real HTTP demonstration of interval muting.

Order A: frame 10 has actually aired (reply lost) before M is decided, so it
keeps its original sample and first receipt; 11 and 12 are zeroed.  The ruling
answer is then lost, both ends reopen, playback continues with the director
offline, and reconnecting lets the show close out.

Order B: M is effective before frame 10 airs, so 10, 11 and 12 are all zeroed.
"""
import json

from demo import expect
from mute_fixture import play_first_with_lost_reply, prepare_evening
from radio_http import PeerUnavailable, request_json
from tests.support import Bench
from tempfile import TemporaryDirectory


MUTE_REQUEST = {'show': 'evening', 'request': 'M', 'source': 'calls',
                'start': 10, 'end': 13}


def _post_mute(radio, body=MUTE_REQUEST, via=None):
    return request_json((via or radio.director).url, '/mutes', body)


def _brief(receipt):
    return {key: receipt[key] for key in
            ('beat', 'kind', 'source', 'position', 'sample', 'mute',
             'request', 'receipt') if key in receipt}


def _closeout_view(summary):
    return {'duration_beats': summary['duration_beats'],
            'samples': [row['sample'] for row in summary['rows']],
            'mute_tags': [row.get('mute') for row in summary['rows']],
            'rows': summary['rows']}


def demonstrate_aired_first_then_disconnect():
    with TemporaryDirectory(prefix='mute-demo-a-') as folder:
        radio = Bench(folder)
        try:
            radio.start()
            held = prepare_evening(radio)
            first = play_first_with_lost_reply(radio)

            # Make M effective, then lose the client-facing answer.
            radio.to_director.server.arm('/mutes', 'drop_reply')
            lost_answer = False
            try:
                _post_mute(radio, via=radio.to_director)
            except PeerUnavailable:
                lost_answer = True

            # Reopen both ends on their original SQLite files and reclaim M.
            radio.restart()
            ruling = expect(200, request_json(
                radio.director.url, '/mutes/evening/M'))
            assert ruling == {
                'show': 'evening', 'request': 'M', 'source': 'calls',
                'start': 10, 'end': 13, 'status': 'applied',
                'aired': [10], 'muted': {'start': 11, 'end': 13}}

            # Director offline; send 101, 102 (original still held) and 103.
            radio.stop_director()
            offline_receipts = [
                _brief(expect(200, radio.play(101))),
                _brief(expect(200, radio.play(102))),
                _brief(expect(200, radio.play(103))),
            ]
            assert [row['sample'] for row in offline_receipts] == [0, 0, 74]

            # Release the late original command; its body is unchanged.
            late_admission = expect(200, radio.to_air.server.release())
            assert late_admission['command'] == held

            # Reconnect the director, reconcile dispatch and close out.
            radio.start_director()
            expect(200, radio.dispatch(102))
            closeout = expect(200, radio.finish())
            assert [row['sample'] for row in closeout['rows']] == [90, 71, 0, 0, 74]
            assert [row.get('mute') for row in closeout['rows']] == [
                None, None, 'M', 'M', None]

            # Reopen once more: fixed sheet and original receipt both survive.
            radio.restart()
            reloaded_closeout = expect(200, radio.closeout())
            assert reloaded_closeout == closeout
            preserved_first = expect(200, radio.receipt('air-100'))
            assert preserved_first == first
        finally:
            radio.close()

    return {
        'order': 'frame_10_aired_before_mute',
        'lost_mute_answer': lost_answer,
        'original_first_receipt_beat_100': _brief(first),
        'ruling': ruling,
        'offline_receipts_beats_101_103': offline_receipts,
        'late_original_command': late_admission['command'],
        'closeout': _closeout_view(closeout),
        'closeout_survives_reopen': reloaded_closeout == closeout,
        'original_receipt_survives': preserved_first == first,
    }


def demonstrate_mute_first():
    with TemporaryDirectory(prefix='mute-demo-b-') as folder:
        radio = Bench(folder)
        try:
            radio.start()
            # Hold beat 100's original dispatch too; only station beat 99 aired.
            held = prepare_evening(radio, held_beat=100)

            ruling = expect(200, _post_mute(radio))
            assert ruling['aired'] == []
            assert ruling['muted'] == {'start': 10, 'end': 13}

            receipts = [_brief(expect(200, radio.play(100)))]
            # Original instruction arrives after the mute and is replayed.
            late_admission = expect(200, radio.to_air.server.release())
            assert late_admission['command'] == held
            expect(200, radio.dispatch(100))
            replayed = expect(200, radio.play(100))
            assert _brief(replayed) == receipts[0]

            for beat in (101, 102, 103):
                receipts.append(_brief(expect(200, radio.play(beat))))
            assert [row['sample'] for row in receipts] == [0, 0, 0, 74]

            closeout = expect(200, radio.finish())
            assert [row['sample'] for row in closeout['rows']] == [90, 0, 0, 0, 74]
            assert [row.get('mute') for row in closeout['rows']] == [
                None, 'M', 'M', 'M', None]
            assert len({row['receipt'] for row in closeout['rows']}) == 5
        finally:
            radio.close()

    return {
        'order': 'mute_effective_before_frame_10_airs',
        'ruling': ruling,
        'receipts_beats_100_103': receipts,
        'late_original_command': late_admission['command'],
        'replayed_air_request_returns_original_muted_receipt':
            _brief(replayed) == receipts[0],
        'closeout': _closeout_view(closeout),
    }


def run_mute_demos():
    first = demonstrate_aired_first_then_disconnect()
    second = demonstrate_mute_first()
    print('MUTE_DEMO_A ' + json.dumps(first, ensure_ascii=False, indent=2))
    print('MUTE_DEMO_B ' + json.dumps(second, ensure_ascii=False, indent=2))
    return first, second


if __name__ == '__main__':
    run_mute_demos()
