"""Vista previa puramente lógica de decisiones de radio de Stintoryx.

NO emite audio, no muestra widgets, no conecta a LMU, no guarda textos ni
consultas y no verifica físicamente un origen de telemetría. Usa el árbitro
existente. Se destina a ensayos MANUALES con eventos sintéticos, nunca a
anunciar seguridad de carrera basándose en bytes no interpretados.
"""
from __future__ import annotations

from dataclasses import dataclass

from stintoryx.radio.dispatcher import RadioDispatcher, RadioFrame, RadioPolicy

_SOURCES = ("safety", "traffic", "multiclass", "strategy", "coaching")
_LANGUAGES = ("es-ES", "en-US")


@dataclass(frozen=True)
class RadioPreviewOutput:
    """Decisión elegible, NO mensaje enviado realmente a HUD/TTS."""
    code: str
    source: str
    priority: int
    text: str
    language: str
    hud_would_display: bool
    voice_would_speak: bool
    preview_only: bool = True


@dataclass(frozen=True)
class RadioPreviewTotals:
    frames_processed: int
    frames_without_output: int
    decisions: int
    by_source: tuple[tuple[str, int], ...]
    preview_only: bool = True


class RadioPreview:
    """Adaptador simple para preparar el posterior widget de radio.

    Un paso = un frame = una decisión máxima. No mantiene ninguna cola.
    Únicamente guarda contadores agregados y el estado de deduplicación del
    RadioDispatcher original. Los textos devueltos los controla el llamante.
    """

    def __init__(self, policy: RadioPolicy | None = None) -> None:
        self._dispatcher = RadioDispatcher(policy)
        self.reset()

    def reset(self) -> None:
        self._dispatcher.reset()
        self._frames = 0
        self._empty = 0
        self._decisions = 0
        self._counts = dict.fromkeys(_SOURCES, 0)

    def step(self, frame: RadioFrame, *, language: str = "es-ES") -> RadioPreviewOutput | None:
        """Evaluar un frame de pruebas con un idioma soportado.

        Una selección de idioma inválida falla ANTES de tocar el árbitro para
        evitar que un fallo de UI consuma un episodio de alerta.
        """
        if language not in _LANGUAGES or not isinstance(language, str):
            raise ValueError("Idioma no compatible en vista previa")
        decision = self._dispatcher.process(frame)
        self._frames += 1
        if decision is None:
            self._empty += 1
            return None
        self._decisions += 1
        self._counts[decision.source] += 1
        return RadioPreviewOutput(
            code=decision.code,
            source=decision.source,
            priority=decision.priority,
            text=decision.message_es if language == "es-ES" else decision.message_en,
            language=language,
            hud_would_display=decision.display,
            voice_would_speak=decision.speak,
        )

    def totals(self) -> RadioPreviewTotals:
        return RadioPreviewTotals(
            frames_processed=self._frames,
            frames_without_output=self._empty,
            decisions=self._decisions,
            by_source=tuple((source, self._counts[source]) for source in _SOURCES),
        )
