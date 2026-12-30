"""Offline HU diagnostic transcripts. No network, firmware, or keys are used."""
import unittest
from unittest.mock import Mock, call, patch

import nbt_optdebug_flash as core


def status(energy="00", extended="00", dtcs="5902ff"):
    return [
        (core.READ_ADS, "62f1860181"),
        (core.READ_ENERGY, "62100a" + energy),
        (core.READ_EXTMODE, "62100e" + extended),
        (core.READ_ACTIVE_DTCS, dtcs),
    ]


ACTIVE = "5902ff02630009"
EXT_SESSION = (core.EXT_SESSION, "5003012b01f4")
DEFAULT_SESSION = (core.DEFAULT_SESSION, "5001012b01f4")
CLEAR = [
    (core.READ_EXTMODE, "62100e00"),
    (core.READ_ENERGY, "62100a03"),
    (core.ENERGY_OFF, "71010f0c"),
    (core.READ_ENERGY, "62100a00"),
    (core.READ_EXTMODE, "62100e00"),
]
PREPARE = [
    EXT_SESSION,
    (core.READ_FTIMING, "6225040e100384000f000300"),
    (core.ENERGY_ON, "71010f0c"),
    (core.READ_ENERGY, "62100a03"),
    (core.DTC_OFF, "c502"),
]
ROLLBACK = [
    (core.READ_ADS, "62f1860385"),
    EXT_SESSION,
    (core.COMM_NORMAL, "6800"),
    (core.DTC_ON, "c501"),
]


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.log = []
        sleep = patch.object(core.time, "sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def replay(self, steps):
        h = Mock()
        h.request.side_effect = [
            bytes.fromhex(reply) if isinstance(reply, str) else reply for _, reply in steps
        ]
        # Also catch unexpected commands if the transport caught an exception.
        self.addCleanup(self.assertEqual, h.request.call_args_list,
                        [call(core.HU, request) for request, _ in steps])
        return h

    def attempt(self, h):
        return core.apply_flash(h, b"", reset_timeout=0, controller=None, lbn=None,
                                fingerprint=None, tester_id=None, log=self.log.append)

    def test_issue_6_comm_refused_and_energy_stuck_despite_session_01(self):
        h = self.replay([
            *status(), *PREPARE, (core.COMM_QUIET, "7f2822"),
            *ROLLBACK, *CLEAR[:2], (core.ENERGY_OFF, "7f3122"),
            DEFAULT_SESSION, *status("03", dtcs=ACTIVE),
        ])
        with self.assertRaisesRegex(core.HUStateError, "Cleanup failed"):
            self.attempt(h)
        self.assertIn("026300=active", self.log[-1])
        h.open.assert_called_once()

    def test_issue_3_extended_mode_refused_after_quiet_accepted(self):
        h = self.replay([
            *status(), *PREPARE, (core.COMM_QUIET, "6803"),
            (core.READ_RASS, "7f2231"), (core.EXT_SET_01, "7f3122"),
            *ROLLBACK, *CLEAR, DEFAULT_SESSION, *status(),
        ])
        self.assertFalse(self.attempt(h))
        h.open.assert_called_once()

    def test_refused_first_session_does_not_trigger_further_mode_changes(self):
        h = self.replay([*status(), (core.EXT_SESSION, "7f1022"), *status()])
        self.assertFalse(self.attempt(h))

    def test_automatic_cleanup_requires_both_controls_to_be_restored(self):
        for i, rejection in ((2, "7f2822"), (3, "7f8522")):
            steps = ROLLBACK.copy()
            steps[i] = (steps[i][0], rejection)
            h = self.replay([*steps, *CLEAR, DEFAULT_SESSION, *status()])
            self.assertFalse(core.teardown(h, self.log.append))

    def test_automatic_cleanup_checks_state_again_after_reset(self):
        h = self.replay([
            (core.READ_ADS, "62f18602"), (core.ACT_APP_MODE, "7101100f"),
            *ROLLBACK[1:], *CLEAR, (core.HARD_RESET, "5101"), *status(dtcs=ACTIVE),
        ])
        self.assertFalse(core.teardown(h, self.log.append))

    def test_cli_reports_failed_cleanup_and_closes_connection(self):
        with (patch.object(core.sys, "argv", ["tool", "--commit", "--host", "unused"]),
              patch.object(core, "HSFZ") as transport,
              patch.object(core, "load_blob", return_value=b""),
              patch.object(core, "_container_target", return_value=(None, None, False)),
              patch.object(core, "read_vin", return_value=None),
              patch.object(core, "apply_flash", side_effect=core.HUStateError("Cleanup failed")),
              patch("builtins.print")):
            with self.assertRaisesRegex(SystemExit, "Cleanup failed"):
                core.main()
            transport.return_value.open.return_value.close.assert_called_once()

    def test_preflight_is_read_only_on_active_fault_or_unknown_state(self):
        for steps in (status(dtcs=ACTIVE), status("03"), status(extended="01"),
                      status(dtcs="7f1911"), [(core.READ_ADS, "62f18602")]):
            with self.subTest(steps=steps):
                h = self.replay(steps)
                with self.assertRaisesRegex(core.HUStateError, "blocked"):
                    self.attempt(h)
                h.open.assert_not_called()

    def test_cleanup_failure_overrides_apparent_success(self):
        for result in (False, ConnectionError("lost")):
            with self.subTest(result=result), patch.object(core, "_apply_flash", return_value=True), \
                    patch.object(core, "teardown", side_effect=[result]) as cleanup:
                with self.assertRaisesRegex(core.HUStateError, "ISTA"):
                    self.attempt(self.replay(status()))
                cleanup.assert_called_once()

    def test_cleanup_once_on_exception(self):
        with patch.object(core, "_apply_flash", side_effect=TimeoutError), \
                patch.object(core, "teardown", return_value=True) as cleanup:
            with self.assertRaises(TimeoutError):
                self.attempt(self.replay(status()))
            cleanup.assert_called_once()

    def test_recovery_noop_when_normal_or_historical_fault_only(self):
        for dtcs in ("5902ff", "5902ff1234560102630008"):
            h = self.replay(status(dtcs=dtcs))
            self.assertTrue(core.exit_transport_mode(h, self.log.append))

    def test_recovery_refuses_programming_busy_unknown_and_incomplete_replies(self):
        for steps in (
            [(core.READ_ADS, "62f18602")],
            [(core.READ_ADS, "62f1860385"), *status("03")[1:]],
            [(core.READ_ADS, TimeoutError())],
            [(core.READ_ADS, "62f186")],
            [(core.READ_ADS, "62100a01")],
            status("03", dtcs="5902ff026300"),
            status("03", dtcs="590200"),
            status("03", dtcs="7f1912"),
            status("0300", dtcs=ACTIVE),
            status("ff", dtcs=ACTIVE),
            status("01"),
        ):
            with self.subTest(steps=steps):
                self.assertFalse(core.exit_transport_mode(self.replay(steps), self.log.append))

    def test_recovery_verifies_all_modes_on_fresh_connection_after_timeout(self):
        h = self.replay([
            *status("03", "01", ACTIVE), EXT_SESSION,
            (core.READ_EXTMODE, "62100e01"), (core.EXT_SET_OFF, "71011003"),
            *CLEAR, (core.HARD_RESET, "5101"),
            (core.READ_ADS, TimeoutError()), *status(),
        ])
        self.assertTrue(core.exit_transport_mode(h, self.log.append))
        self.assertEqual(h.open.call_count, 2)
        self.assertEqual(h.close.call_count, 2)

    def test_active_transport_fault_is_distinct_from_flash_energy(self):
        h = self.replay([
            *status(dtcs="5902ff1234560102630001"), EXT_SESSION,
            (core.READ_EXTMODE, "62100e00"), (core.READ_ENERGY, "62100a00"),
            *CLEAR[2:], (core.HARD_RESET, "5101"), *status(),
        ])
        self.assertTrue(core.exit_transport_mode(h, self.log.append))

    def test_recovery_never_forces_reset_when_energy_is_unconfirmed(self):
        for reply in ("7f3122", "71011003", "71", None):
            with self.subTest(reply=reply):
                h = self.replay([
                    *status("03"), EXT_SESSION, *CLEAR[:2], (core.ENERGY_OFF, reply),
                    DEFAULT_SESSION, *status("03"),
                ])
                self.assertFalse(core.exit_transport_mode(h, self.log.append))
        h = self.replay([
            *status("03"), EXT_SESSION, *CLEAR[:3], (core.READ_ENERGY, "62100a03"),
            DEFAULT_SESSION, *status("03"),
        ])
        self.assertFalse(core.exit_transport_mode(h, self.log.append))

    def test_session_01_after_reset_is_insufficient(self):
        for final in (status("03"), status(extended="01"), status(dtcs=ACTIVE)):
            with self.subTest(final=final):
                h = self.replay([
                    *status("03"), EXT_SESSION, *CLEAR, (core.HARD_RESET, "5101"), *final,
                ])
                self.assertFalse(core.exit_transport_mode(h, self.log.append))

    def test_failed_reset_reconnect_is_bounded_and_never_resends_reset(self):
        h = self.replay([*status("03"), EXT_SESSION, *CLEAR, (core.HARD_RESET, "5101")])
        h.open.side_effect = OSError("disconnected")
        with patch.object(core.time, "monotonic", side_effect=[0, 1, 26]):
            self.assertFalse(core.exit_transport_mode(h, self.log.append))
        h.open.assert_called_once()

    def test_ignore_unrelated_hsfz_replies(self):
        h = core.HSFZ("unused")
        h.s = Mock()
        h._recv_one = Mock(side_effect=[
            (2, core.HU, core.TESTER, b"ack"),
            (1, 0x10, core.TESTER, b"other ECU"),
            (1, core.HU, 0x11, b"other tester"),
            (1, core.HU, core.TESTER, bytes.fromhex("62100a03")),
        ])
        self.assertEqual(h.request(core.HU, core.READ_ENERGY), bytes.fromhex("62100a03"))


if __name__ == "__main__":
    unittest.main()
