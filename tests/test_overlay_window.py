"""Input overlay window, its process and its page. Nothing is ever shown on the desktop."""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
pytest.importorskip('PySide6')
from PySide6.QtGui import QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from stintoryx.core.paths import worker_command  # noqa: E402
from stintoryx.i18n import set_current_language  # noqa: E402
from stintoryx.overlay.config import OverlayConfig, load_config  # noqa: E402
from stintoryx.overlay.demo import DemoSource  # noqa: E402
from stintoryx.overlay.history import InputHistory  # noqa: E402
from stintoryx.overlay.samples import (InputOrigin, InputSample, InputSampler, SamplerStatus,  # noqa: E402
                                       SourceState)
from stintoryx.ui.overlay import win32  # noqa: E402
from stintoryx.ui.overlay.page import OverlayPage  # noqa: E402
from stintoryx.ui.overlay.renderer import STATE_LABELS, OverlaySceneRenderer  # noqa: E402
from stintoryx.ui.overlay.styles import VISUAL_STYLES  # noqa: E402
from stintoryx.ui.overlay.trace import Trace  # noqa: E402
from stintoryx.ui.overlay.window import InputOverlayWindow  # noqa: E402

QUIET_KEYS = {'toggle_hotkey': 'Ctrl+Alt+Shift+F22', 'edit_hotkey': 'Ctrl+Alt+Shift+F23'}


@pytest.fixture(scope='module')
def app():
    return QApplication.instance() or QApplication([])


def wait_for(app, condition, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


# ---- graph lines
def points(trace):
    return [[(p.x(), p.y()) for p in line] for line in trace.lines]


def test_a_one_sample_peak_survives_any_grouping():
    for at in range(20, 40):
        trace = Trace()
        for i in range(100):
            trace.add(i // 7, i * 0.6, 3.0 if i == at else 100.0)
        assert min(y for line in points(trace) for _, y in line) == 3.0


def test_kept_points_never_move_and_flat_runs_cost_two():
    trace, kept = Trace(), []
    for i in range(300):
        trace.add(i // 4, i * 0.6, 50 + 40 * math.sin(i / 9))
        now = points(trace)[0]
        assert now[:len(kept)] == kept
        kept = now
    flat = Trace()
    for i in range(1000):
        flat.add(i // 4, i * 0.6, 100.0)
    assert len(points(flat)[0]) <= 3


def test_nan_breaks_the_line_and_trim_forgets_what_left():
    trace = Trace()
    for i in range(50):
        trace.add(i // 4, float(i), math.nan if 20 <= i < 30 else i % 5)
    trace.cut()
    first, second = points(trace)
    assert first[-1][0] == 19 and second[0][0] == 30
    trace.trim(25)
    assert len(trace.lines) == 1
    trace.trim(1000)
    assert trace.lines == []


def test_drawing_leaves_the_line_as_it_was(app):
    trace = Trace()
    for i in range(33):
        trace.add(i // 4, float(i), i % 7)
    before = points(trace)
    image = QImage(64, 16, QImage.Format_RGB32)
    painter = QPainter(image)
    trace.draw(painter)
    trace.draw(painter, floor=16.0)
    painter.end()
    assert points(trace) == before


# ---- renderer
def picture(renderer, status, history, now, config, *, edit=False, size=(470, 128)):
    image = QImage(*size, QImage.Format_RGB32)
    painter = QPainter(image)
    renderer.render(painter, *size, 1.0, config, status, history, now, edit_mode=edit)
    painter.end()
    return image


@pytest.mark.parametrize('style', VISUAL_STYLES)
@pytest.mark.parametrize('size', [(220, 76), (470, 128), (1200, 420)])
def test_every_finish_and_state_draws(app, style, size):
    config = OverlayConfig(visual_style=style, performance_profile='standard')
    history, renderer = InputHistory(), OverlaySceneRenderer()
    sample = InputSample(0.5, None, 1.0, -0.4, InputOrigin.LMU_RECEIVED)
    for i in range(300):
        history.append(i / 100, abs(math.sin(i / 20)), None if i == 200 else 0.4)
    live = picture(renderer, SamplerStatus(SourceState.CONNECTED, 'ok', sample), history, 3.0, config, size=size)
    for state in STATE_LABELS:
        assert picture(renderer, SamplerStatus(state, 'x'), history, 3.0, config, size=size) != live
    picture(renderer, SamplerStatus(SourceState.CONNECTED, 'ok', sample), history, 3.0, config, size=size, edit=True)


def test_the_demonstration_is_always_marked(app):
    for graph in (True, False):
        config, history = OverlayConfig(show_graph=graph), InputHistory()
        images = [picture(OverlaySceneRenderer(), SamplerStatus(
            SourceState.CONNECTED, 'ok', InputSample(0.5, 0.5, 0, 0, origin)), history, 1.0, config)
            for origin in (InputOrigin.DEMO, InputOrigin.LMU_RECEIVED)]
        assert images[0] != images[1]


def test_the_graph_stops_scrolling_once_the_past_has_left(app):
    config, history, renderer = OverlayConfig(history_seconds=3), InputHistory(), OverlaySceneRenderer()
    for i in range(100):
        history.append(i / 100, 0.5, 0.5)
    history.append_gap(1.0)
    lost = SamplerStatus(SourceState.DISCONNECTED, 'x')
    picture(renderer, lost, history, 2.0, config)
    assert renderer.scrolling
    picture(renderer, lost, history, 4.5, config)
    assert not renderer.scrolling


# ---- window
def test_hidden_costs_nothing_and_shown_starts_again(app):
    calls = []

    class Source(DemoSource):
        def start(self):
            super().start()
            calls.append('start')

        def stop(self):
            calls.append('stop')

    window = InputOverlayWindow(OverlayConfig(), InputSampler(Source(), InputHistory()))
    assert not window._timer.isActive() and calls == []
    for _ in range(2):
        window.show_overlay()
        assert window.sampler.running and window._timer.isActive()
        window.hide_overlay()
        assert not window.sampler.running and not window._timer.isActive()
    assert calls == ['start', 'stop'] * 2
    window.shut_down()


def test_a_missing_monitor_does_not_overwrite_the_saved_place(app):
    window = InputOverlayWindow(OverlayConfig(x=-9000, y=10), InputSampler(DemoSource(), InputHistory()))
    committed = []
    window.geometry_committed.connect(lambda *g: committed.append(g))
    window.recover_position(persist=False)
    assert window.config.x == -9000 and window.x() >= 0 and not committed
    window.recover_position(force_default=True)
    assert committed == [window.geometry().getRect()]
    window.shut_down()


@pytest.mark.parametrize('spec, valid', [('Ctrl+Alt+O', True), ('F9', True), ('Shift+F9', True), ('O', False),
                                         ('Shift+O', False), ('Ctrl+', False), ('Ctrl+Alt+Ñ', False), (None, False)])
def test_shortcuts_never_take_a_plain_letter(spec, valid):
    assert (win32.parse_hotkey(spec) is not None) is valid


@pytest.mark.skipif(sys.platform != 'win32', reason='Win32 window styles')
def test_real_window_styles_without_showing_it():
    """A real Win32 window (never shown): transparent to clicks while driving, and only this process yields."""
    code = '''
import ctypes, json, psutil
from PySide6.QtWidgets import QApplication
app = QApplication([])
from stintoryx.overlay.config import OverlayConfig
from stintoryx.overlay.demo import DemoSource
from stintoryx.overlay.history import InputHistory
from stintoryx.overlay.samples import InputSampler
from stintoryx.ui.overlay import win32
from stintoryx.ui.overlay.window import InputOverlayWindow
w = InputOverlayWindow(OverlayConfig(window_opacity=0.5), InputSampler(DemoSource(), InputHistory()))
hwnd = int(w.winId())
w._apply_win32_styles(); driving = win32.get_ex_style(hwnd)
w._edit_mode = True; w._apply_win32_styles(); editing = win32.get_ex_style(hwnd)
alpha = ctypes.c_ubyte()
ctypes.windll.user32.GetLayeredWindowAttributes(ctypes.c_void_p(hwnd), None, ctypes.byref(alpha), None)
before = psutil.Process().nice(); win32.set_self_below_normal_priority(True); below = psutil.Process().nice()
print(json.dumps([driving, editing, alpha.value, w.isVisible(), int(before), int(below), int(psutil.Process().parent().nice())]))
'''
    done = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=60,
                          env={**os.environ, 'QT_QPA_PLATFORM': 'windows'})
    assert done.returncode == 0, done.stderr
    driving, editing, alpha, visible, _before, below, parent = json.loads(done.stdout)
    through = win32.WS_EX_TRANSPARENT | win32.WS_EX_NOACTIVATE
    always = win32.WS_EX_LAYERED | win32.WS_EX_TOPMOST | win32.WS_EX_TOOLWINDOW
    assert driving & through == through and driving & always == always
    assert editing & through == 0 and editing & always == always
    assert 126 <= alpha <= 129 and not visible
    assert below == 0x4000 and parent != 0x4000


# ---- process
@pytest.fixture
def worker():
    program, *args = worker_command('stintoryx.ui.overlay.worker')
    process = subprocess.Popen([program, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                               stderr=subprocess.PIPE, env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen'})
    yield process
    if process.poll() is None:
        process.kill()
    process.communicate()


def test_the_process_ends_when_stintoryx_does(worker):
    worker.stdin.write('not json\n[]\n' + json.dumps(
        {'config': {**OverlayConfig().to_dict(), **QUIET_KEYS}, 'lmu': None, 'visible': True, 'watch': True}) + '\n')
    worker.stdin.flush()
    seen = {}
    while not {'visible', 'status', 'diagnostics'} <= set(seen):
        seen.update(json.loads(worker.stdout.readline()))
    assert seen['visible'] is True and seen['status']['origin'] == 'demo'
    worker.stdin.close()
    assert worker.wait(10) == 0
    assert worker.stderr.read() == ''


# ---- page
@pytest.fixture
def page(app, tmp_path):
    folders = SimpleNamespace(install=lambda: SimpleNamespace(root=None))
    path = tmp_path / 'overlay.json'
    path.write_text(json.dumps(QUIET_KEYS), encoding='utf-8')
    page = OverlayPage(folders, path=path)
    yield page
    page.shutdown()


def test_page_starts_controls_and_stops_the_overlay(app, page):
    page.power.click()
    assert wait_for(app, lambda: page._status is not None), page.state.text()
    pid = page.client.process_id()
    assert page._visible and page._status['origin'] == 'demo'
    page.recover.click()
    assert wait_for(app, lambda: page.config.x is not None)
    page.client.send({'visible': False})
    assert wait_for(app, lambda: not page._visible) and page.client.running
    page.power.click()
    assert not page.client.running
    import psutil
    assert not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    page.shutdown()
    assert load_config(page._path).x == page.config.x


def test_a_crash_is_reported_and_not_retried(app, page):
    page.power.click()
    assert wait_for(app, lambda: page._visible)
    page.client._process.kill()
    assert wait_for(app, lambda: not page.client.running)
    assert not page.problem.isHidden() and page.power.isEnabled()


def test_the_authorization_is_explicit_and_never_saved(app, page):
    assert not page.authorize.isChecked() and page._lmu() is None
    page.authorize.setChecked(True)
    assert page._lmu() == {'headers': None}
    page.controls['visual_style'].setCurrentIndex(2)
    page.shutdown()
    saved = page._path.read_text(encoding='utf-8')
    assert 'minimal_pro' in saved and 'headers' not in saved and 'lmu' not in saved
    assert not OverlayPage(page._lmu_folders, path=page._path).authorize.isChecked()


def test_a_wrong_shortcut_is_refused(app, page):
    field = page.controls['toggle_hotkey']
    for wrong in ('O', QUIET_KEYS['edit_hotkey']):
        field.setText(wrong)
        field.editingFinished.emit()
        assert field.text() == page.config.toggle_hotkey == QUIET_KEYS['toggle_hotkey']


def test_every_text_of_the_page_has_english(app, page, monkeypatch):
    from stintoryx.ui.overlay import page as module, renderer
    from stintoryx.ui.studio import texts
    missing = []
    monkeypatch.setattr(module, 'ui', lambda s, **v: (s in texts.ENGLISH or missing.append(s)) and texts.ui(s, **v) or s)
    OverlayPage(page._lmu_folders, path=page._path).shutdown()
    missing += [t for table in (module.STATES, module.REASONS, module.HOTKEY_RESULTS, renderer.STATE_LABELS)
                for t in table.values() if t not in texts.ENGLISH]
    names = {name for name, _ in module.STYLES} | {f'{s} s' for s in (3, 5, 10, 15)}
    assert set(missing) <= names
    set_current_language('es-ES')
