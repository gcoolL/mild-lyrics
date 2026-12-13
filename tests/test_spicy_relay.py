"""The Spicy relay's proof of work, runnable without Qt: the solver finds the
counter a server hid in an ALTCHA v2 scrypt challenge, and answers in ALTCHA's shape."""
import base64
import hashlib
import json
import pathlib
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'mild-lyrics'))
import lyric_sources as LS  # noqa: E402


def challenge(counter: int, n: int = 1024) -> dict:
    nonce, salt = bytes(range(16)), bytes(range(16, 32))
    key = hashlib.scrypt(nonce + counter.to_bytes(4, 'big'), salt=salt, n=n, r=8, p=1, dklen=32)
    return {'parameters': {'algorithm': 'SCRYPT', 'nonce': nonce.hex(), 'salt': salt.hex(),
                           'cost': n, 'memoryCost': 8, 'parallelism': 1, 'keyLength': 32,
                           'keyPrefix': key[:16].hex(), 'expiresAt': 2_000_000_000},
            'signature': 'ab' * 32}


class SolveTests(unittest.TestCase):
    def test_finds_the_hidden_counter(self):
        work = challenge(37)
        got = json.loads(base64.b64decode(LS._altcha_solve(work)))
        self.assertEqual(got['challenge'], work)
        self.assertEqual(got['solution']['counter'], 37)
        self.assertTrue(got['solution']['derivedKey'].startswith(work['parameters']['keyPrefix']))

    def test_a_malformed_or_oversized_challenge_is_refused(self):
        for broken in ({'parameters': {'algorithm': 'SCRYPT'}},
                       dict(challenge(1), parameters=dict(challenge(1)['parameters'], nonce='zz')),
                       dict(challenge(1), parameters=dict(challenge(1)['parameters'], cost=1 << 20)),
                       dict(challenge(1), parameters=dict(challenge(1)['parameters'], cost=1000))):
            with self.assertRaises(LS.SpicyError):
                LS._altcha_solve(broken)

    def test_refuses_other_work(self):
        work = challenge(1)
        work['parameters']['algorithm'] = 'SHA-256'
        with self.assertRaises(LS.SpicyError):
            LS._altcha_solve(work)

    def test_relay_refusal_is_told_apart(self):
        bad = LS._spicy_refused(409, {'relays': 'redecide'}, 0.0)
        self.assertEqual((bad.code, bad.status), ('relay_redecide', 409))


class WarmTests(unittest.TestCase):
    def setUp(self):
        LS._spicy_relay_held.clear()
        self.addCleanup(LS._spicy_relay_held.clear)
        LS._spicy_relay_pause.update(until=0.0, error=None)
        self.addCleanup(LS._spicy_relay_pause.update, until=0.0, error=None)
        for name in ('_spicy_relay_decide', '_spicy_open'):
            self.addCleanup(setattr, LS, name, getattr(LS, name))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(setattr, LS, 'SPICY_RELAY_PASS', LS.SPICY_RELAY_PASS)
        LS.SPICY_RELAY_PASS = pathlib.Path(folder.name) / 'spicy-relay-pass.json'
        self.asked = []

    def answer(self, *replies):
        replies = list(replies)

        def decide(item, timeout):
            self.asked.append(item)
            status, got, *wait = replies.pop(0)
            return status, got, (wait or [0.0])[0]
        LS._spicy_relay_decide = decide

    def test_solves_once_and_the_first_song_reuses_the_pass(self):
        work = challenge(3)
        self.answer((428, {'decisions': [{'tag': 'api.hostrelay', 'data': None, 'work': work}]}),
                    (200, {'decisions': [{'tag': 'api.hostrelay',
                                          'data': {'host': 'rlh1-prod-gc-georoute-2.spicylyrics.org',
                                                   'pass': 'p'}}]}))
        self.assertTrue(LS.spicy_warm())
        self.assertIn('altcha', self.asked[1])
        self.assertEqual(LS._spicy_relay_pass(1.0),
                         ('rlh1-prod-gc-georoute-2.spicylyrics.org', 'p'))
        self.assertEqual(len(self.asked), 2)

    def test_the_next_start_reuses_the_kept_pass_until_it_runs_out(self):
        self.answer((200, {'decisions': [{'tag': 'api.hostrelay',
                                          'data': {'host': 'rlh2-prod-gc-georoute-3.spicylyrics.org',
                                                   'pass': 'kept'}}]}),
                    (200, {'decisions': [{'tag': 'api.hostrelay',
                                          'data': {'host': 'rlh4-prod-gc-georoute-5.spicylyrics.org',
                                                   'pass': 'new'}}]}))
        self.assertTrue(LS.spicy_warm())
        LS._spicy_relay_held.clear()
        self.assertEqual(LS._spicy_relay_pass(1.0)[1], 'kept')
        self.assertEqual(len(self.asked), 1)

        LS._spicy_relay_held.clear()
        kept = json.loads(LS.SPICY_RELAY_PASS.read_text(encoding='utf-8'))
        LS.SPICY_RELAY_PASS.write_text(json.dumps(dict(kept, until=time.time() - 1)), encoding='utf-8')
        self.assertEqual(LS._spicy_relay_pass(1.0)[1], 'new')
        self.assertEqual(json.loads(LS.SPICY_RELAY_PASS.read_text(encoding='utf-8'))['pass'], 'new')

    def test_a_rate_limited_answer_is_sent_again(self):
        work = challenge(2)
        self.answer((428, {'decisions': [{'tag': 'api.hostrelay', 'data': None, 'work': work}]}),
                    (429, {}, 0.01),
                    (200, {'decisions': [{'tag': 'api.hostrelay',
                                          'data': {'host': 'rlh0-prod-gc-georoute-1.spicylyrics.org',
                                                   'pass': 'p'}}]}))
        self.assertTrue(LS.spicy_warm())
        self.assertEqual(self.asked[1], self.asked[2])

    def test_a_refusal_is_quiet_and_holds_off_deciding(self):
        self.answer((403, {'error': 'not_allowed'}, 45.0))
        self.assertFalse(LS.spicy_warm())
        self.assertEqual(LS._spicy_relay_held, {})
        self.assertFalse(LS.SPICY_RELAY_PASS.exists())
        with self.assertRaises(LS.SpicyError) as held_off:
            LS._spicy_relay_pass(1.0)
        self.assertEqual(held_off.exception.code, 'not_allowed')
        self.assertGreater(held_off.exception.after, 40)
        self.assertEqual(len(self.asked), 1)

    def hold(self, pass_):
        LS._spicy_relay_held.update({'host': 'rlh1-prod-gc-georoute-2.spicylyrics.org',
                                     'pass': pass_, 'until': time.time() + 600})

    def relay_takes(self, *good):
        def open_(req, base, timeout):
            if req.get_header('Relays-pass') in good:
                return {'ok': req.get_header('Relays-pass')}
            raise LS.SpicyError('Spicy relay: redecide', code='relay_redecide', status=409)
        LS._spicy_open = open_

    def test_a_refused_pass_is_replaced_once_and_the_replacement_shared(self):
        self.hold('old')
        self.answer((200, {'decisions': [{'tag': 'api.hostrelay',
                                          'data': {'host': 'rlh3-prod-gc-georoute-4.spicylyrics.org',
                                                   'pass': 'new'}}]}))
        self.relay_takes('new')
        self.assertEqual(LS._spicy_relayed('/v1/lyrics/x', 1.0), {'ok': 'new'})
        self.assertEqual(LS._spicy_relay_pass(1.0, refused='old')[1], 'new')
        self.assertEqual(len(self.asked), 1)

    def test_a_new_pass_refused_too_holds_off_deciding(self):
        self.hold('old')
        self.answer((200, {'decisions': [{'tag': 'api.hostrelay',
                                          'data': {'host': 'rlh3-prod-gc-georoute-4.spicylyrics.org',
                                                   'pass': 'new'}}]}))
        self.relay_takes()
        with self.assertRaises(LS.SpicyError) as stuck:
            LS._spicy_relayed('/v1/lyrics/x', 1.0)
        self.assertEqual((stuck.exception.code, stuck.exception.after),
                         ('relay_redecide', LS.SPICY_RELAY_STUCK))
        self.assertEqual(LS._spicy_relay_held, {})
        with self.assertRaises(LS.SpicyError):
            LS._spicy_relayed('/v1/lyrics/x', 1.0)
        self.assertEqual(len(self.asked), 1)

    def test_a_good_pass_is_handed_out_while_a_decision_runs(self):
        self.hold('old')
        got = []
        with LS._spicy_relay_lock:
            asker = threading.Thread(target=lambda: got.append(LS._spicy_relay_pass(1.0)), daemon=True)
            asker.start()
            asker.join(2)
        self.assertEqual(got and got[0][1], 'old')

    def test_dropping_lets_go_of_the_pass_in_hand(self):
        self.hold('old')
        LS.spicy_relay_drop()
        self.assertEqual(LS._spicy_relay_held, {})


if __name__ == '__main__':
    unittest.main()
