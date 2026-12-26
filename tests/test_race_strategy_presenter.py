"""Strategy presenter and Qt integration against the local NEXO core."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import sys
import tempfile
import unittest
from dataclasses import asdict

ROOT = Path(__file__).resolve().parents[1]

from stintoryx.ui.widgets.race_strategy_presenter import FormInputError, build_view, format_quantity
from stintoryx.ui.i18n import CATALOGS, translate, current_language, set_current_language
MESSAGES = {lang: {k.removeprefix("race_strategy."): v for k, v in catalog.items()
                  if k.startswith("race_strategy.")} for lang, catalog in CATALOGS.items()}


def preview_translate(language, key):
    return translate(language, "race_strategy." + key)


def example(**kw) -> dict[str, str]:
    result = {
        "race_mode": "laps", "race_laps": "25", "duration_minutes": "60",
        "average_lap_seconds": "120", "fuel_l_per_lap": "3",
        "fuel_stint_budget_l": "50", "fuel_reserve_l": "5",
        "formation_laps": "0", "safety_laps": "0", "tyre_stint_limit_laps": "",
        "nrg_status": "unknown", "nrg_pct_per_lap": "5",
        "nrg_stint_budget_pct": "100", "nrg_reserve_pct": "0",
        "fuel_better_pct": "20", "fuel_worse_pct": "20",
        "nrg_better_pct": "0", "nrg_worse_pct": "0",
    }
    result.update(kw)
    return result


class PresenterTests(unittest.TestCase):
    def test_manual_reference_known_from_windows(self):
        view = build_view(example())
        self.assertEqual(view.status_key, "plan_partial")
        self.assertEqual(view.total_budgeted_laps, 25)
        self.assertEqual([s.fuel_l_per_lap for s in view.scenarios], [2.4, 3.0, 3.6])
        self.assertEqual([s.max_stint_laps for s in view.scenarios], [18, 15, 12])
        self.assertEqual([s.pit_stops for s in view.scenarios], [1, 1, 2])
        self.assertIn("nrg_unknown_partial", view.warnings)

    def test_three_laps_zero_stops(self):
        view = build_view(example(race_laps="3", fuel_better_pct="0", fuel_worse_pct="0"))
        self.assertEqual([s.pit_stops for s in view.scenarios], [0, 0, 0])
        self.assertEqual(view.max_stint_laps, 15)

    def test_comma_decimal_accepted(self):
        view = build_view(example(fuel_l_per_lap="3,0", fuel_better_pct="20,0"))
        self.assertEqual(view.scenarios[0].fuel_l_per_lap, 2.4)

    def test_nrg_not_applicable_is_explicitly_manual(self):
        view = build_view(example(nrg_status="not_applicable"))
        self.assertEqual(view.status_key, "plan_manual")
        self.assertNotIn("nrg_unknown_partial", view.warnings)

    def test_nrg_confirmed_limits_stint(self):
        view = build_view(example(nrg_status="confirmed", nrg_pct_per_lap="20",
                                  nrg_stint_budget_pct="100", nrg_reserve_pct="0"))
        self.assertEqual(view.max_stint_laps, 5)
        self.assertEqual(view.status_key, "plan_manual")
        self.assertIn("nrg", view.limiting_keys)
        self.assertIsNotNone(view.options[0][1][0].nrg_pct)

    def test_nrg_confirmed_incomplete(self):
        with self.assertRaises(FormInputError) as exc:
            build_view(example(nrg_status="confirmed", nrg_pct_per_lap=""))
        self.assertEqual(exc.exception.code, "required_input")

    def test_nrg_unknown_does_not_consume_disabled_inputs(self):
        view = build_view(example(nrg_pct_per_lap="nan", nrg_stint_budget_pct="q"))
        self.assertEqual(view.status_key, "plan_partial")

    def test_duration_has_estimated_warning(self):
        view = build_view(example(race_mode="duration", duration_minutes="60", average_lap_seconds="120"))
        self.assertTrue(view.estimated_from_duration)
        self.assertEqual(view.total_budgeted_laps, 30)
        self.assertIn("duration_laps_estimated", view.warnings)

    def test_duration_zero_rejected(self):
        with self.assertRaises(FormInputError):
            build_view(example(race_mode="duration", average_lap_seconds="0"))

    def test_duration_very_large_rejected_no_crash(self):
        with self.assertRaises(FormInputError):
            build_view(example(race_mode="duration", duration_minutes="1e308", average_lap_seconds="1e-300"))

    def test_no_unverified_tyre_inference(self):
        view = build_view(example(tyre_stint_limit_laps="8"))
        self.assertEqual(view.max_stint_laps, 8)
        self.assertIn("tyres_manual", view.limiting_keys)

    def test_scenario_infeasible_has_no_fake_stops(self):
        view = build_view(example(race_laps="5", fuel_l_per_lap="9", fuel_stint_budget_l="10",
                                  fuel_reserve_l="0", fuel_better_pct="0", fuel_worse_pct="30"))
        self.assertIsNone(view.scenarios[2].pit_stops)
        self.assertIsNone(view.scenarios[2].max_stint_laps)
        self.assertEqual(view.scenarios[2].reason, "scenario_infeasible")

    def test_stints_sum_total_and_last_no_pit(self):
        view = build_view(example(race_laps="34", fuel_stint_budget_l="20", fuel_better_pct="0", fuel_worse_pct="0"))
        for _, stints in view.options:
            self.assertEqual(sum(s.laps for s in stints), 34)
            self.assertFalse(stints[-1].pit_after)

    def test_export_finite_json(self):
        json.dumps(asdict(build_view(example())), allow_nan=False)

    def test_empty_required_input(self):
        with self.assertRaises(FormInputError) as exc:
            build_view(example(fuel_l_per_lap=""))
        self.assertEqual(exc.exception.code, "required_input")

    def test_invalid_integer(self):
        for bad in ("-1", "1.5", "1e3", "０３", "10001", ""):
            with self.subTest(bad=bad), self.assertRaises(FormInputError):
                build_view(example(race_laps=bad))

    def test_invalid_percent(self):
        with self.assertRaises(FormInputError) as exc:
            build_view(example(fuel_worse_pct="40"))
        self.assertEqual(exc.exception.code, "infeasible_plan")

    def test_nonfinite_input_rejected(self):
        for bad in ("inf", "nan", "-inf", "1e1000"):
            with self.subTest(bad=bad), self.assertRaises(FormInputError):
                build_view(example(fuel_l_per_lap=bad))

    def test_overflow_regression_rejected(self):
        with self.assertRaises(FormInputError):
            build_view(example(race_laps="10000", fuel_l_per_lap="1e308", fuel_stint_budget_l="1e308"))

    def test_too_long_input(self):
        with self.assertRaises(FormInputError) as exc:
            build_view(example(fuel_l_per_lap="1" * 80))
        self.assertEqual(exc.exception.code, "invalid_input")

    def test_invalid_modes(self):
        for key, val in (("nrg_status", "confirmed-but-not-really"), ("race_mode", "other")):
            with self.subTest(key=key), self.assertRaises(FormInputError):
                build_view(example(**{key:val}))

    def test_no_persistence_fields_in_display(self):
        self.assertFalse(hasattr(build_view(example()), "path"))

    def test_small_number_no_false_zero(self):
        self.assertNotEqual(format_quantity(1e-8), "0.000")
        self.assertIn("e", format_quantity(1e-8))

    def test_normal_number_format(self):
        self.assertEqual(format_quantity(3.5, "L"), "3.500 L")

    def test_catalog_key_parity(self):
        self.assertEqual(set(MESSAGES["es-ES"]), set(MESSAGES["en-US"]))
        self.assertGreater(len(MESSAGES["en-US"]), 60)

    def test_ui_source_uses_catalog_keys(self):
        import ast
        path = ROOT / "src" / "stintoryx" / "ui" / "widgets" / "race_strategy_panel.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        keys = {node.args[0].value for node in ast.walk(tree)
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "_t" and node.args
                and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)}
        self.assertTrue(keys.issubset(MESSAGES["es-ES"]))

    def test_localized_preview(self):
        self.assertEqual(preview_translate("es-ES", "nrg_unknown"), "No lo sé")
        self.assertEqual(preview_translate("en-US", "optimistic"), "Optimistic")

    def test_all_derived_keys_have_translations(self):
        view = build_view(example())
        keys = (view.status_key, *view.warnings, *view.limiting_keys,
                *(s.name for s in view.scenarios), *(o[0] for o in view.options))
        self.assertTrue(set(keys).issubset(MESSAGES["es-ES"]))

    def test_no_raw_engine_messages_reach_display(self):
        with self.assertRaises(FormInputError) as exc:
            build_view(example(fuel_stint_budget_l="1", fuel_l_per_lap="3"))
        self.assertEqual(exc.exception.code, "infeasible_plan")
        self.assertNotIn("Combustible insuficiente", str(exc.exception))


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QScrollArea
from PySide6.QtCore import QCoreApplication, QEvent
from stintoryx.ui.widgets.race_strategy_panel import RaceStrategyPanel


class PanelFixture(unittest.TestCase):
    """Shared Qt setup with no tests of its own, so subclasses do not rerun inherited tests."""

    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._previous_language = current_language()
        self._panels = []
        self._tmp = tempfile.TemporaryDirectory()   # never touch the real data/strategy_plans.json
        self.plans_path = Path(self._tmp.name) / "strategy_plans.json"

    def tearDown(self):
        for panel in self._panels:
            panel.close()
            panel.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        set_current_language(self._previous_language)
        self._tmp.cleanup()

    def make_panel(self, language, *, populated=True):
        set_current_language(language)
        panel = RaceStrategyPanel(plans_path=self.plans_path)
        self._panels.append(panel)
        if populated:
            for name, value in example().items():
                if name in panel._fields:
                    panel._fields[name].setText(value)
        return panel


class QtPanelTests(PanelFixture):
    def test_ui_calculates_without_disk_or_lmu(self):
        panel = self.make_panel("es-ES")
        panel.calculate()
        self.assertEqual(panel._scenario_table.rowCount(), 3)
        self.assertEqual(panel._stint_table.rowCount(), 2)
        self.assertIn("PARCIAL", panel._status.text())
        panel.close()

    def test_invalid_inputs_clear_old_stints(self):
        panel = self.make_panel("en-US")
        panel.calculate()
        self.assertEqual(panel._scenario_table.rowCount(), 3)
        panel._fields["fuel_l_per_lap"].setText("bad")
        self.assertEqual(panel._scenario_table.rowCount(), 0)
        panel.calculate()
        self.assertIn("number", panel._status.text())
        panel.close()

    def test_duration_mode_shows_estimate(self):
        panel = self.make_panel("en-US")
        panel._race_mode.setCurrentIndex(1)
        panel.calculate()
        self.assertIn("PARTIAL", panel._status.text())
        self.assertIn("estimated from duration", panel._warnings.text())
        panel.close()

    def test_empty_form_has_no_invented_plan(self):
        panel = self.make_panel("es-ES", populated=False)
        self.assertFalse(panel._fields["fuel_l_per_lap"].text())
        self.assertIsNone(panel._result)
        panel.calculate()
        self.assertIsNone(panel._result)
        self.assertEqual(panel._scenario_table.rowCount(), 0)
        self.assertEqual(panel._stint_table.rowCount(), 0)
        self.assertNotIn("race_strategy.", panel._status.text())

    def test_edits_and_modes_invalidate_results(self):
        panel = self.make_panel("en-US")
        for edit in (lambda: panel._fields["fuel_l_per_lap"].setText("4"),
                     lambda: panel._race_mode.setCurrentIndex(1),
                     lambda: panel._nrg_status.setCurrentIndex(1)):
            panel.calculate()
            self.assertIsNotNone(panel._result)
            edit()
            self.assertIsNone(panel._result)
            self.assertEqual(panel._scenario_table.rowCount(), 0)
            self.assertEqual(panel._stint_table.rowCount(), 0)
            self.assertEqual(panel._status.text(), translate("en-US", "race_strategy.results_outdated"))

    def test_nrg_controls_and_infeasible_scenario(self):
        panel = self.make_panel("en-US")
        self.assertFalse(panel._fields["nrg_pct_per_lap"].isEnabled())
        panel._nrg_status.setCurrentIndex(2)
        self.assertTrue(panel._fields["nrg_pct_per_lap"].isEnabled())
        panel.calculate()
        self.assertEqual(panel._result.status_key, "plan_manual")
        panel._nrg_status.setCurrentIndex(0)
        for key, value in dict(fuel_l_per_lap="9", fuel_stint_budget_l="10",
                               fuel_reserve_l="0", fuel_worse_pct="30").items():
            panel._fields[key].setText(value)
        panel.calculate()
        self.assertEqual(panel._result.status_key, "plan_partial")
        self.assertIsNone(panel._result.scenarios[-1].pit_stops)
        self.assertEqual(panel._scenario_table.item(2, 3).text(), translate("en-US", "race_strategy.infeasible"))

    def test_table_limit_and_clear(self):
        panel = self.make_panel("en-US")
        for key, value in dict(race_laps="201", fuel_l_per_lap="1",
                               fuel_stint_budget_l="1", fuel_reserve_l="0",
                               fuel_better_pct="0", fuel_worse_pct="0").items():
            panel._fields[key].setText(value)
        panel.calculate()
        self.assertEqual(panel._stint_table.rowCount(), 200)
        self.assertIn("201", panel._stint_notice.text())
        panel._options.setCurrentIndex(1)
        self.assertEqual(panel._stint_table.rowCount(), 200)
        panel._clear_button.click()
        self.assertIsNone(panel._result)
        self.assertFalse(panel._stint_notice.text())
        self.assertEqual(panel._stint_table.rowCount(), 0)

    def test_engine_exception_does_not_reach_ui(self):
        from unittest.mock import patch
        panel = self.make_panel("es-ES")
        with patch("stintoryx.ui.widgets.race_strategy_presenter.plan_strategy",
                   side_effect=ValueError("SYNTHETIC_PRIVATE_MARKER")):
            panel.calculate()
        self.assertEqual(panel._status.text(), translate("es-ES", "race_strategy.infeasible_plan"))
        self.assertNotIn("SYNTHETIC_PRIVATE_MARKER", panel._status.text())


class GuidedPresenterTests(unittest.TestCase):
    """STRATEGY-UX-01: derived results, field-level errors and declared data sources."""

    def test_errors_name_the_field_at_fault(self):
        for raw, code, field in ((example(fuel_l_per_lap="bad"), "invalid_number", "fuel_l_per_lap"),
                                 (example(race_laps=""), "invalid_integer", "race_laps"),
                                 (example(fuel_stint_budget_l=""), "required_input", "fuel_stint_budget_l"),
                                 (example(circuit="x" * 65), "invalid_input", "circuit"),
                                 (example(fuel_source="telepathy"), "invalid_input", "fuel_source")):
            with self.subTest(field=field), self.assertRaises(FormInputError) as exc:
                build_view(raw)
            self.assertEqual((exc.exception.code, exc.exception.field), (code, field))
        with self.assertRaises(FormInputError) as exc:
            build_view(example(fuel_stint_budget_l="1"))
        self.assertIsNone(exc.exception.field)  # whole-plan problem, no single field to blame

    def test_derived_results_follow_the_engine_plan(self):
        view = build_view(example(circuit=" Fuji ", fuel_source="measured"))
        self.assertEqual(view.pit_windows, ((1, 10, 15),))          # 25 laps, 15 laps/stint
        self.assertAlmostEqual(view.total_fuel_needed_l, 25 * 3 + 5)
        self.assertEqual(view.resource_ranges, (("fuel", 15),))
        self.assertEqual(dict(view.fuel_steps)["long_first"], ((1, 50.0, None), (2, 35.0, 30.0)))
        # example() carries a 120 s average lap: optional in lap races, used for indicative times.
        self.assertEqual((view.circuit, view.fuel_source, view.average_lap_s), ("Fuji", "measured", 120.0))
        self.assertEqual(dict(view.guide_warnings)["long_first"], ("no_extra_laps",))

    def test_average_lap_is_optional_for_lap_races_and_required_for_duration(self):
        view = build_view(example(average_lap_seconds="95,5", lap_source="estimated"))
        self.assertEqual((view.average_lap_s, view.lap_source), (95.5, "estimated"))
        self.assertIsNone(build_view(example(average_lap_seconds="", lap_source="estimated")).average_lap_s)
        self.assertEqual(build_view(example(average_lap_seconds="")).lap_source, "manual")
        with self.assertRaises(FormInputError) as exc:
            build_view(example(race_mode="duration", average_lap_seconds=""))
        self.assertEqual(exc.exception.field, "average_lap_seconds")

    def test_tyre_plan_comes_from_the_manual_limit_only(self):
        view = build_view(example(race_laps="60", fuel_stint_budget_l="35", tyre_stint_limit_laps="20"))
        self.assertEqual(dict(view.tyre_changes)["long_first"], (2, 4))
        self.assertEqual(dict(build_view(example()).tyre_changes)["long_first"], ())


class GuidedPanelTests(PanelFixture):
    """STRATEGY-UX-01 panel: modes, guided steps, result cards and field errors."""

    def test_strategy_texts_have_identical_keys_and_placeholders(self):
        import re
        from stintoryx.ui.widgets.race_strategy_texts import TEXTS
        es, en = TEXTS["es-ES"], TEXTS["en-US"]
        self.assertEqual(set(es), set(en))
        fields = re.compile(r"\{(\w+)\}")
        self.assertEqual({k: sorted(fields.findall(v)) for k, v in es.items()},
                         {k: sorted(fields.findall(v)) for k, v in en.items()})
        self.assertFalse([k for k, v in en.items() if re.search(r"[áéíóúñÁÉÍÓÚÑ¿¡]", v)])

    def test_basic_mode_hides_advanced_steps_and_keeps_the_same_calculation(self):
        panel = self.make_panel("es-ES")
        panel.resize(1200, 900)
        panel.show()
        self.assertEqual(panel._ui_mode.currentData(), "basic")
        for key in ("tyres", "nrg", "scenarios"):
            self.assertFalse(panel._groups[key].isVisibleTo(panel))
        self.assertTrue(panel._groups["fuel"].isVisibleTo(panel))
        self.assertFalse(panel._fields["formation_laps"].isVisibleTo(panel))
        panel.calculate()
        basic = panel._result
        panel._ui_mode.setCurrentIndex(1)
        for key in ("tyres", "nrg", "scenarios"):
            self.assertTrue(panel._groups[key].isVisibleTo(panel))
        self.assertIs(panel._result, basic)        # switching the view never recalculates
        panel.calculate()
        self.assertEqual(panel._result, basic)     # same inputs, same plan in both modes

    def test_basic_mode_lists_advanced_settings_that_still_apply(self):
        panel = self.make_panel("en-US", populated=False)
        panel.show()
        self.assertFalse(panel._advanced_notice.isVisibleTo(panel))   # defaults: nothing hidden applies
        for name, value in example().items():                         # example(): fuel variations of 20 %
            if name in panel._fields:
                panel._fields[name].setText(value)
        self.assertTrue(panel._advanced_notice.isVisibleTo(panel))
        self.assertIn(panel._labels["fuel_worse_pct"].text(), panel._advanced_notice.text())
        panel._ui_mode.setCurrentIndex(1)
        panel._fields["tyre_stint_limit_laps"].setText("12")
        panel._ui_mode.setCurrentIndex(0)
        notice = panel._advanced_notice.text()
        self.assertTrue(panel._advanced_notice.isVisibleTo(panel))
        self.assertIn(panel._labels["tyre_stint_limit_laps"].text(), notice)
        panel.calculate()
        self.assertEqual(panel._result.max_stint_laps, 12)  # applied, and said so

    def test_results_show_fuel_stops_windows_range_and_cautions(self):
        panel = self.make_panel("en-US")
        panel._fields["average_lap_seconds"].setText("100")
        panel.calculate()
        value = {key: panel._cards[key][1].text() for key in panel._cards}
        self.assertEqual(value, {"laps": "25", "fuel_total": "80.000 L", "stops": "1",
                                 "autonomy": "15 laps", "start_fuel": "50.000 L"})
        self.assertIn("25:00", panel._cards["autonomy"][2].text())       # 15 laps x 100 s
        self.assertEqual([panel._windows_table.item(0, c).text() for c in range(3)], ["1", "10", "15"])
        self.assertEqual(panel._stint_table.item(1, 7).text(), "30.000")  # refuel before stint 2
        self.assertEqual(panel._stint_table.item(0, 9).text(), "25:00")
        cautions = panel._cautions.text()
        self.assertIn("no declared source", cautions)
        self.assertIn("No extra margin laps", cautions)
        self.assertIn("no change is suggested", panel._tyre_plan.text())

    def test_invalid_field_is_named_highlighted_and_cleared_on_edit(self):
        panel = self.make_panel("es-ES")
        panel._fields["fuel_stint_budget_l"].setText("")
        panel.calculate()
        self.assertIsNone(panel._result)
        self.assertIn(panel._labels["fuel_stint_budget_l"].text(), panel._status.text())
        self.assertTrue(panel._fields["fuel_stint_budget_l"].property("invalid"))
        panel._fields["fuel_stint_budget_l"].setText("50")
        self.assertFalse(panel._fields["fuel_stint_budget_l"].property("invalid"))
        panel.calculate()
        self.assertIsNotNone(panel._result)

    def test_layout_fits_small_and_large_windows_in_both_modes(self):
        from PySide6.QtWidgets import QScrollArea
        for language in ("es-ES", "en-US"):
            panel = self.make_panel(language)
            panel.show()
            panel.calculate()
            for mode in (0, 1):
                panel._ui_mode.setCurrentIndex(mode)
                for width, height in ((900, 600), (1440, 940)):
                    panel.resize(width, height)
                    self._app.processEvents()
                    scroll = panel.findChild(QScrollArea)
                    self.assertLessEqual(scroll.widget().width(), scroll.viewport().width())
                    cards = [panel._cards[k][0].parentWidget().geometry() for k in panel._cards]
                    self.assertFalse(any(a.intersects(b) for i, a in enumerate(cards) for b in cards[i + 1:]))
                    for label in list(panel._labels.values()) + [panel._cautions, panel._summary]:
                        if label.isVisible():
                            self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
                    self.assertNotIn("race_strategy", panel._status.text() + panel._cautions.text())


class PlanComparisonTests(unittest.TestCase):
    """STRATEGY-UX-02: A/B rows come from two fresh engine calculations."""

    def test_compare_views_reports_b_minus_a(self):
        from stintoryx.ui.widgets.race_strategy_presenter import compare_views
        rows = {r.key: r for r in compare_views(build_view(example()),
                                                build_view(example(race_laps="40", safety_laps="1")))}
        self.assertEqual((rows["card_laps"].a, rows["card_laps"].b, rows["card_laps"].delta), ("25", "41", "+16"))
        self.assertEqual(rows["card_fuel_total"].delta, "+48.000 L")       # 16 laps × 3 L
        self.assertEqual(rows["card_stops"].delta, "+1")
        self.assertEqual(rows["compare_margin_laps"].delta, "+1")
        self.assertEqual(rows["compare_fuel_rate"].delta, "")              # same consumption
        self.assertEqual(rows["compare_tyre_sets"].a, "—")                 # no manual limit given
        self.assertEqual(rows["compare_stints"].delta, "≠")

    def test_float_noise_is_not_shown_as_a_difference(self):
        from stintoryx.ui.widgets.race_strategy_presenter import compare_views
        # (50.0000000000001 - 5) / 3 still floors to 15 laps: only float noise differs.
        rows = compare_views(build_view(example()), build_view(example(fuel_stint_budget_l="50.0000000000001",
                                                                       fuel_reserve_l="5.0000000000001")))
        self.assertEqual([r.key for r in rows if r.delta], [])           # was "+0.000 L"


class PlanLibraryPanelTests(PanelFixture):
    """STRATEGY-UX-02: save, open, duplicate, rename, delete and compare from the panel."""

    def library_panel(self, language="es-ES", names=("Fuji",), confirm=True):
        panel = self.make_panel(language)
        answers = list(names)
        panel._ask_name = lambda initial: answers.pop(0) if answers else None
        panel._confirm = lambda message: confirm
        return panel

    def select(self, panel, name):
        for row in range(panel._plan_list.count()):
            if panel._plan_list.item(row).text().startswith(name + "  ·"):
                panel._plan_list.setCurrentRow(row)
                return
        self.fail(name + " not listed")

    def test_raw_inputs_match_the_store_allowlist(self):
        from stintoryx.strategy.race_strategy_plans import INPUT_KEYS
        self.assertEqual(set(self.make_panel("es-ES")._raw_inputs()), set(INPUT_KEYS))

    def test_save_then_open_restores_inputs_and_recalculates(self):
        panel = self.library_panel(names=("Fuji 6h",))
        panel._fields["circuit"].setText("Fuji")
        panel._fuel_source.setCurrentIndex(1)
        saved_inputs = panel._raw_inputs()
        panel._save_plan()
        self.assertIn("Fuji 6h", panel._library_status.text())
        doc = json.loads(self.plans_path.read_text(encoding="utf-8"))
        self.assertEqual(doc["plans"][0]["inputs"], saved_inputs)          # inputs only
        self.assertNotIn("result", json.dumps(doc))
        panel._fields["race_laps"].setText("99")
        panel._fuel_source.setCurrentIndex(0)
        self.select(panel, "Fuji 6h")
        panel._open_selected()
        self.assertEqual(panel._raw_inputs(), saved_inputs)
        self.assertEqual(panel._result, build_view(saved_inputs))         # recalculated now
        self.assertIn("recalculada", panel._library_status.text())
        reopened = RaceStrategyPanel(plans_path=self.plans_path)         # survives a restart
        self._panels.append(reopened)
        self.assertEqual(reopened._plan_list.count(), 1)

    def test_invalid_inputs_are_not_saved(self):
        panel = self.library_panel()
        panel._fields["fuel_l_per_lap"].setText("bad")
        panel._save_plan()
        self.assertFalse(self.plans_path.exists())
        self.assertIn("corrige", panel._library_status.text())

    def test_same_name_replaces_only_after_confirmation(self):
        panel = self.library_panel(names=("A", "a", "a"), confirm=False)
        panel._save_plan()
        panel._fields["race_laps"].setText("30")
        panel._save_plan()                                                 # declined
        from stintoryx.strategy.race_strategy_plans import PlanStore
        self.assertEqual([p.inputs["race_laps"] for p in PlanStore(self.plans_path).plans()], ["25"])
        panel._confirm = lambda message: True
        panel._save_plan()
        self.assertEqual([p.inputs["race_laps"] for p in PlanStore(self.plans_path).plans()], ["30"])

    def test_duplicate_rename_search_and_confirmed_delete(self):
        panel = self.library_panel(names=("Spa", "Spa wet", "Spa seco"), confirm=False)
        panel._save_plan()
        self.select(panel, "Spa")
        panel._duplicate_selected()
        self.assertEqual(panel._plan_list.count(), 2)
        self.select(panel, "Spa wet")
        panel._rename_selected()
        self.assertIn("Spa seco", panel._library_status.text())
        panel._plan_search.setText("seco")
        self.assertEqual(panel._plan_list.count(), 1)
        panel._plan_search.setText("")
        self.select(panel, "Spa seco")
        panel._delete_selected()                                           # declined
        self.assertEqual(panel._plan_list.count(), 2)
        panel._confirm = lambda message: True
        self.select(panel, "Spa seco")
        panel._delete_selected()
        self.assertEqual(panel._plan_list.count(), 1)

    def test_compare_two_saved_plans(self):
        panel = self.library_panel(language="en-US", names=("Short", "Long"))
        self.assertFalse(panel._compare_button.isEnabled())
        panel._save_plan()
        panel._fields["race_laps"].setText("40")
        panel._loaded_plan = None
        panel._save_plan()
        self.assertTrue(panel._compare_button.isEnabled())
        panel._compare_a.setCurrentIndex(panel._compare_a.findText("Short"))
        panel._compare_b.setCurrentIndex(panel._compare_b.findText("Long"))
        panel._compare_plans()
        rows = {panel._compare_table.item(r, 0).text(): [panel._compare_table.item(r, c).text() for c in (1, 2, 3)]
                for r in range(panel._compare_table.rowCount())}
        self.assertEqual(rows["Laps to cover"], ["25", "40", "+15"])
        self.assertEqual(rows["Planned stops"][2], "+1")
        self.assertIn("25 → 40", panel._compare_note.text())
        panel._compare_b.setCurrentIndex(panel._compare_a.currentIndex())
        panel._compare_plans()
        self.assertEqual(panel._compare_table.rowCount(), 0)

    def test_compare_table_never_outlives_its_pair_or_their_inputs(self):
        panel = self.library_panel(names=("Short", "Long", "Short"))
        panel._save_plan()
        panel._fields["race_laps"].setText("40")
        panel._loaded_plan = None
        panel._save_plan()
        short, long_ = (panel._compare_a.findText(n) for n in ("Short", "Long"))
        panel._compare_a.setCurrentIndex(short)
        panel._compare_b.setCurrentIndex(long_)
        panel._compare_plans()
        self.assertGreater(panel._compare_table.rowCount(), 0)
        panel._plan_search.setText("Sh")                                   # rebuild, same pair: kept
        panel._plan_search.setText("")
        self.assertGreater(panel._compare_table.rowCount(), 0)
        panel._compare_b.setCurrentIndex(short)                            # other pair: cleared
        self.assertEqual((panel._compare_table.rowCount(), panel._compare_note.text()), (0, ""))
        panel._compare_b.setCurrentIndex(long_)
        panel._compare_plans()
        panel._fields["race_laps"].setText("30")                           # replace "Short" (confirmed)
        panel._save_plan()
        self.assertEqual(panel._compare_table.rowCount(), 0)

    def test_open_asks_before_discarding_unsaved_edits(self):
        panel = self.library_panel(names=("A",), confirm=True)
        panel._save_plan()
        asked = []
        panel._confirm = lambda message: asked.append(message) or False
        self.select(panel, "A")
        panel._open_selected()                                             # nothing unsaved: no prompt
        self.assertEqual(asked, [])
        panel._fields["race_laps"].setText("77")
        panel._open_selected()                                             # declined: edits kept
        self.assertEqual(len(asked), 1)
        self.assertEqual(panel._fields["race_laps"].text(), "77")
        panel._confirm = lambda message: True
        panel._open_selected()
        self.assertEqual(panel._fields["race_laps"].text(), "25")

    def test_corrupt_file_is_kept_until_the_user_moves_it_aside(self):
        self.plans_path.write_text("{broken", encoding="utf-8")
        panel = self.library_panel(confirm=False)
        self.assertFalse(panel._library_buttons["save_plan"].isEnabled())
        self.assertFalse(panel._recover_button.isHidden())
        self.assertIn("dañado", panel._library_status.text())
        panel._recover_library()                                           # declined
        self.assertEqual(self.plans_path.read_text(encoding="utf-8"), "{broken")
        panel._confirm = lambda message: True
        panel._recover_library()
        moved = [p for p in self.plans_path.parent.iterdir() if p.name.startswith("strategy_plans.corrupt-")]
        self.assertEqual([p.read_text(encoding="utf-8") for p in moved], ["{broken"])
        self.assertTrue(panel._library_buttons["save_plan"].isEnabled())
        self.assertTrue(panel._recover_button.isHidden())


SIM = {"pit_lane_loss_s": "20", "refuel_l_per_s": "2", "tyre_change_s": "25", "tyre_deg_s_per_lap": "0,1",
       "fuel_effect_s_per_l": "0", "max_stint_minutes": "", "service_mode": "simultaneous",
       "pit_source": "estimated", "deg_source": "hypothesis"}


class SimulationPresenterTests(unittest.TestCase):
    """STRATEGY-UX-03/04: presenter wiring of simulation, optimisation and A/B times."""

    def test_simulation_uses_the_engine_plan_and_names_missing_fields(self):
        from stintoryx.ui.widgets.race_strategy_presenter import build_simulation
        from stintoryx.strategy.race_strategy_simulation import simulate
        raw = {**example(), **SIM}
        view = build_view(raw)
        sim = build_simulation(raw, view)
        engine = dict(sim.plans)["long_first"]
        laps = tuple(s.laps for s in dict(view.options)["long_first"])
        self.assertEqual(engine, simulate(view.race, view.max_stint_laps, laps, (), sim_params_of(raw, view)))
        self.assertEqual(len(sim.sensitivity), 8)
        self.assertIsNotNone(sim.optimization.best)
        self.assertLessEqual(sim.optimization.best.result.total_s, engine.total_s + 1e-9)
        for field in ("pit_lane_loss_s", "refuel_l_per_s", "tyre_change_s"):
            with self.subTest(field=field), self.assertRaises(FormInputError) as exc:
                build_simulation({**raw, field: ""}, view)
            self.assertEqual((exc.exception.code, exc.exception.field), ("required_input", field))
        with self.assertRaises(FormInputError) as exc:
            build_simulation({**raw, "average_lap_seconds": ""}, build_view({**raw, "average_lap_seconds": ""}))
        self.assertEqual(exc.exception.field, "average_lap_seconds")

    def test_duration_race_passes_its_clock_and_times_format(self):
        from stintoryx.ui.widgets.race_strategy_presenter import build_simulation, format_race_time, format_time_delta
        raw = {**example(race_mode="duration", duration_minutes="50"), **SIM}   # 25 laps of 120 s
        checks = dict(dict(build_simulation(raw, build_view(raw)).plans)["long_first"].checks)
        self.assertEqual(checks["duration"], "ok")                         # 35 s stop < one lap
        slow = {**raw, "pit_lane_loss_s": "200"}
        result = dict(build_simulation(slow, build_view(slow)).plans)["long_first"]
        self.assertEqual(dict(result.checks)["duration"], "warn")
        self.assertGreater(result.duration_excess_s, 0)
        self.assertEqual(dict(build_simulation({**example(), **SIM}, build_view(example())).plans)["long_first"]
                         .checks[-1], ("duration", "na"))                  # lap races have no clock
        self.assertEqual(format_race_time(3723.44), "1:02:03.4")
        self.assertEqual(format_race_time(83.0), "1:23.0")
        self.assertEqual((format_time_delta(-12.0), format_time_delta(12.0)), ("-0:12.0", "+0:12.0"))

    def test_ab_rows_include_estimated_times(self):
        from stintoryx.ui.widgets.race_strategy_presenter import build_simulation
        a, b = {**example(), **SIM}, {**example(race_laps="40"), **SIM}
        va, vb = build_view(a), build_view(b)
        rows = {r.key: r for r in compare_views(va, vb, build_simulation(a, va, with_sensitivity=False),
                                                build_simulation(b, vb, with_sensitivity=False))}
        self.assertTrue(rows["compare_sim_total"].delta.startswith("+"))
        self.assertIn("compare_opt_best", rows)
        self.assertNotIn("compare_sim_total", {r.key for r in compare_views(va, vb)})


from stintoryx.ui.widgets.race_strategy_presenter import compare_views, sim_params as sim_params_of  # noqa: E402


class SimulationPanelTests(PanelFixture):
    """STRATEGY-UX-03/04: step 7 in the panel; temporary, invalidated, never saved."""

    def sim_panel(self, language="es-ES"):
        panel = self.make_panel(language)
        panel._ui_mode.setCurrentIndex(1)
        for name, value in SIM.items():
            if name in panel._sim_fields:
                panel._sim_fields[name].setText(value)
        panel._pit_source.setCurrentIndex(1)
        return panel

    def test_simulation_renders_plan_alternatives_and_sensitivity(self):
        panel = self.sim_panel()
        panel.show()
        panel.simulate()
        self.assertIsNotNone(panel._simulation, panel._sim_status.text())
        self.assertEqual(panel._sim_table.rowCount(), panel._stint_table.rowCount())
        self.assertGreater(panel._opt_table.rowCount(), 0)
        self.assertEqual(panel._sens_table.rowCount(), 8)
        self.assertIn("tiempo total estimado 51:05.0", panel._sim_summary.text())   # 3030 s + 35 s stop
        self.assertIn("Estimado", panel._sim_provenance.text())
        self.assertIn("✓ Combustible", panel._sim_checks.text())
        self.assertTrue(panel._sim_box.isVisible())
        self.assertNotIn("pit_lane_loss_s", panel._raw_inputs())          # never saved in plans v1
        for width in (900, 1440):
            panel.resize(width, 700)
            self._app.processEvents()
            scroll = next(s for s in panel.findChildren(QScrollArea) if s.isVisible())   # the page shown
            self.assertLessEqual(scroll.widget().width(), scroll.viewport().width())
        before = panel._sim_summary.text()
        panel._options.setCurrentIndex(1)                                  # follows the distribution
        self.assertIn(panel._t("balanced"), panel._sim_summary.text())
        self.assertNotEqual(before, panel._sim_summary.text())
        panel._sim_fields["pit_lane_loss_s"].setText("30")                 # stale -> cleared
        self.assertIsNone(panel._simulation)
        self.assertEqual(panel._opt_table.rowCount(), 0)
        self.assertIn("vuelve a simular", panel._sim_status.text())
        self.assertIsNotNone(panel._result)                                # the plan itself stays
        panel.simulate()
        panel._fields["race_laps"].setText("30")                           # plan input -> both cleared
        self.assertIsNone(panel._simulation)
        self.assertFalse(panel._sim_box.isVisible())

    def test_missing_parameter_is_named_and_basic_mode_hides_step_7(self):
        panel = self.sim_panel("en-US")
        panel._sim_fields["refuel_l_per_s"].setText("")
        panel.simulate()
        self.assertIsNone(panel._simulation)
        self.assertTrue(panel._sim_fields["refuel_l_per_s"].property("invalid"))
        self.assertIn("Refuel flow", panel._sim_status.text())
        panel._ui_mode.setCurrentIndex(0)
        self.assertTrue(panel._groups["simulation"].isHidden())

    def test_ab_comparison_adds_times_and_drops_them_when_step_7_changes(self):
        panel = self.sim_panel()
        answers = ["Corta", "Larga"]
        panel._ask_name = lambda initial: answers.pop(0)
        panel._confirm = lambda message: True
        panel._save_plan()
        panel._fields["race_laps"].setText("40")
        panel._loaded_plan = None
        panel._save_plan()
        panel._compare_a.setCurrentIndex(panel._compare_a.findText("Corta"))
        panel._compare_b.setCurrentIndex(panel._compare_b.findText("Larga"))
        panel._compare_plans()
        labels = [panel._compare_table.item(r, 0).text() for r in range(panel._compare_table.rowCount())]
        self.assertIn("Tiempo estimado del plan", labels)
        panel._sim_fields["tyre_change_s"].setText("30")
        self.assertEqual(panel._compare_table.rowCount(), 0)
        panel._sim_fields["tyre_change_s"].setText("")                     # step 7 incomplete: no time rows
        panel._compare_plans()
        labels = [panel._compare_table.item(r, 0).text() for r in range(panel._compare_table.rowCount())]
        self.assertNotIn("Tiempo estimado del plan", labels)
        self.assertIn("Completa el paso 7", panel._compare_note.text())


# -- STRATEGY-TELEMETRY-01: import pace from a D1-verified recording -----------------------
def telemetry_session(times, *, kind="Race", status="VERIFIED_READY", fuel=(), energy=()) -> dict:
    from stintoryx.sessions.race_catalog import RealLapInfo, RealSessionInfo
    fuel = dict(enumerate(fuel, 1))
    energy = dict(enumerate(energy, 1))
    laps = [RealLapInfo(lap_number=n, complete_lap_verified=True, duration_s=t, distance_m=4500.0,
                        start_m=0.0, end_m=4500.0, verification_status="verified",
                        lap_uid=f"{'c' * 64}:lap:{n}", recorded_lap_time_s=t, time_source="lmu_lap_time",
                        fuel_used_l=fuel.get(n), fuel_status="ok" if fuel.get(n) else "level_increase",
                        energy_used_pct=energy.get(n), energy_status="ok" if energy.get(n) else "no_decrease")
            for n, t in enumerate(times, 1)]
    return RealSessionInfo(
        session_id="s", file_path="fuji.duckdb", file_name="fuji.duckdb", file_size_bytes=1,
        file_sha256="c" * 64, circuit_id="Fuji Speedway", track_layout="GP", car_name="Entry #1",
        car_class="Hyper", session_type=kind, session_date="2026-11-05", gps_duration_s=600.0,
        complete_lap_count=len(laps), partial_segment_count=0, laps=laps, data_status=status).to_dict()


class TelemetryImportTests(PanelFixture):
    def deliver(self, panel, session=None, *, request=1):
        panel._tele_request = 1
        items = [] if session is None else [{"type": "session", "session": session}]
        panel._on_telemetry(request, items)

    def test_pace_is_compared_and_applied_only_after_confirmation(self):
        panel = self.make_panel("es-ES")
        self.assertFalse(panel._tele_apply.isEnabled())
        self.deliver(panel, telemetry_session([93.6, 92.6, 93.1]))
        info = panel._tele_info.text()
        for expected in ("MEDIDO", "CALCULADO", "93.100", "ESTIMADO", "-26.900", "Fuji Speedway",
                         "Consumo por vuelta: NO DISPONIBLE"):
            self.assertIn(expected, info)
        field = panel._fields["average_lap_seconds"]
        asked = []
        panel._confirm = lambda message: asked.append(message) or False
        panel._apply_telemetry_pace()
        self.assertEqual((field.text(), panel._lap_source.currentData()), ("120", "manual"))
        self.assertIn("120", asked[0])
        panel._confirm = lambda message: True
        panel._apply_telemetry_pace()
        self.assertEqual((field.text(), panel._lap_source.currentData()), ("93.100", "estimated"))
        self.assertEqual(panel._fields["fuel_l_per_lap"].text(), "3")       # manual fuel kept
        self.assertIn("+0.000 s", panel._tele_info.text())                  # no "-0.000" after applying
        panel.calculate()                                                   # existing engines
        self.assertEqual((panel._result.average_lap_s, panel._result.lap_source), (93.1, "estimated"))
        self.assertFalse(self.plans_path.exists())                          # nothing saved
        self.assertTrue(panel._tele_restore.isEnabled())
        panel._restore_manual_values()
        self.assertEqual((field.text(), panel._lap_source.currentData()), ("120", "manual"))
        self.assertFalse(panel._tele_restore.isEnabled())

    def test_unusable_stale_or_failed_reads_offer_nothing(self):
        panel = self.make_panel("es-ES")
        self.deliver(panel, telemetry_session([93.6, 92.6]), request=0)     # an older read
        self.assertEqual(panel._tele_info.text(), "")
        self.deliver(panel, telemetry_session([93.6]))
        self.assertIn("Ritmo: NO DISPONIBLE", panel._tele_info.text())
        self.assertFalse(panel._tele_apply.isEnabled())
        self.deliver(panel, telemetry_session([93.6, 92.6], status="DATA_ERROR"))
        self.assertIn("Sesión descartada", panel._tele_info.text())
        self.assertFalse(panel._tele_apply.isEnabled())
        self.deliver(panel)
        self.assertIn("no contiene una sesión", panel._tele_status.text())
        panel._on_telemetry_failed(1, "timeout")
        self.assertIn("timeout", panel._tele_status.text())
        self.assertEqual(panel._fields["average_lap_seconds"].text(), "120")

    def test_practice_and_other_circuit_are_flagged_in_english(self):
        panel = self.make_panel("en-US")
        panel._fields["circuit"].setText("Sebring")
        self.deliver(panel, telemetry_session([93.6, 92.6], kind="Practice"))
        info = panel._tele_info.text()
        for expected in ("MEASURED", "CALCULATED", "not a race", "Small sample", "“Sebring”",
                         "Fuel per lap: NOT AVAILABLE"):
            self.assertIn(expected, info)
        self.assertEqual(panel._tele_apply.text(), "Apply pace…")
        panel._fields["circuit"].setText("fuji speedway")                   # comparison follows edits
        self.assertNotIn("Sebring", panel._tele_info.text())

    def test_opening_a_plan_forgets_the_value_to_restore(self):
        panel = self.make_panel("es-ES")
        self.deliver(panel, telemetry_session([93.6, 92.6, 93.1]))
        panel._confirm = lambda message: True
        panel._apply_telemetry_pace()
        panel._apply_inputs(example(average_lap_seconds="101"))
        self.assertFalse(panel._tele_restore.isEnabled())
        self.assertEqual(panel._fields["average_lap_seconds"].text(), "101")


def test_bh001_unrepresentable_refuelling_is_rejected_at_the_presenter():
    """BUG-HUNT-01 BH-001: a finite but absurd refuel flow must not yield an 'infinite but viable' plan."""
    import pytest
    from stintoryx.ui.widgets.race_strategy_presenter import build_simulation
    raw = example(pit_lane_loss_s="20", refuel_l_per_s="1e-308", tyre_change_s="25")
    with pytest.raises(FormInputError):
        build_simulation(raw, build_view(raw))


class TelemetryFuelTests(PanelFixture):
    def test_fuel_is_offered_separately_from_energy_and_restorable(self):
        panel = self.make_panel("es-ES")
        panel._tele_request = 1
        session = telemetry_session([93.6, 92.6, 93.1], fuel=(1.82, 1.80, None), energy=(2.59, 2.58, 2.60))
        panel._on_telemetry(1, [{"type": "session", "session": session}])
        info = panel._tele_info.text()
        for expected in ("COMBUSTIBLE — CALCULADO", "#1 1.820 L", "1.810 L/vuelta", "-1.190 L/vuelta",
                         "repostaje o recarga durante la vuelta (1)", "ENERGÍA VIRTUAL (NRG) — CALCULADO",
                         "2.590 %", "no se aplica"):
            self.assertIn(expected, info)
        self.assertTrue(panel._tele_apply_fuel.isEnabled())
        panel._confirm = lambda message: False
        panel._apply_telemetry_fuel()
        self.assertEqual(panel._fields["fuel_l_per_lap"].text(), "3")
        panel._confirm = lambda message: True
        panel._apply_telemetry_fuel()
        panel._apply_telemetry_pace()
        self.assertEqual((panel._fields["fuel_l_per_lap"].text(), panel._fuel_source.currentData()),
                         ("1.810", "estimated"))
        self.assertEqual(panel._fields["nrg_pct_per_lap"].text(), example()["nrg_pct_per_lap"])  # never applied
        panel.calculate()
        self.assertEqual((panel._result.fuel_l_per_lap, panel._result.fuel_source), (1.81, "estimated"))
        self.assertFalse(self.plans_path.exists())
        panel._restore_manual_values()
        self.assertEqual((panel._fields["fuel_l_per_lap"].text(), panel._fuel_source.currentData(),
                          panel._fields["average_lap_seconds"].text()), ("3", "manual", "120"))

    def test_without_credited_fuel_it_stays_not_available(self):
        panel = self.make_panel("en-US")
        panel._tele_request = 1
        session = telemetry_session([93.6, 92.6], fuel=(1.82,))
        panel._on_telemetry(1, [{"type": "session", "session": session}])
        info = panel._tele_info.text()
        self.assertIn("Fuel per lap: NOT AVAILABLE (refuel or recharge during the lap (1))", info)
        self.assertIn("Virtual energy (NRG) per lap: NOT AVAILABLE (the level does not drop (2))", info)
        self.assertFalse(panel._tele_apply_fuel.isEnabled())
        self.assertTrue(panel._tele_apply.isEnabled())


if __name__ == "__main__":
    unittest.main()
