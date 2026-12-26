"""Offline presentation; only a verified normalized adapter may supply traces.

When the DuckDB adapter verifies shared clock (GPS Time), spatial reference
(Lap Dist), and harmonic channel units/frequencies, this panel displays the
measured Driving Coach overview, per-zone pedal/speed metrics, and multi-lap
braking consistency.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget, QVBoxLayout, QLabel, QPushButton
from stintoryx.telemetry.race_telemetry import analyze_lap, compare_laps
from stintoryx.driving.consistency import analyze_lap_consistency
from stintoryx.driving.engine import analyze_driving
from stintoryx.driving.overview import (AnalysisUnavailable, summarize_driving,
                                   summarize_braking_consistency)
from stintoryx.ui.i18n import tr


class DrivingOverviewPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        area = QVBoxLayout(self)
        self._summary = QLabel()
        self._details = QLabel()
        for label in (self._summary, self._details):
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
        area.addWidget(self._summary)
        self._toggle = QPushButton(tr('race_driving.details'))
        self._toggle.setCheckable(True)
        self._toggle.toggled.connect(self._details.setVisible)
        area.addWidget(self._toggle)
        area.addWidget(self._details)
        self.clear()

    def clear(self):
        self._toggle.setChecked(False)
        self._details.hide()
        self._summary.setText(tr('race_driving.clock_or_units_unverified'))
        self._details.setText(tr('race_driving.requirements'))

    def _unavailable(self, result):
        self._summary.setText(tr(f'race_driving.{result.reason_code}'))
        self._details.setText(tr('race_driving.requirements'))

    def display_unavailable_reason(self, reason_code, detail_code=None):
        self.clear()
        summary_key = f'race_driving.{reason_code}'
        summary_text = tr(summary_key)
        if summary_text == summary_key:
            summary_text = tr('race_driving.clock_or_units_unverified')
        self._summary.setText(summary_text)
        lines = []
        if detail_code:
            detail_key = f'race_driving.detail.{detail_code}'
            detail_text = tr(detail_key)
            if detail_text != detail_key:
                lines.append(detail_text)
        lines.append(tr('race_driving.requirements'))
        self._details.setText('\n'.join(lines))

    def display_trace(self, trace, *, contract_verified=False, extra_warnings=()):
        self.clear()
        try:
            result = summarize_driving(trace, contract_verified=contract_verified)
            if isinstance(result, AnalysisUnavailable):
                self._unavailable(result)
                return
            self._summary.setText(tr('race_driving.summary').format(
                samples=result.sample_count, duration=f'{result.covered_duration_s:.3f}',
                brakes=result.brake_events, accelerations=result.acceleration_events))
            detail_lines = [
                tr('race_driving.pedals').format(
                    coast=f'{result.observed_coasting_s:.3f}',
                    overlap=f'{result.observed_pedal_overlap_s:.3f}',
                )
            ]
            try:
                report = analyze_driving(trace, contract_verified=True)
                lap_sum = analyze_lap(trace)
                avg_mps = sum(s.speed_mps for s in trace.samples) / len(trace.samples)
                detail_lines.append(
                    tr('race_driving.speed_range').format(
                        min_kmh=f'{lap_sum.minimum_speed_mps * 3.6:.1f}',
                        max_kmh=f'{lap_sum.maximum_speed_mps * 3.6:.1f}',
                        avg_kmh=f'{avg_mps * 3.6:.1f}',
                        brake_pct=f'{lap_sum.braking_time_share_0_1 * 100.0:.1f}',
                        span_m=f'{report.distance_span_m:.1f}',
                    )
                )
                for idx, ev in enumerate(report.brake_events[:10], 1):
                    rel_txt = '—' if ev.release_after_peak_s is None else f'{ev.release_after_peak_s:.2f} s'
                    del_txt = '—' if ev.throttle_reapplication_delay_s is None else f'{ev.throttle_reapplication_delay_s:.2f} s'
                    detail_lines.append(
                        tr('race_driving.brake_zone_line').format(
                            index=idx,
                            start_m=f'{ev.start_m:.0f}',
                            end_m=f'{ev.end_m:.0f}',
                            duration_s=f'{ev.end_s - ev.start_s:.2f}',
                            peak_pct=f'{ev.peak_brake_0_1 * 100.0:.0f}',
                            min_kmh=f'{ev.minimum_speed_mps * 3.6:.1f}',
                            release=rel_txt,
                            overlap_s=f'{ev.pedal_overlap_s:.2f}',
                            delay=del_txt,
                        )
                    )
                for idx, ev in enumerate(report.acceleration_events[:10], 1):
                    detail_lines.append(
                        tr('race_driving.accel_zone_line').format(
                            index=idx,
                            start_m=f'{ev.start_m:.0f}',
                            end_m=f'{ev.end_m:.0f}',
                            duration_s=f'{ev.end_s - ev.start_s:.2f}',
                            peak_pct=f'{ev.peak_throttle_0_1 * 100.0:.0f}',
                            dv_kmh=f'{ev.speed_change_mps * 3.6:+.1f}',
                        )
                    )
            except Exception:
                pass
            all_warnings = list(dict.fromkeys([*result.warning_codes, *extra_warnings]))
            detail_lines.extend(tr(f'race_driving.{key}') for key in all_warnings)
            self._details.setText('\n'.join(detail_lines))
        except (ValueError, TypeError, AttributeError, OverflowError):
            self._summary.setText(tr('race_driving.invalid'))

    def display_comparison(self, traces, *, contract_verified=False,
                           boundaries_verified=False, distance_origin_verified=False):
        self.clear()
        try:
            result = summarize_braking_consistency(traces,contract_verified=contract_verified,
                boundaries_verified=boundaries_verified,distance_origin_verified=distance_origin_verified)
            if isinstance(result,AnalysisUnavailable):
                self._unavailable(result)
                return
            self._summary.setText(tr('race_driving.comparison').format(laps=result.lap_count,
                matched=result.comparable_braking_zones, unmatched=result.unmatched_reference_braking_zones))
            spread='—' if result.greatest_brake_start_spread_m is None else f'{result.greatest_brake_start_spread_m:.3f}'
            detail_lines = [tr('race_driving.spread').format(spread=spread)]
            try:
                cons_report = analyze_lap_consistency(
                    traces,
                    contract_verified=True,
                    boundaries_verified=True,
                    distance_origin_verified=True,
                )
                delta_str = '—'
                if len(traces) >= 2:
                    try:
                        cmp_res = compare_laps(traces[0], traces[1])
                        delta_str = f'{cmp_res.candidate_minus_reference_s:+.3f}'
                    except Exception:
                        delta_str = '—'
                detail_lines.append(
                    tr('race_driving.comparison_timing').format(
                        min_s=f'{cons_report.observed_span_min_s:.3f}',
                        max_s=f'{cons_report.observed_span_max_s:.3f}',
                        spread_s=f'{cons_report.observed_span_spread_s:.3f}',
                        delta_s=delta_str,
                    )
                )
                for idx, z in enumerate(cons_report.matched_braking_zones[:10], 1):
                    rel_sp = '—' if z.release_duration_spread_s is None else f'{z.release_duration_spread_s:.2f} s'
                    del_sp = '—' if z.throttle_delay_spread_s is None else f'{z.throttle_delay_spread_s:.2f} s'
                    detail_lines.append(
                        tr('race_driving.matched_zone_line').format(
                            index=idx,
                            ref_m=f'{z.reference_start_m:.0f}',
                            start_spread=f'{z.start_distance_spread_m:.1f}',
                            peak_spread=f'{z.peak_brake_spread_0_1 * 100.0:.0f}',
                            vmin_spread=f'{z.minimum_speed_spread_mps * 3.6:.1f}',
                            rel_spread=rel_sp,
                            del_spread=del_sp,
                        )
                    )
            except Exception:
                pass
            detail_lines.extend(tr(f'race_driving.{key}') for key in result.warning_codes)
            self._details.setText('\n'.join(detail_lines))
        except (ValueError,TypeError,AttributeError,OverflowError):
            self._summary.setText(tr('race_driving.invalid'))
