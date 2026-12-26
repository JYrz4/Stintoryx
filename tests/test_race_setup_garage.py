"""RE-UX-SETUP-GARAGE-04: LMU-structured, car-centred garage (tabs, wheel corners, side views, rake,
hypothetical exploration, credited illustration)."""
from __future__ import annotations

import hashlib
import os

import pytest

from stintoryx.setups.race_engineer import read_setup
from tests.test_race_setup_memory import write_svm

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _setups(tmp_path):
    base = write_svm(tmp_path, 'base.svm')
    with base.open('a', encoding='utf-8') as svm:      # ride heights, a damper and one fixed setting
        svm.write('\n[FRONTLEFT]\nRideHeightSetting=10//5.0 cm\nSlowBumpSetting=2//3\nPressureSetting=0//Non-adjustable\n'
                  '[REARLEFT]\nRideHeightSetting=6//6.6 cm\n')
    cand = write_svm(tmp_path, 'cand.svm', {'VM_REAR_WING': 3, 'WM_CAMBER-W_FL': 20})
    return read_setup(base), read_setup(cand)


def test_settings_are_placed_by_category_and_physical_position(tmp_path):
    from stintoryx.ui.widgets.race_setup_garage import entries, ride_heights
    base, cand = _setups(tmp_path)
    groups, hidden = entries(base, cand)
    assert hidden == 1                                                  # 'Non-adjustable' is not shown
    where = {p.key + '@' + p.section: (cat, slot) for cat, rows in groups.items() if cat != 'basic'
             for p, slot, _ in rows if slot != 'platform'}             # Basic / platform repeat settings
    assert ('RideHeightSetting', 'platform') in {(p.key, s) for p, s, _ in groups['chassis']}
    assert where['CamberSetting@FRONTLEFT'] == ('tyres', 'FL') and where['CompoundSetting@FRONTLEFT'] == ('tyres', 'FL')
    assert where['RideHeightSetting@FRONTLEFT'] == ('suspension', 'FL')
    assert where['SlowBumpSetting@FRONTLEFT'] == ('dampers', 'FL')
    # LMU: anti-roll bars, toe and wings live under Chassis & aero, per axle; the brake bias under Brakes.
    assert where['FrontAntiSwaySetting@SUSPENSION'] == ('chassis', 'front')
    assert where['FrontToeInSetting@SUSPENSION'] == ('chassis', 'front') and where['RearToeInSetting@SUSPENSION'] == ('chassis', 'rear')
    assert where['RWSetting@REARWING'] == ('chassis', 'rear') and where['RearBrakeSetting@CONTROLS'] == ('tyres', 'brakes')
    basic = {p.key + '@' + p.section: slot for p, slot, _ in groups['basic']}   # the LMU summary repeats them
    assert basic['RWSetting@REARWING'] == 'aero' and basic['RearBrakeSetting@CONTROLS'] == 'electronics'
    assert basic['CompoundSetting@FRONTLEFT'] == 'FL' and 'CamberSetting@FRONTLEFT' not in basic
    changed = {p.key: c.raw for rows in groups.values() for p, _, c in rows if c is not None}
    assert changed == {'RWSetting': '3', 'CamberSetting': '20'}
    assert ride_heights(base) == ('5.0 cm', '6.6 cm', (1.6, 'cm'))      # computed only from declared values


def test_rake_needs_both_heights_in_the_same_unit(tmp_path):
    from stintoryx.ui.widgets.race_setup_garage import ride_heights
    path = write_svm(tmp_path, 'mixed.svm')
    with path.open('a', encoding='utf-8') as svm:
        svm.write('\n[FRONTLEFT]\nRideHeightSetting=10//50 mm\n[REARLEFT]\nRideHeightSetting=6//6.6 cm\n')
    assert ride_heights(read_setup(path))[2] is None


def test_hypothetical_values_live_in_memory_and_only_name_indices_seen_in_your_files(qapp, tmp_path):
    from stintoryx.ui.widgets.race_setup_garage import SetupGarage
    base, cand = _setups(tmp_path)
    before = hashlib.sha256((tmp_path / 'base.svm').read_bytes()).hexdigest()
    params = tuple(base.parameters)
    garage = SetupGarage()
    garage.resize(1600, 1000)
    garage.show()
    try:
        evidence = {('REARWING', 'RWSetting'): {1: 'P2', 2: 'P3'}}
        garage.set_setups(base, cand, evidence)
        garage.show_category('chassis')
        row = garage._rows[('REARWING', 'RWSetting')]
        assert row.value.text() == 'P2' and row.cand.text().endswith('P2')   # candidate index 3, same text
        garage.step(row.param, 1)
        assert garage.hypothetical() == {('REARWING', 'RWSetting'): 2} and row.value.text() == 'P3'
        assert 'P3' in garage._info_text.text() and not garage._reset.isHidden()
        garage.step(row.param, 1)
        assert row.value.text() == '#3 ?'                    # not in the driver's files: no invented text
        garage.reset_hypothetical()
        assert garage.hypothetical() == {} and row.value.text() == 'P2'
        assert tuple(base.parameters) == params              # the loaded setup is untouched
        assert hashlib.sha256((tmp_path / 'base.svm').read_bytes()).hexdigest() == before
        garage.step(garage._rows[('REARWING', 'RWSetting')].param, -1)
        garage.step(garage._rows[('REARWING', 'RWSetting')].param, -1)
        assert garage.hypothetical()[('REARWING', 'RWSetting')] == 0   # never below index 0
    finally:
        garage.close()


def test_wheels_sit_at_the_car_corners_and_the_illustration_is_credited(qapp, tmp_path):
    from stintoryx.ui.widgets.race_setup_garage import SetupGarage
    base, _ = _setups(tmp_path)
    from PySide6.QtWidgets import QLabel
    from stintoryx.ui.i18n import tr
    garage = SetupGarage()
    garage.resize(1900, 1000)
    garage.show()
    try:
        garage.set_setups(base)
        garage.show_category('tyres')
        grid = garage._stage.widget().layout()
        cells = {}
        for i in range(grid.count()):
            item = grid.itemAt(i)                                # a box, the car, or the column of LMU groups
            widgets = [item.widget()] if item.widget() else \
                [item.layout().itemAt(j).widget() for j in range(item.layout().count())]
            heads = [c.text() for w in widgets if w for c in w.findChildren(QLabel) if c.objectName() == 'CardLabel']
            cells[grid.getItemPosition(i)[:2]] = heads[0] if heads else type(widgets[0]).__name__
        assert cells[(1, 0)] == tr('race_garage.fl').upper() and cells[(1, 2)] == tr('race_garage.fr').upper()
        assert cells[(2, 0)] == tr('race_garage.rl').upper() and cells[(2, 2)] == tr('race_garage.rr').upper()
        assert cells[(1, 1)] == 'CarView' and (1, 3) not in cells        # no third element on the tyres page
        assert cells[(1, 4)] == tr('race_garage.group.brakes').upper()     # the Brakes group beside the car
        # 'Synthetic_GT3 Hypercar': the Hypercar model when its views exist (credited), else the silhouette (said so).
        info = garage._info_text.text()
        assert ('CC-BY' in info and 'no tu coche' in info or 'not your car' in info) if garage._credit \
            else tr('race_garage.no_model') in info
        garage.show_category('chassis')
        assert '+1.6' in garage._heights.text()
        # GARAGE-05: on Driveline the car sits under Differential + Gears (beside the full-height Engine +
        # Electronics column), not in the strip left under the tallest column.
        garage.show_category('driveline')
        qapp.processEvents()
        grid = garage._stage.widget().layout()
        car = next(grid.itemAt(i).widget() for i in range(grid.count())
                   if type(grid.itemAt(i).widget()).__name__ == 'CarView')
        assert grid.getItemPosition(grid.indexOf(car)) == (1, 1, 1, 2)
        assert grid.getItemPosition(0) == (0, 0, 2, 1)                  # Engine + Electronics: both rows
        assert car.height() >= garage._stage.viewport().height() // 3
    finally:
        garage.close()



def test_a_narrow_window_wraps_the_side_groups_instead_of_scrolling_sideways(qapp, tmp_path):
    from stintoryx.ui.widgets.race_setup_garage import SetupGarage
    base, _ = _setups(tmp_path)
    garage = SetupGarage()
    garage.resize(1250, 850)                      # not maximised (about half a 1440p screen + sidebar)
    garage.show()
    try:
        garage.set_setups(base)
        for cat in ('tyres', 'driveline', 'chassis'):
            garage.show_category(cat)
            for _ in range(3):
                qapp.processEvents()
            assert garage._narrow and garage._stage.horizontalScrollBar().maximum() == 0, cat
        garage.resize(2400, 1000)                     # maximised again: back to the wide layout
        for _ in range(3):
            qapp.processEvents()
        assert not garage._narrow
    finally:
        garage.close()


def test_studio_models_are_picked_by_exact_svm_identity_or_class_default_never_by_name(tmp_path):
    import json
    from stintoryx.ui.widgets.race_car_render import pick

    def asset(asset_id, category, manifest=None):
        folder = tmp_path / asset_id
        folder.mkdir()
        (folder / 'card.json').write_text(json.dumps({
            'kind': 'nexo_vehicle_asset', 'version': 1, 'id': asset_id, 'title': asset_id, 'author': 'a',
            'license': 'l', 'category': category, 'triangles': 1, 'vertices_sha256': '0'}), encoding='utf-8')
        if manifest:
            (folder / 'vehicle.json').write_text(json.dumps(manifest), encoding='utf-8')
    asset('generic_hyper', 'hypercar')
    asset('studio_499p', 'hypercar', {'lmu': {'default_for_classes': []},
                                      'nexo_host': {'svm_vehicle_classes_exact': ['Ferrari_499P Hypercar WEC2026']}})
    asset('studio_oreca', 'lmp2', {'lmu': {'default_for_classes': ['LMP2', 'LMP2_ELMS']},
                                   'nexo_host': {'svm_vehicle_classes_exact': ['LMP2 Oreca_07 WEC2026']}})
    name = lambda car: (lambda a, k: (a.id if a else None, k))(*pick(car, tmp_path))
    assert name('Ferrari_499P Hypercar WEC2026') == ('studio_499p', 'exact')
    assert name('Ferrari_499P Hypercar WEC2027') == ('generic_hyper', 'generic')     # no substring guess
    assert name('Hypercar Toyota_GR010 WEC2026') == ('generic_hyper', 'generic')     # never another make's model
    assert name('ELMS2027 LMP2_ELMS Oreca_07') == ('studio_oreca', 'class_default')
    assert name('GT3 Mercedes_AMG_GT3 WEC2026') == (None, None)                      # silhouette


def test_imported_studio_cars_match_only_their_own_svm_identity(qapp):
    """Real private imports (data/vehicles, gitignored): five studio cars, each by its exact .svm string."""
    from stintoryx.tracks.race_vehicle_assets import DEFAULT_DIR
    from stintoryx.ui.i18n import set_current_language
    from stintoryx.ui.widgets import race_car_render as render
    if not (DEFAULT_DIR / 'nexo_tr010_hybrid' / 'vehicle.json').is_file():
        pytest.skip('Vehicle Studio packages not imported on this machine')
    expected = {'Ferrari_499P Hypercar WEC2026': 'nexo_499p_glb', 'LMP2 Oreca_07 WEC2026': 'nexo_oreca07_lmp2',
                'GT3 McLaren_720S_LMGT3_Evo WEC2026': 'nexo_mclaren720s_gt3',
                'Hypercar Toyota_GR010 WEC2026': 'nexo_tr010_hybrid',
                'Cadillac_V_lmdh Hypercar WEC2026': 'nexo_cadillac_vr'}
    for car, asset_id in expected.items():
        asset, kind = render.pick(car)
        assert (asset.id, kind) == (asset_id, 'exact'), car
    # Other hypercars never get a studio model by class or make: the generic category picture, labelled so.
    for car in ('BMW_M_Hybrid Hypercar WEC2026', 'Genesis_GMR001 Hypercar WEC2026',
                'AstonMartin_Valkyrie Hypercar WEC2025', 'Toyota_GR010 Hypercar WEC2026'):
        assert render.pick(car)[1] in ('generic', None), car
    set_current_language('es-ES')
    render._cache.clear()
    cadillac = render.views('Cadillac_V_lmdh Hypercar WEC2026')[2]
    assert 'Representación' in cadillac and '2023' in cadillac and 'no reproducción exacta' in cadillac
    assert 'Representación' in render.views('GT3 McLaren_720S_LMGT3_Evo WEC2026')[2]   # 2020 body for the Evo
    assert render.views('Hypercar Toyota_GR010 WEC2026')[2].startswith('Modelo de este coche')
    assert render.side_wheels('Hypercar Toyota_GR010 WEC2026') and render.side_wheels('Cadillac_V_lmdh Hypercar WEC2026')
    render._cache.clear()


def test_ride_heights_pose_the_body_at_real_scale_and_revert(qapp, tmp_path):
    from PySide6.QtGui import QColor, QImage
    from stintoryx.ui.i18n import tr
    from stintoryx.ui.widgets.race_setup_garage import CarView, SetupGarage, interpolate
    # Interpolation only between indices seen in the driver's files, with one constant step.
    seen = {0: '4.0 cm', 10: '5.0 cm'}
    assert interpolate(seen, 3) == '4.3 cm' and interpolate(seen, 11) is None
    assert interpolate({0: '4.0 cm', 1: '4.1 cm', 3: '4.4 cm'}, 2) is None       # uneven step: no guess
    assert interpolate({0: '4.0 cm', 2: '40 mm'}, 1) is None                       # mixed units
    side = QImage(400, 100, QImage.Format.Format_ARGB32)
    side.fill(QColor('red'))
    car = CarView(side, wheels=((80, 70, 30), (320, 70, 30)), px_per_m=100.0, aero=True)
    assert car._body.pixelColor(80, 70).alpha() == 0 and car._body.pixelColor(200, 40).alpha() == 255
    assert car._image.pixelColor(80, 70).alpha() == 255          # the wheels are drawn from the untouched image
    car.resize(800, 300)
    car.set_lift((0.004, -0.002))
    car.grab()                                                   # paints without error
    base, _ = _setups(tmp_path)          # FL ride height 5.0 cm (index 10), RL 6.6 cm (index 6)
    params = tuple(base.parameters)
    garage = SetupGarage()
    garage.resize(1900, 1000)
    garage.show()
    try:
        garage.set_setups(base, None, {('FRONTLEFT', 'RideHeightSetting'): {10: '5.0 cm', 12: '5.2 cm'}})
        garage.show_category('chassis')
        assert garage._lift() == (0.0, 0.0) and garage._pose_note.text() == tr('race_garage.no_pose')
        row = garage._rows[('FRONTLEFT', 'RideHeightSetting')]     # the heights sit on the chassis page
        garage.step(row.param, 1)                                   # +1 index = +1 mm, derived from the files
        assert row.value.text() == '≈ 5.1 cm'
        rear, front = garage._lift()
        assert rear == 0.0 and abs(front - 0.001) < 1e-9
        garage.step(row.param, 3)                                   # beyond the indices seen: no movement
        assert garage._lift() is None and row.value.text() == '#14 ?'
        garage.step(row.param, -4)                                  # back to the .svm value
        assert garage._lift() == (0.0, 0.0) and garage.hypothetical() == {}
        assert tuple(base.parameters) == params
        garage._toggle_aero(False)
        assert not garage._car.show_aero and not garage._show_aero
    finally:
        garage.close()


def test_class_picks_the_credited_model_or_falls_back(qapp):
    from stintoryx.ui.widgets import race_car_render
    assert race_car_render.category_for('Cadillac_V_lmdh Hypercar WEC2026') == 'hypercar'
    assert race_car_render.category_for('GT3 McLaren_720S_LMGT3_Evo WEC2026') == 'lmgt3'
    assert race_car_render.category_for('Oreca07 LMP2') == 'lmp2' and race_car_render.category_for('Kart') is None
    top, side, credit = race_car_render.views('Kart')
    assert credit is None and not top.isNull() and not side.isNull()


def test_setup_section_shows_the_garage_first_and_keeps_compare_secondary(qapp, tmp_path):
    from stintoryx.ui.widgets.race_engineer import RaceEngineerView
    base, cand = (write_svm(tmp_path / 'svm', 'base.svm'), write_svm(tmp_path / 'svm', 'cand.svm', {'VM_REAR_WING': 3}))
    view = RaceEngineerView(journal_path=tmp_path / 'journal.json')
    try:
        view.set_folder(tmp_path / 'svm')
        assert view._pickers[False].count() == 3     # '— pick —' + the two .svm
        view._pickers[False].setCurrentIndex(view._pickers[False].findText('base.svm'))
        view._pick(False)
        assert view._setup_views.stack.currentWidget() is view._garage and view._garage._title.text() == 'base.svm'
        compare = view._setup_views.stack.widget(1)
        assert compare.isAncestorOf(view._pickers[True]) and compare.isAncestorOf(view._table)
        view.load_setup(cand, True)
        assert '1' in view._garage._cand_line.text() and view._table.rowCount() == 1
        # The folder's .svm name hypothetical indices: index 3 of the rear wing is the candidate's text.
        assert view._garage._evidence[('REARWING', 'RWSetting')][3] == 'P2'
    finally:
        view.close()


def test_a_narrow_side_page_shows_the_whole_car_first_and_follows_monitor_changes(qapp, tmp_path):
    """UI-VALIDATION-01: at 1440p with Windows scaling the side pages go narrow; the car was pushed under the groups at
    its 60 px minimum (cut off). Now it comes first, whole in the stage at rest, at least half the stage when the groups need the rest; every group stays
    reachable by scrolling; moving between monitors (resizes) keeps it whole and the wide layout comes back."""
    from PySide6.QtCore import QPoint, QRect
    from stintoryx.ui.widgets.race_setup_garage import CarView, SetupGarage
    base, _ = _setups(tmp_path)
    garage = SetupGarage()
    garage.show()

    def settle():
        for _ in range(4):
            qapp.processEvents()

    def car_rect():
        car = garage._stage.widget().findChildren(CarView)[0]
        return car, QRect(car.mapTo(garage._stage.viewport(), QPoint(0, 0)), car.size())
    try:
        garage.set_setups(base)
        for size, narrow in (((2400, 1300), False), ((1250, 700), True), ((1250, 900), True), ((2400, 1300), False)):
            garage.resize(*size)
            settle()
            for cat in ('driveline', 'chassis'):
                garage.show_category(cat)
                settle()
                assert garage._narrow is narrow, (size, cat)
                car, r = car_rect()
                vp = garage._stage.viewport().rect()
                assert garage._stage.verticalScrollBar().value() == 0
                assert vp.contains(r), (size, cat, r, vp)                    # whole, at rest
                assert car.height() >= (170 if cat == 'chassis' else 120), (size, cat)
                if narrow:
                    assert r.top() <= 4                                            # the car comes first
                    bottom = max(QRect(w.mapTo(garage._stage.widget(), QPoint(0, 0)), w.size()).bottom()
                                 for w in garage._rows.values())
                    bar = garage._stage.verticalScrollBar()
                    assert bottom <= vp.height() + bar.maximum()            # every setting reachable
                    assert garage._stage.horizontalScrollBar().maximum() == 0
    finally:
        garage.close()
