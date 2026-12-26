"""Contrato de preview de radio; SIN audio, LMU ni interfaz Qt."""
import subprocess
import sys
import unittest
from dataclasses import FrozenInstanceError, replace

from stintoryx.radio.dispatcher import RadioCandidate, RadioFrame, RadioPolicy
from stintoryx.radio.preview import RadioPreview, RadioPreviewOutput, RadioPreviewTotals


def msg(event="e1", code="yellow_flag", *, source="safety", priority=100,
        at=1.0, verified=True, ttl=2.0):
    return RadioCandidate(event, code, source, priority, at,
                          "Aviso en español", "Warning in English", verified, ttl)


def frame(at=1.0, messages=(), *, session="s1", verified=True,
          driving=True, pit=False):
    return RadioFrame(at, session, verified, driving, pit, tuple(messages))


class RadioPreviewTests(unittest.TestCase):
    def test_one_decision_es(self):
        p = RadioPreview()
        r = p.step(frame(messages=[msg()]))
        self.assertIsInstance(r, RadioPreviewOutput)
        self.assertEqual((r.code, r.text, r.language), ("yellow_flag", "Aviso en español", "es-ES"))
        self.assertTrue(r.preview_only)

    def test_one_decision_en(self):
        r = RadioPreview().step(frame(messages=[msg()]), language="en-US")
        self.assertEqual(r.text, "Warning in English")

    def test_language_rejects_before_consuming(self):
        p = RadioPreview()
        with self.assertRaises(ValueError):
            p.step(frame(messages=[msg()]), language="fr-FR")
        self.assertEqual(p.totals().frames_processed, 0)
        self.assertIsNotNone(p.step(frame(messages=[msg()])))

    def test_invalid_language_types(self):
        for lang in (None, 3, [], True, "es", "en"):
            with self.subTest(lang=lang), self.assertRaises(ValueError):
                RadioPreview().step(frame(messages=[msg()]), language=lang)

    def test_priority_safety_over_strategy(self):
        items=[msg("strat","fuel",source="strategy",priority=50),msg()]
        r=RadioPreview().step(frame(messages=items))
        self.assertEqual(r.source,"safety")

    def test_priority_does_not_depend_order(self):
        a=msg("strat","fuel",source="strategy",priority=50)
        b=msg()
        r1=RadioPreview().step(frame(messages=(a,b)))
        r2=RadioPreview().step(frame(messages=(b,a)))
        self.assertEqual(r1.code,r2.code)

    def test_flags_from_policy_hud_only(self):
        r=RadioPreview(RadioPolicy(voice_enabled=False)).step(frame(messages=[msg()]))
        self.assertFalse(r.voice_would_speak)
        self.assertTrue(r.hud_would_display)

    def test_flags_from_policy_voice_only_no_audio(self):
        r=RadioPreview(RadioPolicy(display_enabled=False)).step(frame(messages=[msg()]))
        self.assertTrue(r.voice_would_speak)
        self.assertFalse(r.hud_would_display)
        self.assertTrue(r.preview_only)

    def test_both_disabled_no_decision(self):
        p=RadioPreview(RadioPolicy(voice_enabled=False,display_enabled=False))
        self.assertIsNone(p.step(frame(messages=[msg()])))
        self.assertEqual(p.totals().frames_without_output,1)

    def test_unverified_frame_never_emits(self):
        p=RadioPreview()
        self.assertIsNone(p.step(frame(messages=[msg()],verified=False)))
        self.assertEqual(p.totals().decisions,0)

    def test_unverified_candidate_never_emits(self):
        self.assertIsNone(RadioPreview().step(frame(messages=[msg(verified=False)])))

    def test_expired_candidate_never_emits(self):
        self.assertIsNone(RadioPreview().step(frame(at=4,messages=[msg()])))

    def test_future_candidate_never_emits(self):
        self.assertIsNone(RadioPreview().step(frame(at=1,messages=[msg(at=2)])))

    def test_same_event_deduplicated(self):
        p=RadioPreview()
        self.assertIsNotNone(p.step(frame(messages=[msg()])))
        self.assertIsNone(p.step(frame(at=1.5,messages=[msg()])))
        self.assertEqual(p.totals().decisions,1)

    def test_no_backlog_after_priority(self):
        p=RadioPreview()
        self.assertEqual(p.step(frame(messages=[msg(),msg("fuel","fuel",source="strategy",priority=40)])).source,"safety")
        self.assertIsNone(p.step(frame(at=2,messages=[])))

    def test_gap_for_nonurgent(self):
        p=RadioPreview()
        p.step(frame(messages=[msg()]))
        self.assertIsNone(p.step(frame(at=1.1,messages=[msg("b","fuel",source="strategy",priority=40,at=1.1)])))

    def test_safety_can_preempt_regular_gap(self):
        p=RadioPreview()
        p.step(frame(messages=[msg("a","fuel",source="strategy",priority=40)]))
        self.assertIsNotNone(p.step(frame(at=1.2,messages=[msg("b",at=1.2)])))

    def test_pit_restricts_non_safety(self):
        p=RadioPreview()
        self.assertIsNone(p.step(frame(pit=True,messages=[msg("a","fuel",source="strategy",priority=40)])))

    def test_coaching_silent_default(self):
        self.assertIsNone(RadioPreview().step(frame(messages=[msg("a","braking",source="coaching",priority=20)])))

    def test_paused_resets(self):
        p=RadioPreview()
        self.assertIsNotNone(p.step(frame(messages=[msg()])))
        self.assertIsNone(p.step(frame(at=1.2,driving=False)))
        self.assertIsNotNone(p.step(frame(at=1.3,messages=[msg(at=1.3)])))

    def test_session_change_resets_dedupe(self):
        p=RadioPreview()
        p.step(frame(messages=[msg()]))
        self.assertIsNotNone(p.step(frame(at=2,session="s2",messages=[msg(at=2)])))

    def test_counters_by_source(self):
        p=RadioPreview()
        p.step(frame(messages=[msg()]))
        p.step(frame(at=2,messages=[]))
        p.step(frame(at=4,messages=[msg("b","fuel",source="strategy",priority=40,at=4)]))
        summary=p.totals()
        self.assertIsInstance(summary,RadioPreviewTotals)
        self.assertEqual((summary.frames_processed, summary.decisions, summary.frames_without_output),(3,2,1))
        self.assertEqual(dict(summary.by_source)["safety"],1)
        self.assertEqual(dict(summary.by_source)["strategy"],1)
        self.assertEqual(len(summary.by_source),5)

    def test_reset_clears_all_counters(self):
        p=RadioPreview()
        p.step(frame(messages=[msg()]))
        p.reset()
        self.assertEqual(p.totals().decisions,0)
        self.assertIsNotNone(p.step(frame(messages=[msg()])))

    def test_output_immutable(self):
        out=RadioPreview().step(frame(messages=[msg()]))
        with self.assertRaises(FrozenInstanceError):
            out.text="modified"

    def test_invalid_frame_does_not_count(self):
        p=RadioPreview()
        with self.assertRaises(ValueError):
            p.step(frame(messages=[replace(msg(),priority=101)]))
        self.assertEqual(p.totals().frames_processed,0)

    def test_unknown_frame_type_rejected(self):
        with self.assertRaises(TypeError):
            RadioPreview().step("nonsense")

    def test_demo_runs_offline(self):
        r=subprocess.run([sys.executable,"-B","-m","stintoryx.radio.demo_preview"],capture_output=True,text=True,timeout=6)
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertIn("SIMULACION LOCAL",r.stdout)
        self.assertIn("audio real: NUNCA",r.stdout)
        self.assertIn("decisiones: 2",r.stdout)


if __name__ == "__main__":
    unittest.main()
