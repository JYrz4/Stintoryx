"""Pruebas sin LMU, audio ni PySide6."""
import unittest
from dataclasses import replace

from stintoryx.radio import (RadioCandidate, RadioDecision, RadioDispatcher, RadioFrame,
                        RadioPolicy)


def m(code="yellow_flag", *, event_id="a", source="safety", priority=100,
      t=1.0, verified=True, ttl=2.0):
    return RadioCandidate(event_id, code, source, priority, t, "Aviso de prueba", "Test alert", verified, ttl)


def f(t=1.0, messages=(), *, session="s", verified=True, driving=True, pit=False):
    return RadioFrame(t, session, verified, driving, pit, tuple(messages))


class BasicTests(unittest.TestCase):
    def test_empty(self):
        self.assertIsNone(RadioDispatcher().process(f()))

    def test_one_message(self):
        d=RadioDispatcher().process(f(messages=[m()]))
        self.assertIsInstance(d, RadioDecision)
        self.assertEqual(d.code, "yellow_flag")
        self.assertTrue(d.speak)
        self.assertTrue(d.display)

    def test_highest_priority_wins(self):
        d=RadioDispatcher().process(f(messages=[m("car_left",event_id="left",source="traffic",priority=80),m()]))
        self.assertEqual(d.code,"yellow_flag")

    def test_safety_tie_wins(self):
        d=RadioDispatcher().process(f(messages=[m("car_left",event_id="l",source="traffic",priority=90),m(priority=90)]))
        self.assertEqual(d.code,"yellow_flag")

    def test_input_order_does_not_change_winner(self):
        a=m("stopped_ahead",event_id="a",priority=100)
        b=m("yellow_flag",event_id="b",priority=100)
        self.assertEqual(RadioDispatcher().process(f(messages=[a,b])).event_id,
                         RadioDispatcher().process(f(messages=[b,a])).event_id)

    def test_latest_equal_source_wins(self):
        a=m("yellow_flag",event_id="a",t=1)
        b=m("stopped_ahead",event_id="b",t=1.2)
        self.assertEqual(RadioDispatcher().process(f(t=1.2,messages=[a,b])).event_id,"b")

    def test_only_one_each_cycle(self):
        self.assertIsInstance(RadioDispatcher().process(f(messages=[m(),m("stopped_ahead",event_id="b")])),RadioDecision)

    def test_no_queue(self):
        d=RadioDispatcher()
        self.assertEqual(d.process(f(messages=[m(),m("car_left",event_id="b",source="traffic",priority=80)])).code,"yellow_flag")
        self.assertIsNone(d.process(f(t=1.1)))

    def test_strategy_lower_than_safety(self):
        d=RadioDispatcher().process(f(messages=[m(),m("fuel",event_id="b",source="strategy",priority=55)]))
        self.assertEqual(d.code,"yellow_flag")

    def test_multiclass_lower_than_lateral(self):
        d=RadioDispatcher().process(f(messages=[m("multi",event_id="a",source="multiclass",priority=55),m("car_left",event_id="b",source="traffic",priority=80)]))
        self.assertEqual(d.code,"car_left")

    def test_nonurgent_gap(self):
        d=RadioDispatcher()
        self.assertIsNotNone(d.process(f(messages=[m("car_left",source="traffic",priority=80)])))
        self.assertIsNone(d.process(f(t=1.5,messages=[m("car_right",event_id="b",source="traffic",priority=80,t=1.5)])))
        self.assertIsNotNone(d.process(f(t=3.0,messages=[m("car_right",event_id="b",source="traffic",priority=80,t=3)])))

    def test_urgent_preempts_nonurgent_gap(self):
        d=RadioDispatcher()
        self.assertIsNotNone(d.process(f(messages=[m("multi",source="multiclass",priority=55)])))
        self.assertIsNotNone(d.process(f(t=1.1,messages=[m(event_id="urgent",t=1.1)])))

    def test_two_urgent_respect_urgent_gap(self):
        d=RadioDispatcher()
        self.assertIsNotNone(d.process(f(messages=[m()])))
        self.assertIsNone(d.process(f(t=1.1,messages=[m("stopped_ahead",event_id="b",t=1.1)])))
        self.assertIsNotNone(d.process(f(t=1.4,messages=[m("stopped_ahead",event_id="b",t=1.4)])))

    def test_traffic_priority_90_can_bypass_gap(self):
        d=RadioDispatcher()
        self.assertIsNotNone(d.process(f(messages=[m("x",source="traffic",priority=80)])))
        self.assertIsNotNone(d.process(f(t=1.1,messages=[m("three_wide",event_id="b",source="traffic",priority=90,t=1.1)])))

    def test_strategy_cannot_bypass_gap(self):
        d=RadioDispatcher()
        self.assertIsNotNone(d.process(f(messages=[m("fuel",source="strategy",priority=60)])))
        self.assertIsNone(d.process(f(t=1.1,messages=[m("pit",source="strategy",event_id="b",priority=60,t=1.1)])))

    def test_same_event_id_not_reannounced(self):
        d=RadioDispatcher()
        self.assertIsNotNone(d.process(f(messages=[m()])))
        self.assertIsNone(d.process(f(t=4.0,messages=[m(t=4.0)])))

    def test_distinct_events_same_code_can_alert(self):
        d=RadioDispatcher()
        self.assertIsNotNone(d.process(f(messages=[m()])))
        self.assertIsNotNone(d.process(f(t=4.0,messages=[m(event_id="b",t=4.0)])))

    def test_event_id_scoped_by_session(self):
        d=RadioDispatcher()
        self.assertIsNotNone(d.process(f(messages=[m()])))
        self.assertIsNotNone(d.process(f(t=1.1,session="another",messages=[m(t=1.1)])))

    def test_out_of_order_frames_not_consumed(self):
        d=RadioDispatcher()
        self.assertIsNotNone(d.process(f(t=2,messages=[m(t=2)])))
        self.assertIsNone(d.process(f(t=1.5,messages=[m(event_id="b",t=1.5)])))
        self.assertIsNone(d.process(f(t=2,messages=[m(event_id="b",t=2)])))

    def test_long_gap_clears_duplicated_ids(self):
        d=RadioDispatcher()
        self.assertIsNotNone(d.process(f(messages=[m()])))
        self.assertIsNotNone(d.process(f(t=10,messages=[m(t=10)])))

    def test_unverified_frame_resets(self):
        d=RadioDispatcher()
        self.assertIsNotNone(d.process(f(messages=[m()])))
        self.assertIsNone(d.process(f(t=1.2,verified=False,messages=[m(t=1.2)])))
        self.assertIsNotNone(d.process(f(t=1.3,messages=[m(t=1.3)])))

    def test_paused_frame_resets(self):
        d=RadioDispatcher()
        self.assertIsNotNone(d.process(f(messages=[m()])))
        self.assertIsNone(d.process(f(t=1.2,driving=False)))
        self.assertIsNotNone(d.process(f(t=1.3,messages=[m(t=1.3)])))

    def test_in_pit_only_safety(self):
        d=RadioDispatcher().process(f(pit=True,messages=[m("car_left",source="traffic",priority=80),m("yellow_flag",event_id="b")]))
        self.assertEqual(d.code,"yellow_flag")

    def test_in_pit_traffic_silent(self):
        self.assertIsNone(RadioDispatcher().process(f(pit=True,messages=[m("car_left",source="traffic",priority=80)])))

    def test_coaching_silent_by_default(self):
        self.assertIsNone(RadioDispatcher().process(f(messages=[m("brake",source="coaching",priority=20)])))

    def test_coaching_opt_in(self):
        d=RadioDispatcher(RadioPolicy(allow_coaching_while_driving=True))
        self.assertIsNotNone(d.process(f(messages=[m("brake",source="coaching",priority=20)])))

    def test_voice_disabled_hud_allowed(self):
        d=RadioDispatcher(RadioPolicy(voice_enabled=False))
        x=d.process(f(messages=[m()]))
        self.assertFalse(x.speak)
        self.assertTrue(x.display)

    def test_hud_disabled_voice_allowed(self):
        d=RadioDispatcher(RadioPolicy(display_enabled=False))
        x=d.process(f(messages=[m()]))
        self.assertTrue(x.speak)
        self.assertFalse(x.display)

    def test_both_disabled(self):
        d=RadioDispatcher(RadioPolicy(display_enabled=False, voice_enabled=False))
        self.assertIsNone(d.process(f(messages=[m()])))

    def test_disabled_policy(self):
        d=RadioDispatcher(RadioPolicy(enabled=False))
        self.assertIsNone(d.process(f(messages=[m()])))

    def test_stale_discarded(self):
        self.assertIsNone(RadioDispatcher().process(f(t=4,messages=[m()])))

    def test_expiry_boundary_discarded(self):
        self.assertIsNone(RadioDispatcher().process(f(t=3,messages=[m()])))

    def test_future_discarded(self):
        self.assertIsNone(RadioDispatcher().process(f(t=1,messages=[m(t=1.01)])))

    def test_unverified_msg_discarded(self):
        self.assertIsNone(RadioDispatcher().process(f(messages=[m(verified=False)])))

    def test_fresh_candidate_preferred_when_stale_high(self):
        x=RadioDispatcher().process(f(t=4,messages=[m(),m("fuel",event_id="b",source="strategy",priority=50,t=4)]))
        self.assertEqual(x.code,"fuel")

    def test_memory_prunes_old_records(self):
        d=RadioDispatcher(RadioPolicy(memory_duration_s=3,max_ttl_s=2))
        d.process(f(messages=[m()]))
        d.process(f(t=3,messages=[m("x",event_id="b",source="traffic",priority=80,t=3)]))
        d.process(f(t=4.1,messages=[m("x",event_id="c",source="traffic",priority=80,t=4.1)]))
        self.assertNotIn("a",d._emitted_ids)


class ValidationTests(unittest.TestCase):
    def test_malformed_context_does_not_change_state(self):
        d=RadioDispatcher()
        d.process(f(t=1,messages=[m()]))
        with self.assertRaises(ValueError): d.process(f(t=1.1,messages=[replace(m(),source="INVALID")]))
        self.assertEqual(d._last_frame_s,1)

    def test_non_frame(self):
        with self.assertRaises(TypeError): RadioDispatcher().process(None)

    def test_bad_frame_times(self):
        for value in (-1,float("nan"),float("inf"),True,"1"):
            with self.subTest(value=value),self.assertRaises(ValueError): RadioDispatcher().process(f(t=value))

    def test_bad_session(self):
        for value in ("", " ", "a\n", "a"*129, None):
            with self.subTest(value=value),self.assertRaises(ValueError): RadioDispatcher().process(f(session=value))

    def test_bad_context_flags(self):
        for name in ("source_verified","driving","in_pit_lane"):
            with self.subTest(name=name),self.assertRaises(ValueError):
                RadioDispatcher().process(replace(f(),**{name:None}))

    def test_non_tuple_candidates(self):
        with self.assertRaises(ValueError): RadioDispatcher().process(replace(f(),messages=[m()]))

    def test_candidates_limit(self):
        with self.assertRaises(ValueError): RadioDispatcher().process(f(messages=[m()]*33))

    def test_bad_message_type(self):
        with self.assertRaises(ValueError): RadioDispatcher().process(f(messages=["hi"]))

    def test_bad_event_id(self):
        for value in ("", " ", "a\n", "a"*129, None):
            with self.subTest(value=value),self.assertRaises(ValueError): RadioDispatcher().process(f(messages=[replace(m(),event_id=value)]))

    def test_bad_code(self):
        for value in ("", "Hello", "a space", "a\n", "a"*65, None):
            with self.subTest(value=value),self.assertRaises(ValueError): RadioDispatcher().process(f(messages=[replace(m(),code=value)]))

    def test_bad_source(self):
        for value in ("unknown",None,[],"MULTICLASS"):
            with self.subTest(value=value),self.assertRaises(ValueError): RadioDispatcher().process(f(messages=[replace(m(),source=value)]))

    def test_bad_priority(self):
        for value in (-1,101,True,1.3,None):
            with self.subTest(value=value),self.assertRaises(ValueError): RadioDispatcher().process(f(messages=[replace(m(),priority=value)]))

    def test_source_priority_cap(self):
        for source,priority in (("traffic",91),("multiclass",61),("strategy",80),("coaching",40)):
            with self.subTest(source=source),self.assertRaises(ValueError):
                RadioDispatcher().process(f(messages=[m(source=source,priority=priority)]))

    def test_bad_issued_at(self):
        for value in (float("nan"),float("inf"),-1,True,None):
            with self.subTest(value=value),self.assertRaises(ValueError): RadioDispatcher().process(f(messages=[replace(m(),issued_at_s=value)]))

    def test_bad_ttl(self):
        for value in (float("nan"),float("inf"),-1,0,True,None,6):
            with self.subTest(value=value),self.assertRaises(ValueError): RadioDispatcher().process(f(messages=[replace(m(),ttl_s=value)]))

    def test_bad_verification_flag(self):
        with self.assertRaises(ValueError): RadioDispatcher().process(f(messages=[replace(m(),verified="yes")]))

    def test_bad_text(self):
        for value in ("", " ", "a\n", "a"*181, None):
            with self.subTest(value=value),self.assertRaises(ValueError): RadioDispatcher().process(f(messages=[replace(m(),message_es=value)]))

    def test_bad_text_en(self):
        with self.assertRaises(ValueError): RadioDispatcher().process(f(messages=[replace(m(),message_en="x\x00")]))

    def test_invalid_policy_times(self):
        for name,value in (("minimum_gap_s",0),("urgent_gap_s",0),("max_frame_gap_s",0),
                           ("max_ttl_s",0),("memory_duration_s",-1),
                           ("urgent_gap_s",float("nan"))):
            with self.subTest(name=name),self.assertRaises(ValueError): RadioPolicy(**{name:value})

    def test_invalid_policy_count(self):
        for name,value in (("urgent_priority",True),("urgent_priority",101),("max_messages_per_frame",0),("max_text_length",501)):
            with self.subTest(name=name),self.assertRaises(ValueError): RadioPolicy(**{name:value})

    def test_invalid_policy_flags(self):
        with self.assertRaises(ValueError): RadioPolicy(enabled="yes")

    def test_incompatible_policy(self):
        with self.assertRaises(ValueError): RadioPolicy(urgent_gap_s=4,minimum_gap_s=2)
        with self.assertRaises(ValueError): RadioPolicy(memory_duration_s=1,max_ttl_s=2)

    def test_custom_max_messages(self):
        d=RadioDispatcher(RadioPolicy(max_messages_per_frame=2))
        with self.assertRaises(ValueError): d.process(f(messages=[m()]*3))

    def test_reset(self):
        d=RadioDispatcher()
        d.process(f(messages=[m()]))
        d.reset()
        self.assertIsNotNone(d.process(f(messages=[m()])))


if __name__=="__main__": unittest.main()
