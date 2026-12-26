"""RE-UX-UNIFY-01: braking-event items are created by Qt, so clear() never releases Shiboken wrappers.

The intermittent crash was a null read in Shiboken::BindingManager::releaseWrapper, reached from
QListWidget::clear() -> destructor of a Python-created QListWidgetItem (native stack captured).
"""
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')


def test_event_items_are_qt_owned_and_keep_text_tooltip_and_navigation():
    from PySide6.QtWidgets import QApplication
    from shiboken6 import Shiboken
    from stintoryx.ui.widgets.race_event_nav import BrakeEventNavigator
    app = QApplication.instance() or QApplication([])
    nav = BrakeEventNavigator()
    events = [{'index': i + 1, 'start_s': float(i), 'end_s': i + .5, 'start_m': 10.0 * i, 'end_m': 10.0 * i + 5,
               'peak_brake': .8, 'minimum_speed_mps': 30.0, 'event_class': 'dynamic'} for i in range(5)]
    focused = []
    nav.event_focused.connect(lambda row, ev: focused.append(ev['index']))
    try:
        for _ in range(3):                                   # refill: the clear() of the crash
            nav.load_events(events, 100.0, None)
            item = nav._list.item(0)
            assert not Shiboken.createdByPython(item)        # no Python wrapper subclass to release
            assert item.text().startswith('#1 ') and '100.000' in item.toolTip()
            del item
            nav._list.setCurrentRow(2)
            app.processEvents()
        assert focused[-1] == 3 and nav._list.count() == 5
        nav.load_events([], 0.0, None)
        assert nav._list.count() == 0
    finally:
        nav.close()
        nav.deleteLater()
