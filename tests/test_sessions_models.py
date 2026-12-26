"""Datos sintéticos: no valida LMU ni el checkout local de NEXO."""
from __future__ import annotations

import math
import unittest
from dataclasses import replace

from stintoryx.sessions import (
    Identity, LapRecord, ModelError, Note, Session, SetupTrial, SourceRef,
    new_id, validate_source_key,
)

S1 = "11111111-1111-4111-8111-111111111111"
S2 = "22222222-2222-4222-8222-222222222222"


def mk_session(**kwargs):
    return replace(Session(S1), **kwargs)


class IdentityTests(unittest.TestCase):
    def test_unknown_is_safe_default(self):
        self.assertEqual(Identity(), Identity(None, "unknown"))

    def test_user_confirmed_fuji_not_verified_internal(self):
        track = Identity("Fuji", "user")
        self.assertEqual(track.origin, "user")
        self.assertNotEqual(track.origin, "internal")

    def test_folder_is_not_internal(self):
        self.assertEqual(Identity("Road Atlanta", "folder").origin, "folder")

    def test_internal_label(self):
        self.assertEqual(Identity("Ferrari 499P", "internal").label, "Ferrari 499P")

    def test_unknown_cannot_claim_label(self):
        with self.assertRaises(ModelError):
            Identity("Fuji", "unknown")

    def test_known_origin_requires_label(self):
        for origin in ("internal", "folder", "user"):
            with self.subTest(origin=origin), self.assertRaises(ModelError):
                Identity(None, origin)

    def test_rejects_unsupported_origin(self):
        with self.assertRaises(ModelError):
            Identity("Fuji", "url")

    def test_rejects_control_characters(self):
        with self.assertRaises(ModelError):
            Identity("Fuji\nprivate", "user")

    def test_rejects_overlong_label(self):
        with self.assertRaises(ModelError):
            Identity("x" * 181, "user")


class SessionModelTests(unittest.TestCase):
    def test_unique_id_format(self):
        self.assertNotEqual(new_id(), new_id())
        self.assertEqual(len(new_id()), 36)

    def test_default_session_does_not_invent_identity(self):
        obj = Session(S1)
        self.assertEqual(obj.car.origin, "unknown")
        self.assertEqual(obj.track.origin, "unknown")
        self.assertEqual(obj.kind, "unknown")

    def test_rejects_bad_uuid(self):
        for value in ("x", "", "1111", "C:\\private\\setup.svm"):
            with self.subTest(value=value), self.assertRaises(ModelError):
                Session(value)

    def test_rejects_unsupported_kind(self):
        with self.assertRaises(ModelError):
            mk_session(kind="qualify")

    def test_timezone_is_mandatory(self):
        with self.assertRaises(ModelError):
            mk_session(started_at="2026-11-03T13:00:00")

    def test_utc_timezone_accepted(self):
        self.assertEqual(mk_session(started_at="2026-11-03T12:00:00Z").kind, "unknown")

    def test_end_must_not_precede_start(self):
        with self.assertRaises(ModelError):
            mk_session(started_at="2026-11-03T12:00:00Z", ended_at="2026-11-03T11:59:59Z")

    def test_timezone_offsets_are_compared_as_instants(self):
        mk_session(started_at="2026-11-03T13:00:00+01:00", ended_at="2026-11-03T12:30:00Z")

    def test_end_requires_start(self):
        with self.assertRaises(ModelError):
            mk_session(ended_at="2026-11-03T13:00:00Z")

    def test_rejects_wrong_identity_type(self):
        with self.assertRaises(ModelError):
            mk_session(track="Fuji")


class SourceModelTests(unittest.TestCase):
    def test_opaque_id_accepted(self):
        s = SourceRef(S1, "sha256:" + "a" * 64, "duckdb")
        self.assertEqual(s.kind, "duckdb")

    def test_no_path_identifiers(self):
        for value in ("X:/fixtures/record.xml", "/tmp/record.xml", "../private.xml", "x.svm"):
            with self.subTest(value=value), self.assertRaises(ModelError):
                validate_source_key(value)

    def test_short_or_long_rejected(self):
        for value in ("abc", "a" * 129):
            with self.subTest(value=value), self.assertRaises(ModelError):
                validate_source_key(value)

    def test_source_kind_whitelist(self):
        with self.assertRaises(ModelError):
            SourceRef(S1, "source:foo123", "pc-telemetry")

    def test_same_name_can_be_distinct_by_source_key(self):
        self.assertNotEqual(SourceRef(S1, "fuji:abcdef12", "svm"), SourceRef(S1, "atlanta:abcde12", "svm"))


class LapTests(unittest.TestCase):
    def test_unknown_lap_has_no_time(self):
        self.assertIsNone(LapRecord(S1, 1).duration_s)

    def test_partial_lap_has_no_time(self):
        self.assertEqual(LapRecord(S1, 1, "partial").status, "partial")

    def test_verified_lap_requires_time(self):
        with self.assertRaises(ModelError):
            LapRecord(S1, 1, "verified_complete")

    def test_partial_lap_cannot_have_time(self):
        with self.assertRaises(ModelError):
            LapRecord(S1, 1, "partial", 90.0)

    def test_verified_positive_time(self):
        self.assertEqual(LapRecord(S1, 2, "verified_complete", 90.25).duration_s, 90.25)

    def test_nan_inf_bool_and_zero_rejected(self):
        for value in (0, -1, True, float("nan"), float("inf"), -float("inf")):
            with self.subTest(value=value), self.assertRaises(ModelError):
                LapRecord(S1, 2, "verified_complete", value)

    def test_lap_number_rejects_bool(self):
        with self.assertRaises(ModelError):
            LapRecord(S1, True)

    def test_lap_number_bounds(self):
        for value in (-1, 0, 10001):
            with self.subTest(value=value), self.assertRaises(ModelError):
                LapRecord(S1, value)


class TrialTests(unittest.TestCase):
    def make_trial(self, **kw):
        return replace(SetupTrial(S2, S1, ("RearWingSetting",), True, "Inestable", "Mejora"), **kw)

    def test_controlled_requires_one_verified_internal_difference(self):
        self.assertTrue(self.make_trial().controlled_single_change)

    def test_two_differences_not_controlled(self):
        self.assertFalse(self.make_trial(changed_internal_keys=("RearWingSetting", "RearAntiSwaySetting")).controlled_single_change)

    def test_unverified_comparison_not_controlled(self):
        self.assertFalse(self.make_trial(diff_verified=False).controlled_single_change)

    def test_no_difference_not_controlled(self):
        self.assertFalse(self.make_trial(changed_internal_keys=()).controlled_single_change)

    def test_duplicate_key_rejected(self):
        with self.assertRaises(ModelError):
            self.make_trial(changed_internal_keys=("Wing", "Wing"))

    def test_invalid_key_rejected(self):
        with self.assertRaises(ModelError):
            self.make_trial(changed_internal_keys=("../private",))

    def test_bad_verification_type_rejected(self):
        with self.assertRaises(ModelError):
            self.make_trial(diff_verified="yes")

    def test_decision(self):
        self.assertEqual(self.make_trial(decision="revert").decision, "revert")

    def test_reject_bad_decision(self):
        with self.assertRaises(ModelError):
            self.make_trial(decision="best")

    def test_note_capped(self):
        with self.assertRaises(ModelError):
            Note(new_id(), S1, "feedback", "a" * 2001)


if __name__ == "__main__":
    unittest.main()

class DateNormalizationTests(unittest.TestCase):
    def test_offset_normalizes_to_utc(self):
        s = Session(S1, started_at="2026-11-03T13:00:00+01:00")
        self.assertEqual(s.started_at, "2026-11-03T12:00:00+00:00")

    def test_z_and_utc_equal_in_canonical_model(self):
        a = Session(S1, started_at="2026-11-03T12:00:00Z")
        b = Session(S1, started_at="2026-11-03T13:00:00+01:00")
        self.assertEqual(a, b)
