"""Focused synthetic tests for Race Engineer history summaries."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from stintoryx.sessions.history import HistoryStore
from stintoryx.sessions.models import Identity, LapRecord, Note, Session, SetupTrial, SourceRef, new_id
from stintoryx.sessions.reports import recent_summaries, summarize_laps, summarize_session


class LapSummaryTests(unittest.TestCase):
    def setUp(self):
        self.sid = new_id()

    def _lap(self, number, status="unverified", seconds=None):
        return LapRecord(self.sid, number, status, seconds)

    def test_empty_has_no_synthetic_times(self):
        x = summarize_laps([])
        self.assertEqual((x.recorded, x.coverage), (0, "no_records"))
        self.assertIsNone(x.best_seconds)
        self.assertIsNone(x.average_seconds)
        self.assertIsNone(x.first_number)

    def test_partial_and_unverified_have_no_times(self):
        x = summarize_laps([self._lap(2, "partial"), self._lap(5)])
        self.assertEqual((x.partial, x.unverified, x.recorded), (1, 1, 2))
        self.assertEqual((x.first_number, x.last_number), (2, 5))
        self.assertEqual(x.coverage, "no_complete_records")
        self.assertIsNone(x.average_seconds)

    def test_complete_laps_statistics(self):
        x = summarize_laps([self._lap(3,"verified_complete",95.0), self._lap(1,"verified_complete",100.0), self._lap(2,"verified_complete",90.0)])
        self.assertEqual((x.best_seconds, x.best_lap_number, x.worst_seconds), (90.0,2,100.0))
        self.assertEqual((x.average_seconds,x.median_seconds), (95.0,95.0))
        self.assertEqual(x.coverage, "all_records_marked_complete")

    def test_mixed_only_uses_complete_for_average(self):
        x = summarize_laps([self._lap(1, "verified_complete", 99.4),self._lap(2,"partial")])
        self.assertAlmostEqual(x.average_seconds,99.4)
        self.assertEqual(x.coverage,"mixed_records")

    def test_equal_fastest_prefers_earlier_lap(self):
        x = summarize_laps([self._lap(8,"verified_complete", 99),self._lap(2,"verified_complete",99)])
        self.assertEqual(x.best_lap_number,2)

    def test_lap_gap_is_not_mistaken_for_record_count(self):
        x = summarize_laps([self._lap(3,"verified_complete",101),self._lap(9,"verified_complete",98)])
        self.assertEqual(x.recorded,2)
        self.assertEqual((x.first_number,x.last_number),(3,9))

    def test_duplicate_lap_number_rejected(self):
        with self.assertRaises(ValueError):
            summarize_laps([self._lap(1),self._lap(1)])

    def test_cross_session_laps_rejected(self):
        with self.assertRaises(ValueError):
            summarize_laps([self._lap(1), LapRecord(new_id(), 2)])

    def test_wrong_lap_type_rejected(self):
        with self.assertRaises(TypeError):
            summarize_laps([1])

    def test_single_complete_time(self):
        x = summarize_laps([self._lap(1,"verified_complete",12)])
        self.assertEqual((x.best_seconds,x.average_seconds,x.median_seconds), (12,12,12))


class SessionSummaryTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.dbfile = Path(self.folder.name)/"manual_history.sqlite"
        self.store = HistoryStore(self.dbfile)
        self.sid = new_id()

    def _create(self, *, car=None, track=None, kind="practice", started_at="2026-11-04T09:00:00+00:00"):
        s=Session(self.sid,car or Identity(),track or Identity(),kind,started_at)
        self.store.add_session(s)
        return s

    def test_missing_returns_none_and_does_not_create_data(self):
        self.assertIsNone(summarize_session(self.store,self.sid))
        self.assertEqual(recent_summaries(self.store),())

    def test_unknown_identity_not_fabricated(self):
        self._create()
        x=summarize_session(self.store,self.sid)
        self.assertEqual(x.session.car,Identity())
        self.assertEqual(x.session.track,Identity())
        self.assertEqual(x.laps.coverage,"no_records")

    def test_manual_labels_preserve_origin(self):
        self._create(car=Identity("Vehicle A","user"),track=Identity("Circuit A","user"))
        x=summarize_session(self.store,self.sid)
        self.assertEqual(x.session.car.origin,"user")
        self.assertEqual(x.session.track.label,"Circuit A")

    def test_roundtrip_counts_and_sources(self):
        self._create()
        self.store.add_lap(LapRecord(self.sid,1,"verified_complete",102.5))
        self.store.add_lap(LapRecord(self.sid,2,"partial"))
        self.store.add_source(SourceRef(self.sid,"source:abcdef1234","xml"))
        self.store.add_source(SourceRef(self.sid,"source:abcdef5678","manual"))
        self.store.add_note(Note(new_id(),self.sid,"feedback","Ligero sobreviraje"))
        self.store.add_trial(SetupTrial(new_id(),self.sid,("AeroFront",),False,"Subviraje","Sin datos"))
        x=summarize_session(self.store,self.sid)
        self.assertEqual((x.laps.recorded,x.laps.marked_complete,x.laps.partial), (2,1,1))
        self.assertEqual((x.notes_count,x.setup_trials_count,x.sources_count), (1,1,2))
        self.assertEqual(x.source_kinds,("manual","xml"))
        self.assertEqual(x.laps.best_seconds,102.5)

    def test_unverified_laps_not_counted_as_times(self):
        self._create()
        self.store.add_lap(LapRecord(self.sid,1,"unverified"))
        x=summarize_session(self.store,self.sid)
        self.assertEqual(x.laps.unverified,1)
        self.assertIsNone(x.laps.best_seconds)
        self.assertEqual(x.laps.coverage,"no_complete_records")

    def test_results_survive_database_reopen(self):
        self._create()
        other=HistoryStore(self.dbfile)
        self.assertEqual(summarize_session(other,self.sid).session.session_id,self.sid)

    def test_recent_summaries_order(self):
        self._create(started_at="2026-11-02T10:00:00+00:00")
        sid2=new_id()
        self.store.add_session(Session(sid2, started_at="2026-11-03T10:00:00+00:00"))
        self.assertEqual([x.session.session_id for x in recent_summaries(self.store)], [sid2,self.sid])

    def test_recent_limit(self):
        self._create()
        sid2=new_id()
        self.store.add_session(Session(sid2))
        self.assertEqual(len(recent_summaries(self.store,limit=1)),1)

    def test_invalid_limit_rejected(self):
        with self.assertRaises(ValueError):
            recent_summaries(self.store,limit=0)

    def test_store_type_rejected(self):
        with self.assertRaises(TypeError):
            summarize_session(None,self.sid)
        with self.assertRaises(TypeError):
            recent_summaries(None)

    def test_summary_does_not_mutate_database(self):
        self._create()
        before=self.dbfile.read_bytes()
        summarize_session(self.store,self.sid)
        self.assertEqual(self.dbfile.read_bytes(),before)

    def test_missing_session_identity_validation(self):
        with self.assertRaises(ValueError):
            summarize_session(self.store,"not-a-uuid")

if __name__ == "__main__":
    unittest.main()
