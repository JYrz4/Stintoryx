"""Demo sin dependencias, sin LMU ni audio. python -m stintoryx.radio.demo_preview"""
from __future__ import annotations

from stintoryx.radio.dispatcher import RadioCandidate, RadioFrame, RadioPolicy
from stintoryx.radio.preview import RadioPreview


def example_frames() -> tuple[RadioFrame, ...]:
    """Fixed synthetic fixtures; never fed by a game producer."""
    return (
        RadioFrame(1.0, "synthetic-session", True, True, False, (
            RadioCandidate("evt-fuel", "fuel_warning", "strategy", 45, 1.0,
                           "Revisar combustible", "Check fuel", True),
            RadioCandidate("evt-yellow", "yellow_flag", "safety", 100, 1.0,
                           "Bandera amarilla", "Yellow flag", True),
        )),
        RadioFrame(1.2, "synthetic-session", True, True, False, (
            RadioCandidate("evt-yellow", "yellow_flag", "safety", 100, 1.0,
                           "Bandera amarilla", "Yellow flag", True),
        )),
        RadioFrame(4.0, "synthetic-session", True, True, False, (
            RadioCandidate("evt-fuel", "fuel_warning", "strategy", 45, 4.0,
                           "Revisar combustible", "Check fuel", True),
        )),
        RadioFrame(4.5, "synthetic-session", False, True, False, ()),
    )


def main() -> None:
    print("Stintoryx Radio — SIMULACION LOCAL. No se emite voz ni se lee LMU.")
    preview = RadioPreview(RadioPolicy(voice_enabled=False))
    examples = example_frames()
    for frame in examples:
        result = preview.step(frame, language="es-ES")
        if result is not None:
            print(f"PREVIEW [{result.source}] {result.text} (audio real: NUNCA)")
        else:
            print("PREVIEW [sin salida]")
    totals = preview.totals()
    print(f"Frames: {totals.frames_processed}; decisiones: {totals.decisions}; silenciados: {totals.frames_without_output}")


if __name__ == "__main__":
    main()
