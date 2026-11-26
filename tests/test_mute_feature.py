"""Interval-muting delivery checks: adjudication, disconnected continuation,
restart recovery and mute-aware receipts/closeouts.

These tests exercise only the documented public HTTP API plus the provided
fault relay and fixture helpers.
"""
from radio_http import PeerUnavailable, request_json
from tests.support import RadioTestCase, parameters, track
from mute_fixture import prepare_evening, play_first_with_lost_reply


MUTE = {'show': 'evening', 'request': 'M', 'source': 'calls', 'start': 10, 'end': 13}


class MuteDeliveryTests(RadioTestCase):
    def mute(self, body=MUTE, base=None):
        return request_json((base or self.radio.director).url, '/mutes', body)

    def get_mute(self, request='M', show='evening'):
        return request_json(self.radio.director.url, f'/mutes/{show}/{request}')

    def _applied_flagship(self):
        return {
            'show': 'evening', 'request': 'M', 'source': 'calls',
            'start': 10, 'end': 13, 'status': 'applied',
            'aired': [10], 'muted': {'start': 11, 'end': 13},
        }

    def test_lost_first_reply_restart_offline_play_and_reconnect_closeout(self):
        held = prepare_evening(self.radio)
        first = play_first_with_lost_reply(self.radio)
        self.assertEqual((first['position'], first['sample']), (10, 71))

        # The client-facing mute answer is lost after the director commits.
        self.radio.to_director.server.arm('/mutes', 'drop_reply')
        with self.assertRaises(PeerUnavailable):
            self.mute(base=self.radio.to_director)

        # Reopen both ends on their original databases and reclaim the ruling.
        self.radio.restart()
        applied = self.expect_status(200, self.get_mute())
        self.assertEqual(applied, self._applied_flagship())
        self.assertEqual(self.expect_status(200, self.mute()), applied)

        # Director offline; beat 102's original command stays held.
        self.radio.stop_director()
        r101 = self.expect_status(200, self.radio.play(101))
        r102 = self.expect_status(200, self.radio.play(102))
        r103 = self.expect_status(200, self.radio.play(103))
        self.assertEqual((r101['position'], r101['sample'], r101.get('mute')), (11, 0, 'M'))
        self.assertEqual((r102['position'], r102['sample'], r102.get('mute')), (12, 0, 'M'))
        self.assertEqual((r103['position'], r103['sample']), (13, 74))
        self.assertNotIn('mute', r103)

        # Release the late original command: accepted with its original body.
        admitted = self.expect_status(200, self.radio.to_air.server.release())
        self.assertEqual(admitted['command'], held)

        self.radio.start_director()
        self.assertEqual(self.expect_status(200, self.radio.dispatch(102))['command'], held)

        closed = self.expect_status(200, self.radio.finish())
        self.assertEqual([row['sample'] for row in closed['rows']], [90, 71, 0, 0, 74])
        self.assertEqual([row.get('mute') for row in closed['rows']],
                         [None, None, 'M', 'M', None])
        self.assertEqual([row['beat'] for row in closed['rows']], [99, 100, 101, 102, 103])
        self.assertEqual(closed['duration_beats'], 5)

        # Reopen and reclaim the fixed sheet and the untouched first receipt.
        self.radio.restart()
        self.assertEqual(closed, self.expect_status(200, self.radio.closeout()))
        r100 = self.expect_status(200, self.radio.receipt('air-100'))
        self.assertEqual((r100['sample'], r100['position']), (71, 10))
        self.assertNotIn('mute', r100)

    def test_mute_before_first_caller_frame_covers_three_frames(self):
        held = prepare_evening(self.radio, held_beat=100)
        applied = self.expect_status(200, self.mute())
        self.assertEqual(applied['aired'], [])
        self.assertEqual(applied['muted'], {'start': 10, 'end': 13})

        r100 = self.expect_status(200, self.radio.play(100))
        self.assertEqual((r100['sample'], r100.get('mute')), (0, 'M'))

        # The original instruction can arrive and be replayed after the mute.
        self.assertEqual(self.expect_status(200, self.radio.to_air.server.release())['command'],
                         held)
        self.expect_status(200, self.radio.dispatch(100))
        self.assertEqual(self.expect_status(200, self.radio.play(100)), r100)

        r101 = self.expect_status(200, self.radio.play(101))
        r102 = self.expect_status(200, self.radio.play(102))
        r103 = self.expect_status(200, self.radio.play(103))
        self.assertEqual([r101['sample'], r102['sample'], r103['sample']], [0, 0, 74])

        closed = self.expect_status(200, self.radio.finish())
        self.assertEqual([row['sample'] for row in closed['rows']], [90, 0, 0, 0, 74])
        self.assertEqual([row.get('mute') for row in closed['rows']],
                         [None, 'M', 'M', 'M', None])
        # Exactly one first execution per beat.
        self.assertEqual(len({row['receipt'] for row in closed['rows']}), 5)

    def test_station_id_can_sit_between_muted_caller_frames(self):
        self.expect_status(200, self.radio.source(track('calls', 'caller', 10, [71, 72, 73, 74])))
        self.expect_status(200, self.radio.source(track('ident', 'station', 0, [90])))
        plan = self.expect_status(200, self.radio.program(parameters(
            start=99, end=103, delay=0, station_start=101)))
        self.assertEqual([(row['beat'], row['position']) for row in plan['beats']],
                         [(99, 10), (100, 11), (101, 0), (102, 12), (103, 13)])
        for beat in range(99, 104):
            self.expect_status(200, self.radio.dispatch(beat))

        self.expect_status(200, self.mute())
        receipts = [self.expect_status(200, self.radio.play(beat)) for beat in range(99, 104)]
        self.assertEqual([row['sample'] for row in receipts], [0, 0, 90, 0, 74])
        self.assertEqual([row.get('mute') for row in receipts], ['M', 'M', None, 'M', None])
        closed = self.expect_status(200, self.radio.finish())
        self.assertEqual([row['sample'] for row in closed['rows']], [0, 0, 90, 0, 74])

    def test_original_zero_sample_covered_still_tagged(self):
        self.register_tracks()  # calls 10..12 samples 71, 0, 73
        self.release_program()
        for beat in range(20, 24):
            self.expect_status(200, self.radio.dispatch(beat))
        body = {**MUTE, 'end': 12}  # positions 10 and 11
        applied = self.expect_status(200, self.mute(body))
        self.assertEqual(applied['muted'], {'start': 10, 'end': 12})
        r20 = self.expect_status(200, self.radio.play(20))
        r21 = self.expect_status(200, self.radio.play(21))
        r22 = self.expect_status(200, self.radio.play(22))
        r23 = self.expect_status(200, self.radio.play(23))
        self.assertEqual((r20['sample'], r20.get('mute')), (0, 'M'))
        self.assertNotIn('mute', r21)
        self.assertEqual((r22['position'], r22['sample'], r22.get('mute')), (11, 0, 'M'))
        self.assertEqual((r23['sample'], r23.get('mute')), (73, None))

    def test_invalid_intervals_and_unknown_targets_are_rejected(self):
        self.register_tracks()
        self.release_program()
        base = {'show': 'evening', 'request': 'M', 'source': 'calls'}
        self.expect_status(404, self.mute({'show': 'ghost', 'request': 'M',
                                           'source': 'calls', 'start': 10, 'end': 12}))
        self.expect_status(422, self.mute({**base, 'start': 11, 'end': 11}))
        self.expect_status(422, self.mute({**base, 'start': 13, 'end': 10}))
        self.expect_status(422, self.mute({**base, 'source': 'ident',
                                           'start': 10, 'end': 12}))
        self.expect_status(422, self.mute({**base, 'start': 10, 'end': 14}))
        self.expect_status(422, self.mute({**base, 'start': 9, 'end': 12}))
        self.expect_status(422, self.mute({**base, 'start': '10', 'end': 12}))
        self.expect_status(422, self.mute({**base, 'start': 10, 'end': 12.5}))
        self.expect_status(422, self.mute({**base, 'start': True, 'end': 12}))
        self.expect_status(404, self.get_mute())
        self.expect_status(404, self.get_mute(show='ghost'))

    def test_number_conflicts_and_single_success(self):
        self.register_tracks()
        self.release_program()
        applied = self.expect_status(200, self.mute({**MUTE, 'end': 12}))
        self.assertEqual(applied['status'], 'applied')
        # Same number with changed parameters.
        self.expect_status(409, self.mute({**MUTE, 'end': 13}))
        # A different number after the show's success.
        self.expect_status(409, self.mute(
            {'show': 'evening', 'request': 'N', 'source': 'calls', 'start': 10, 'end': 11}))
        # Same number/params reclaims the frozen adjudication.
        self.assertEqual(self.expect_status(200, self.mute({**MUTE, 'end': 12})), applied)
        self.assertEqual(self.expect_status(200, self.get_mute()), applied)

    def test_fully_aired_target_is_permanent_409(self):
        self.register_tracks()
        self.release_program()
        for beat in range(20, 24):
            self.expect_status(200, self.radio.dispatch(beat))
            self.expect_status(200, self.radio.play(beat))
        # Positions 10,11,12 are all scheduled and all aired.
        self.expect_status(409, self.mute({**MUTE, 'start': 10, 'end': 13}))
        self.expect_status(409, self.mute({**MUTE, 'start': 10, 'end': 13}))
        self.expect_status(409, self.get_mute())

    def test_pending_when_air_unavailable_then_continue(self):
        self.register_tracks()
        self.release_program()
        self.radio.stop_air()
        pending = self.expect_status(202, self.mute())
        self.assertEqual(pending, {**MUTE, 'status': 'pending'})
        self.assertEqual(self.expect_status(202, self.get_mute()), pending)
        self.radio.start_air()
        applied = self.expect_status(200, self.mute())
        self.assertEqual(applied['status'], 'applied')
        self.assertEqual(applied['aired'], [])

    def test_lost_internal_push_reply_is_reclaimed_by_original_post(self):
        self.register_tracks()
        self.release_program()
        self.expect_status(200, self.radio.dispatch(20))
        self.expect_status(200, self.radio.play(20))  # caller position 10 airs
        self.radio.to_air.server.arm('/internal/mutes', 'drop_reply')
        pending = self.expect_status(202, self.mute())
        self.assertEqual(pending['status'], 'pending')
        applied = self.expect_status(200, self.mute())
        self.assertEqual(applied['aired'], [10])
        self.assertEqual(applied['muted'], {'start': 11, 'end': 13})
        self.assertEqual(self.expect_status(200, self.get_mute()), applied)

    def test_muted_but_unplayed_beats_remain_missing_from_closeout(self):
        prepare_evening(self.radio)  # plays 99; beat 100 queued, 102 held
        applied = self.expect_status(200, self.mute())
        self.assertEqual(applied['aired'], [])  # only station beat 99 realized
        # Beat 100 has not actually played yet either.
        pending = self.expect_status(202, self.radio.finish())
        self.assertEqual(pending['missing'], [100, 101, 102, 103])
        self.expect_status(404, self.radio.closeout())

    def test_concurrent_same_mute_number_applies_once(self):
        from concurrent.futures import ThreadPoolExecutor
        self.register_tracks()
        self.release_program()
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: self.mute(), range(2)))
        first = self.expect_status(200, results[0])
        second = self.expect_status(200, results[1])
        self.assertEqual(first, second)
        self.assertEqual(first['status'], 'applied')
        self.assertEqual(len(self.radio.output()), 0)

    def test_query_does_not_advance_playback(self):
        self.register_tracks()
        self.release_program()
        self.expect_status(200, self.mute())
        current_before = self._air_current()
        for _ in range(2):
            self.expect_status(200, self.get_mute())
        self.assertEqual(self._air_current(), current_before)
        self.assertEqual(self.radio.output(), ())

    def _air_current(self):
        from air.shows import read_air_show
        from radio_http import open_database
        with open_database(self.radio.air_db) as db:
            return read_air_show(db, 'evening').current


if __name__ == '__main__':
    import unittest
    raise SystemExit(unittest.main())
