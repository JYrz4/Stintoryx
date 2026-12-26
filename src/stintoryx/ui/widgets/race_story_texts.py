"""RACE-DATA-01: texts of the race reconstruction inside Historial > Análisis de carrera (ES/EN).

shortcut: migrate these keys to `race_analysis.*` in es_ES.py / en_US.py when the shared catalogs reopen.
"""
from __future__ import annotations

from stintoryx.ui.i18n import current_language

TEXTS: dict[str, dict[str, str]] = {
    "es-ES": {
        "tab": "Reconstrucción",
        "intro": "Grabaciones de esta carrera solo con evidencia: misma inscripción LMU, clase, circuito, trazado y tipo; hora UTC de LMU (nunca la local); y vueltas que empiezan en el mismo instante de sesión con el mismo tiempo LMU al milisegundo. LMU no guarda el piloto en una grabación: NO DISPONIBLE.",
        "col.file": "Grabación", "col.status": "Vinculación", "col.laps": "Vueltas coincidentes", "col.clock": "Reloj (s)",
        "col.time": "Hora UTC", "col.why": "Motivos",
        "st.confirmed": "CONFIRMADA", "st.probable": "PROBABLE (no certificable)", "st.incompatible": "INCOMPATIBLE",
        "st.insufficient": "INFORMACIÓN INSUFICIENTE",
        "t.ok": "dentro", "t.earlier_sitting": "tanda anterior", "t.differs": "fuera", "t.unknown": "—",
        "why.entry": "otra inscripción", "why.class": "otra clase", "why.circuit": "otro circuito", "why.layout": "otro trazado",
        "why.session": "otro tipo de sesión", "why.time": "fuera de la hora de la sesión", "why.lap_times": "mismo instante con otro tiempo de vuelta",
        "why.clock": "reloj inestable", "why.numbering": "numeración irregular", "why.no_common_laps": "ninguna vuelta en común",
        "why.no_session_utc": "sin hora UTC propia de la sesión", "why.few_laps": "menos de 3 vueltas comparables",
        "why.identity_unknown": "falta un dato de identidad", "why.ambiguous": "otra grabación reclama las mismas vueltas",
        "tl.lap": "Vuelta", "tl.stint": "Stint", "tl.xml": "XML · tiempo", "tl.p": "XML · pos.", "tl.pit": "XML · boxes",
        "tl.file": "Grabación", "tl.n": "Vuelta propia", "tl.tel": "Grabación · tiempo", "tl.gps": "GPS (s)", "tl.ok": "Coincide",
        "tl.temp": "Pista °C", "yes": "sí", "no": "no", "na": "—", "in": "entra", "out": "sale",
        "cover": "Cronología: {laps} vueltas del XML (MEDIDO por LMU); {covered} con su vuelta de una grabación CONFIRMADA (MEDIDO, D1); {extra} vueltas de grabación sin vuelta en el XML (formación o salida). Las vueltas sin grabación quedan sin telemetría: no se rellenan.",
        "none": "Ninguna grabación del catálogo se vincula con seguridad a esta carrera: la telemetría queda NO VERIFICADA.",
        "chain": "Tandas (resultados de LMU de esta misma carrera, guardada y reanudada): {rows}.",
        "chain.row": "{date} · {laps} v. ({carried} de tandas anteriores, {new} nuevas{replaced})",
        "chain.replaced": ", {n} vueltas vueltas a correr tras cargar un guardado",
        "chain.none": "Tandas: este resultado no repite vueltas de otros archivos de LMU.",
        "chain_btn": "Reconstruir tandas", "chain_reading": "Leyendo los resultados de LMU de esta inscripción y circuito…",
        "detail_btn": "Leer detalle de telemetría", "detail_reading": "Leyendo {file} en el lector aislado…",
        "detail_long": "La grabación dura {h} h: su lectura completa no se hace desde aquí (límite {max} h).",
        "detail_done": "Detalle de telemetría: {n} vueltas con temperatura de pista ({s} s de lectura).",
        "ab_btn": "Comparar vuelta rápida y lenta (A/B)", "lab_btn": "Abrir esta grabación en el Laboratorio",
        "comp_btn": "Centro de Competición", "lab_none": "Esta grabación no está en el índice del Entrenador (escanea Historial y analiza su identidad en el Entrenador).", "ab_none": "Comparar A/B necesita una vuelta rápida y otra lenta con su vuelta de grabación confirmada.",
        "pace": "Ritmo (vueltas verdes: cronometradas, sin boxes ni salida de boxes, desde la vuelta 2): mediana {median} s en {green} de {laps} vueltas; tendencia {trend} s/vuelta (CALCULADO).",
        "stint": "Stint {n} (vueltas {a}–{b}, {compound}): {green} verdes, mediana {median} s, dispersión {mad} s, tendencia {trend} s/vuelta{change}{state} (CALCULADO).",
        "stint.change": ", cambio observable {v} s entre sus 5 primeras y sus 5 últimas vueltas verdes (no se atribuye a los neumáticos: también cambian combustible, pista y tráfico)",
        "stint.incomplete": ", sin terminar (no se compara)", "stint.few": ", pocas vueltas verdes (no se compara)",
        "delta": "Stint {n} frente al {base} (mismo compuesto): mediana {d} s, dispersión {m} s (CALCULADO).",
        "slow": "Vueltas lentas repetidas (> mediana del stint + máx(3·MAD, 1 s)): {rows} (CALCULADO; sin causa).",
        "slow.row": "{lap} (+{over} s{contact})", "slow.contact": ", contacto en el XML",
        "fs": "Vueltas rápidas frente a lentas: tercio rápido {f} s, tercio lento {s} s (CALCULADO).",
        "stops": "Paradas (MEDIDO por LMU; pérdida CALCULADA = vuelta de entrada + vuelta de salida frente al ritmo verde, con el servicio incluido): {rows}.",
        "cond": "Condiciones ({n} vueltas verdes con temperatura de una grabación confirmada, rango {r} °C): tiempo de vuelta frente a temperatura ρ={t}; frente al orden de vuelta ρ={o} (CORRELACIÓN; el combustible y la evolución de la pista también cambian con el orden: ninguna es causa).",
        "cond.na": "Condiciones: NO DISPONIBLE (lee el detalle de telemetría de una grabación confirmada).",
        "weather": "Tiempo atmosférico según la grabación: {w} (MEDIDO).",
        "hyp": "HIPÓTESIS para el Ingeniero: lo anterior dice dónde y cuándo cambia el ritmo; las causas se comprueban con pruebas.",
    },
    "en-US": {
        "tab": "Reconstruction",
        "intro": "Recordings of this race only on evidence: same LMU entry, class, circuit, layout and type; LMU's UTC time (never the local one); and laps that start at the same session moment with the same LMU lap time to the millisecond. LMU writes no driver in a recording: NOT AVAILABLE.",
        "col.file": "Recording", "col.status": "Link", "col.laps": "Matching laps", "col.clock": "Clock (s)",
        "col.time": "UTC time", "col.why": "Reasons",
        "st.confirmed": "CONFIRMED", "st.probable": "PROBABLE (not certifiable)", "st.incompatible": "INCOMPATIBLE",
        "st.insufficient": "INSUFFICIENT INFORMATION",
        "t.ok": "inside", "t.earlier_sitting": "earlier sitting", "t.differs": "outside", "t.unknown": "—",
        "why.entry": "another entry", "why.class": "another class", "why.circuit": "another circuit", "why.layout": "another layout",
        "why.session": "another session type", "why.time": "outside the session's time", "why.lap_times": "same moment with another lap time",
        "why.clock": "unstable clock", "why.numbering": "irregular numbering", "why.no_common_laps": "no lap in common",
        "why.no_session_utc": "no UTC start of its own for the session", "why.few_laps": "fewer than 3 comparable laps",
        "why.identity_unknown": "an identity field is missing", "why.ambiguous": "another recording claims the same laps",
        "tl.lap": "Lap", "tl.stint": "Stint", "tl.xml": "XML · time", "tl.p": "XML · pos.", "tl.pit": "XML · pits",
        "tl.file": "Recording", "tl.n": "Own lap", "tl.tel": "Recording · time", "tl.gps": "GPS (s)", "tl.ok": "Agrees",
        "tl.temp": "Track °C", "yes": "yes", "no": "no", "na": "—", "in": "in", "out": "out",
        "cover": "Chronology: {laps} XML laps (MEASURED by LMU); {covered} with their lap of a CONFIRMED recording (MEASURED, D1); {extra} recording laps without an XML lap (formation or start). Laps without a recording have no telemetry: nothing is filled in.",
        "none": "No catalogue recording links safely to this race: the telemetry stays NOT VERIFIED.",
        "chain": "Sittings (LMU results of this same race, saved and resumed): {rows}.",
        "chain.row": "{date} · {laps} laps ({carried} from earlier sittings, {new} new{replaced})",
        "chain.replaced": ", {n} laps driven again after loading a save",
        "chain.none": "Sittings: this result repeats no laps of other LMU files.",
        "chain_btn": "Rebuild sittings", "chain_reading": "Reading the LMU results of this entry and circuit…",
        "detail_btn": "Read telemetry detail", "detail_reading": "Reading {file} in the isolated reader…",
        "detail_long": "The recording lasts {h} h: its full read is not done from here (limit {max} h).",
        "detail_done": "Telemetry detail: {n} laps with track temperature ({s} s to read).",
        "ab_btn": "Compare fast and slow lap (A/B)", "lab_btn": "Open this recording in the Lab",
        "comp_btn": "Competition Center", "lab_none": "This recording is not in the Coach index (scan History and analyse its identity in the Coach).", "ab_none": "Compare A/B needs a fast and a slow lap with their confirmed recording lap.",
        "pace": "Pace (green laps: timed, no pit in or out, from lap 2): median {median} s over {green} of {laps} laps; trend {trend} s/lap (CALCULATED).",
        "stint": "Stint {n} (laps {a}–{b}, {compound}): {green} green, median {median} s, spread {mad} s, trend {trend} s/lap{change}{state} (CALCULATED).",
        "stint.change": ", observable change {v} s between its first and last 5 green laps (not attributed to tyres: fuel, track and traffic change too)",
        "stint.incomplete": ", not finished (not compared)", "stint.few": ", few green laps (not compared)",
        "delta": "Stint {n} against {base} (same compound): median {d} s, spread {m} s (CALCULATED).",
        "slow": "Repeated slow laps (> stint median + max(3·MAD, 1 s)): {rows} (CALCULATED; no cause).",
        "slow.row": "{lap} (+{over} s{contact})", "slow.contact": ", contact in the XML",
        "fs": "Fast against slow laps: fast third {f} s, slow third {s} s (CALCULATED).",
        "stops": "Stops (MEASURED by LMU; CALCULATED loss = in-lap + out-lap against green pace, service included): {rows}.",
        "cond": "Conditions ({n} green laps with temperature from a confirmed recording, range {r} °C): lap time against temperature ρ={t}; against lap order ρ={o} (CORRELATION; fuel and track evolution also change with the order: neither is a cause).",
        "cond.na": "Conditions: NOT AVAILABLE (read the telemetry detail of a confirmed recording).",
        "weather": "Weather according to the recording: {w} (MEASURED).",
        "hyp": "HYPOTHESIS for the Engineer: the above says where and when the pace changes; causes are checked with tests.",
    },
}
# RACE-DATA-02
TEXTS["es-ES"].update({'chain_btn': 'Reconstruir la carrera entera', 'chain_failed': 'No se pudo reconstruir la carrera entera ({why}).', 'chain_done': 'Carrera entera: {n} resultados de LMU leídos en {s} s.', 'open_btn': 'Abrir selección en Telemetría', 'sel_none': 'Selecciona una vuelta, o varias seguidas, en la cronología.', 'sel_no_tel': 'Alguna vuelta elegida no tiene vuelta de grabación verificada: telemetría NO DISPONIBLE.', 'sel_sources': 'Las vueltas elegidas vienen de fuentes distintas: elige un tramo de una sola fuente.', 'sel_gap': 'Las vueltas elegidas no son consecutivas en su grabación.', 'lab_segment': 'Esas vueltas son de un tramo recuperado (copia temporal de SEGMENT-01): el Laboratorio NO DISPONIBLE; ábrelas en Telemetría.', 'ambiguous': 'AMBIGUA', 'src.segment': '{file} · tramo {k}/{n}', 'role.final': 'FUENTE DE LA CLASIFICACIÓN', 'role.replaced': 'TANDA SUSTITUIDA', 'role.confirmed': 'CONFIRMADA', 'role.ambiguous': 'AMBIGUA', 'role.unlinked': 'SIN VÍNCULO', 'role.discarded': 'INTENTO DESCARTADO', 'role.undetermined': 'PERTENENCIA INDETERMINADA', 'role.unverified': 'RECUPERABLE, SIN VUELTAS VERIFICADAS', 'role.rejected': 'TRAMO RECHAZADO POR D1', 'role.not_offered': 'TRAMO NO OFRECIDO (< 120 s o irregular)', 'multi.cover': 'Carrera entera: {n} resultados de LMU; clasificación final «{file}» con {laps} vueltas; {covered} con su vuelta de grabación verificada (MEDIDO, D1), de {sources} fuentes. Las demás quedan sin telemetría: no se rellenan.', 'multi.unresolved.no_session_utc': 'Carrera entera: {n} resultados, pero alguno no tiene hora UTC propia de la sesión: no se puede decidir cuál es la clasificación final.', 'multi.unresolved.tie': 'Carrera entera: {n} resultados, y los dos más recientes empiezan a la misma hora UTC: la clasificación final queda sin decidir.', 'multi.longer': 'Un resultado anterior tiene más vueltas que el final: se cargó un guardado anterior y la carrera terminó antes (MEDIDO por LMU).', 'multi.stint': 'Stint {n} (V{a}–V{b}): {covered} de {laps} vueltas con telemetría verificada de {src} (MEDIDO).', 'multi.stint_none': 'Stint {n} (V{a}–V{b}): sin telemetría verificada (NO DISPONIBLE).', 'multi.gaps': 'Huecos de telemetría (vueltas de la clasificación sin grabación verificada): {rows}.', 'multi.ambiguous': '{n} vueltas las reclaman dos fuentes distintas: AMBIGUAS, sin telemetría asignada.', 'multi.resume': 'Reanudación «{file}»: desde la V{lap} (reloj de sesión {t} s){back}; {h} h entre los inicios UTC de las dos tandas (CALCULADO).', 'multi.rewind': ', el reloj vuelve {s} s atrás (se cargó un guardado)', 'multi.epoch_rewind': '{file}, tramo {k}/{n}: en {t} s el reloj de la grabación retrocede {s} s (MEDIDO, orden de registro).', 'multi.epoch.discarded': 'Tramo {k}/{n}: intento descartado, {v} vueltas verificadas ({laps}). Reinicia en el mismo instante de sesión que el tramo confirmado (mismo guardado) y ningún resultado contiene sus vueltas: no entra en el análisis.', 'multi.epoch.undetermined': 'Tramo {k}/{n}: {v} vueltas verificadas ({laps}) sin vínculo con ningún resultado; su pertenencia a esta carrera queda INDETERMINADA.', 'multi.epoch.unverified': 'Tramo {k}/{n}: recuperable, pero D1 no verifica ninguna vuelta completa ({why}).', 'multi.epoch.rejected': 'Tramo {k}/{n}: D1 rechaza la copia del tramo ({why}).', 'multi.epoch.not_offered': 'Tramo {k}/{n}: SEGMENT-01 no lo ofrece (menos de 120 s o reloj irregular).', 'multi.redriven_pairs': '{n} pares de fuentes cubren el mismo tiempo de sesión con intentos distintos (vueltas vueltas a correr): {rows}.', 'multi.duplicates': '{n} pares de fuentes cubren las mismas vueltas: duplicados, sin telemetría asignada.', 'multi.replaced': '{n} intentos de vuelta sustituidos por recargas; {rec} tienen grabación (MEDIDO); no entran en el análisis.', 'multi.redriven': 'Vueltas corridas dos veces ({n}, V{a}–V{b}): mediana del primer intento {first} s frente a {final} s en la clasificación ({d} s, CALCULADO; sin causa atribuida).', 'focus.lap': 'vuelta {a} de {file}', 'multi.unresolved.unreadable': 'Carrera entera: {n} resultados leídos, pero no se pudieron leer otros de esta inscripción y circuito ({files}): uno de ellos podría ser el final, así que la clasificación final queda sin decidir.', 'multi.unresolved.truncated': 'Carrera entera: hay más resultados de esta inscripción y circuito de los que se leen a la vez; la clasificación final queda sin decidir.', 'detail_missing': 'Temperatura de pista NO DISPONIBLE en {file} (Stint: {why})', 'focus.range': 'vueltas {a}–{b} de {file}'})
TEXTS["en-US"].update({'chain_btn': 'Rebuild the whole race', 'chain_failed': 'The whole race could not be rebuilt ({why}).', 'chain_done': 'Whole race: {n} LMU results read in {s} s.', 'open_btn': 'Open selection in Telemetry', 'sel_none': 'Select a lap, or several in a row, in the chronology.', 'sel_no_tel': 'A selected lap has no verified recording lap: telemetry NOT AVAILABLE.', 'sel_sources': 'The selected laps come from different sources: choose a run from one source.', 'sel_gap': 'The selected laps are not consecutive in their recording.', 'lab_segment': 'Those laps are of a recovered epoch (a temporary SEGMENT-01 copy): the Lab is NOT AVAILABLE; open them in Telemetry.', 'ambiguous': 'AMBIGUOUS', 'src.segment': '{file} · epoch {k}/{n}', 'role.final': 'SOURCE OF THE CLASSIFICATION', 'role.replaced': 'REPLACED SITTING', 'role.confirmed': 'CONFIRMED', 'role.ambiguous': 'AMBIGUOUS', 'role.unlinked': 'NOT LINKED', 'role.discarded': 'DISCARDED ATTEMPT', 'role.undetermined': 'MEMBERSHIP UNDETERMINED', 'role.unverified': 'RECOVERABLE, NO VERIFIED LAPS', 'role.rejected': 'EPOCH REJECTED BY D1', 'role.not_offered': 'EPOCH NOT OFFERED (< 120 s or irregular)', 'multi.cover': 'Whole race: {n} LMU results; final classification «{file}» with {laps} laps; {covered} with their verified recording lap (MEASURED, D1), from {sources} sources. The others have no telemetry: nothing is filled in.', 'multi.unresolved.no_session_utc': 'Whole race: {n} results, but one has no session UTC of its own: which one is the final classification cannot be decided.', 'multi.unresolved.tie': 'Whole race: {n} results, and the two most recent start at the same UTC time: the final classification is left undecided.', 'multi.longer': 'An earlier result has more laps than the final one: an older save was loaded and the race ended earlier (MEASURED by LMU).', 'multi.stint': 'Stint {n} (L{a}–L{b}): {covered} of {laps} laps with verified telemetry from {src} (MEASURED).', 'multi.stint_none': 'Stint {n} (L{a}–L{b}): no verified telemetry (NOT AVAILABLE).', 'multi.gaps': 'Telemetry gaps (classified laps without a verified recording): {rows}.', 'multi.ambiguous': '{n} laps are claimed by two different sources: AMBIGUOUS, no telemetry assigned.', 'multi.resume': "Resumption «{file}»: from L{lap} (session clock {t} s){back}; {h} h between the two sittings' UTC starts (CALCULATED).", 'multi.rewind': ', the clock goes back {s} s (a save was loaded)', 'multi.epoch_rewind': "{file}, epoch {k}/{n}: at {t} s the recording's clock goes back {s} s (MEASURED, record order).", 'multi.epoch.discarded': 'Epoch {k}/{n}: discarded attempt, {v} verified laps ({laps}). It restarts at the same session instant as the confirmed epoch (same save) and no result contains its laps: it is left out of the analysis.', 'multi.epoch.undetermined': 'Epoch {k}/{n}: {v} verified laps ({laps}) linked to no result; whether it belongs to this race is UNDETERMINED.', 'multi.epoch.unverified': 'Epoch {k}/{n}: recoverable, but D1 verifies no complete lap ({why}).', 'multi.epoch.rejected': 'Epoch {k}/{n}: D1 rejects the epoch copy ({why}).', 'multi.epoch.not_offered': 'Epoch {k}/{n}: SEGMENT-01 does not offer it (under 120 s or an irregular clock).', 'multi.redriven_pairs': '{n} pairs of sources cover the same session time with different attempts (laps driven again): {rows}.', 'multi.duplicates': '{n} pairs of sources cover the same laps: duplicates, no telemetry assigned.', 'multi.replaced': '{n} lap attempts replaced by reloads; {rec} were recorded (MEASURED); they are left out of the analysis.', 'multi.redriven': 'Laps driven twice ({n}, L{a}–L{b}): first-attempt median {first} s against {final} s in the classification ({d} s, CALCULATED; no cause attributed).', 'focus.lap': 'lap {a} of {file}', 'multi.unresolved.unreadable': 'Whole race: {n} results read, but others of this entry and circuit could not be read ({files}): one of them could be the final one, so the final classification is left undecided.', 'multi.unresolved.truncated': 'Whole race: there are more results of this entry and circuit than are read at once; the final classification is left undecided.', 'detail_missing': 'Track temperature NOT AVAILABLE in {file} (Stint: {why})', 'focus.range': 'laps {a}–{b} of {file}'})


def text(key: str, **values: object) -> str:
    catalog = TEXTS.get(current_language(), TEXTS["es-ES"])
    template = catalog.get(key, TEXTS["es-ES"][key])
    return template.format(**values) if values else template
