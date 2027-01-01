"""Button-driven synthetic preview. No audio backend, event bus or LIVE input."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget, QVBoxLayout, QPushButton, QTableWidgetItem
from stintoryx.radio import RadioPolicy
from stintoryx.radio.preview import RadioPreview
from stintoryx.radio.demo_preview import example_frames
from stintoryx.ui.i18n import tr, current_language
from stintoryx.ui.widgets.race_history_panel import text_label, read_only_table


class RaceRadioPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        area = QVBoxLayout(self)
        area.addWidget(text_label(tr('race_radio.notice')))
        run = QPushButton(tr('race_radio.run'));run.clicked.connect(self.run_demo)
        area.addWidget(run, 0, Qt.AlignLeft)
        # RE-UX-UNIFY-01: the latest call stands out above the full log.
        self._last = text_label()
        self._last.setObjectName('SectionHeading')
        area.addWidget(self._last)
        self._table = read_only_table(('race_radio.time','race_radio.source','race_radio.message'))
        area.addWidget(self._table, 1)
        self._status = text_label();area.addWidget(self._status)
        clear = QPushButton(tr('race_radio.clear'));clear.clicked.connect(self.clear)
        area.addWidget(clear, 0, Qt.AlignLeft)
        self.clear()

    def clear(self):
        self._table.setRowCount(0)
        self._last.setText('')
        self._status.setText(tr('race_radio.empty'))

    def run_demo(self):
        self.clear()
        preview = RadioPreview(RadioPolicy(voice_enabled=False))
        try:
            frames = example_frames()
            self._table.setRowCount(len(frames))
            for row, frame in enumerate(frames):
                result = preview.step(frame, language=current_language())
                values = (f'{frame.timestamp_s:.1f}',tr(f'race_radio.{result.source}') if result else '—',
                          result.text if result else tr('race_radio.no_output'))
                for col,value in enumerate(values):self._table.setItem(row,col,QTableWidgetItem(value))
            spoken = [row for row in range(len(frames)) if self._table.item(row, 2).text() != tr('race_radio.no_output')]
            if spoken:
                last = spoken[-1]
                self._last.setText(tr('race_radio.last').format(time=self._table.item(last, 0).text(),
                                                                 message=self._table.item(last, 2).text()))
                for col in range(3):
                    item = self._table.item(last, col)
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                self._table.scrollToItem(self._table.item(last, 0))
            totals = preview.totals()
            self._status.setText(tr('race_radio.summary').format(frames=totals.frames_processed,
                decisions=totals.decisions,silent=totals.frames_without_output))
        except (TypeError,ValueError):
            self._table.setRowCount(0)
            self._status.setText(tr('race_radio.error'))
        finally:
            preview.reset()
