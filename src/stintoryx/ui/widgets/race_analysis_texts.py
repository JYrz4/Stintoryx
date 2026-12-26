"""RACE-LOG-02: texts of the post-race analysis (ES/EN), following race_live_texts (shared catalogs frozen).

shortcut: migrate these keys to `race_analysis.*` in es_ES.py / en_US.py when the shared catalogs reopen.
"""
from __future__ import annotations

from stintoryx.ui.i18n import current_language

TEXTS: dict[str, dict[str, str]] = {
    "es-ES": {
        "nav": "Análisis de carrera",
        "heading": "Análisis postcarrera",
        "hint": ("Cada carrera con tus vueltas: el resultado oficial que LMU guarda al terminar y, si existe, el registro "
                 "que Stintoryx grabó en directo. MEDIDO = dato de LMU o de Stintoryx; CALCULADO = derivado aquí de datos medidos; "
                 "NO DISPONIBLE = no existe, nunca se rellena. La demo nunca se registra."),
        "reload": "Actualizar",
        "running": "Leyendo…",
        "loaded": "{n} carreras con tus vueltas.",
        "loaded_skipped": "{n} carreras con tus vueltas · {skipped} archivos de resultados ilegibles omitidos.",
        "none": ("Todavía no hay carreras para analizar. LMU guarda el resultado de cada carrera al terminarla "
                 "(UserData/Log/Results) y Stintoryx graba su registro en las sesiones en directo autorizadas."),
        "no_folder": "No se encuentra la carpeta de resultados de LMU: elige la instalación en Historial > Catálogo.",
        "failed": "No se pudo leer: {reason}.",
        "select": "Elige una carrera para ver su análisis.",
        "col.date": "Fecha", "col.track": "Circuito", "col.car": "Coche", "col.source": "Fuente",
        "col.result": "Resultado", "col.laps": "Vueltas", "col.stops": "Paradas",
        "src.lmu": "LMU", "src.lmu_log": "LMU + registro Stintoryx", "src.nexo": "Registro Stintoryx",
        "result": "P{p} · P{cp}/{cn} clase", "dnf": "abandono",
        "reason.no_laps": "esta carrera no tiene vueltas tuyas",
        "reason.ambiguous_player": "el archivo marca a varios coches como tuyos: no se elige ninguno",
        "reason.no_player": "tu coche no aparece en este resultado",
        "reason.not_a_race": "la sesión no es una carrera",
        "reason.session_missing": "la sesión ya no está en el archivo",
        "reason.invalid_file": "archivo no válido", "reason.malformed": "archivo dañado",
        "reason.dtd_rejected": "archivo rechazado por seguridad", "reason.invalid_log": "registro no válido",
        "reason.read_failed": "error de lectura", "reason.timeout": "tiempo agotado", "reason.too_large": "demasiado grande",
        # summary
        "sum.head": "{track} · {minutes} · {time}",
        "sum.minutes": "carrera de {n} min", "sum.laps_race": "carrera a {n} vueltas", "sum.race": "carrera",
        "sum.result": "Salida P{grid} (P{cgrid} en clase) → final P{p} (P{cp} de {cn} en clase): {gained} · {finish}",
        "sum.result_log": "Final P{p} (P{cp} de {cn} en clase) según el registro de Stintoryx",
        "sum.laps": ("{laps} vueltas · mejor {best} (V{best_lap}) · mediana en limpio {median} · {stops} paradas · "
                     "{contacts} contactos"),
        "sum.class_best_you": "Mejor vuelta de tu clase: la tuya.",
        "sum.class_best": "Mejor vuelta de tu clase: {driver}, {time} (V{lap}).",
        "sum.check_ok": "Posición de clase calculada en cada vuelta: coincide con la clasificación final de LMU ({cp}.º).",
        "sum.check_diff": "Atención: la posición de clase calculada ({calc}.º) no coincide con la de LMU ({lmu}.º).",
        "sum.check_na": "Posición de clase calculada en cada vuelta; sin comprobación final (la carrera no terminó).",
        "sum.source_lmu": "Fuente: resultado oficial de LMU ({file}) · MEDIDO.",
        "sum.source_nexo": "Fuente: solo el registro de Stintoryx ({file}): rivales, sectores y desgaste NO DISPONIBLES.",
        "sum.log_merged": "Registro de Stintoryx de esta carrera: {file} · comprobado con LMU {ok}.",
        "sum.log_merged_ok": "(todo coincide)", "sum.log_merged_diff": "(con diferencias)",
        "sum.log_other": "El registro {file} no corresponde a esta carrera: no se usa.",
        "sum.log_invalid": "El registro {file} no se puede leer: no se usa.",
        "sum.gaps": " Faltan tramos del registro: {n} cortes.",
        # chart
        "chart.name": "Evolución de posiciones",
        "chart.legend": ("Posición general en cada vuelta (MEDIDO por LMU) de los coches de tu clase más cercanos a ti al "
                         "final; la tuya, resaltada. Línea discontinua: tu posición de clase (CALCULADO). ▲ parada."),
        "chart.legend_log": "Tu posición general en cada vuelta (MEDIDO por Stintoryx); rivales NO DISPONIBLES. ▲ parada.",
        "chart.empty": "Sin posiciones por vuelta.",
        # tabs
        "tab.timeline": "Cronología", "tab.laps": "Vueltas", "tab.stints": "Stints", "tab.stops": "Paradas",
        "tab.strategy": "Estrategia",
        "tl.lap": "Vuelta", "tl.what": "Suceso", "tl.detail": "Detalle", "tl.source": "Fuente",
        "ev.start": "Salida", "ev.start_d": "P{grid} (P{cgrid} en clase)",
        "ev.position": "Posición general", "ev.position_d": "P{a} → P{b}",
        "ev.class_position": "Posición de clase", "ev.class_position_d": "P{a} → P{b}",
        "ev.stop": "Parada", "ev.stop_d": "entrada {inl} · salida {outl} · pérdida {loss} s · P{a} → P{b}",
        "ev.contact": "Contacto", "ev.contact_d": "con {other}{mag}{n}",
        "ev.contact_mag": " · magnitud {m} (LMU)", "ev.contact_n": " · {n} avisos de LMU",
        "ev.contact_them": " (lo comunicó el otro coche)",
        "ev.best_lap": "Tu mejor vuelta", "ev.best_lap_d": "{time}",
        "ev.class_best": "Mejor vuelta de la clase", "ev.class_best_d": "{driver} · {time}",
        "ev.penalty": "Penalización", "ev.penalty_d": "pendientes: {n}",
        "ev.track_limits": "Límites de pista", "ev.track_limits_d": "aviso {n}",
        "ev.flag_change": "Bandera amarilla", "ev.flag_change_d": "",
        "ev.finish": "Llegada", "ev.finish_d": "P{p} (P{cp} en clase) · {finish}",
        "ev.other": "{kind}",
        "source.measured": "MEDIDO (LMU)", "source.nexo": "MEDIDO (Stintoryx)", "source.calculated": "CALCULADO",
        "na": "NO DISPONIBLE",
        "lap.lap": "V", "lap.time": "Tiempo", "lap.p": "P", "lap.cp": "P clase", "lap.pit": "Boxes",
        "lap.ve": "VE %", "lap.fuel": "Comb. %", "lap.wear": "Neum. %", "lap.ahead": "Δ delante", "lap.behind": "Δ detrás",
        "lap.in": "entrada", "lap.out": "salida",
        "st.n": "Stint", "st.span": "Vueltas", "st.laps": "N.º", "st.median": "Mediana", "st.best": "Mejor",
        "st.trend": "Tendencia s/v", "st.ve": "VE %/v", "st.fuel": "Comb. %/v", "st.ve_end": "VE al final",
        "st.wear": "Neum. al final", "st.compound": "Compuesto",
        "st.note": ("Mediana, mejor y tendencia: vueltas limpias (sin la 1.ª, entrada ni salida de boxes); tendencia = "
                    "pendiente por mínimos cuadrados con 5 vueltas o más (CALCULADO). Consumos, restos y desgaste: MEDIDO "
                    "por LMU (fracción del depósito y de la banda nueva)."),
        "sp.lap": "Vuelta", "sp.in": "Entrada", "sp.out": "Salida", "sp.loss": "Pérdida", "sp.pos": "Posición",
        "sp.note": "Pérdida = vuelta de entrada + vuelta de salida − 2 × tu mediana en limpio (CALCULADO).",
        "sp.none": "Sin paradas.",
        # strategy
        "str.head": "Comparación con tu clase. Cada línea indica su origen; no son órdenes ni juicios sobre tu conducción.",
        "str.insufficient.few_laps": "Sin evaluación: menos de 5 vueltas limpias tuyas.",
        "str.insufficient.no_class": "Sin evaluación: no hay rivales de tu clase con vueltas comparables.",
        "str.stops": "Paradas: {n} (MEDIDO). En tu clase pararon {stopped} de {cars} coches; mediana {median}.",
        "str.stop": ("Parada en V{lap}: pérdida {loss} s frente a tu ritmo (CALCULADO); P{a} → P{b}. "
                     "Pérdida mediana de la clase: {class_loss}."),
        "str.pace": ("Ritmo en limpio: mediana {you} (CALCULADO); mediana de los rivales de tu clase {cls}; "
                     "{rank}.º de {cars} en ritmo."),
        "str.ve_load": ("Energía virtual al salir: {start} % (CALCULADO: resto tras la V1 + gasto de la V1, de LMU). "
                        "Para {laps} vueltas a {per_lap} %/v hacían falta ≈{need} %. Mediana de tu clase al salir: "
                        "{cls} %. Al final te quedaba {end} %."),
        "str.fuel_load": ("Combustible al salir: {start} % del depósito (CALCULADO, de LMU). Para {laps} vueltas a "
                          "{per_lap} %/v hacían falta ≈{need} %. Mediana de tu clase al salir: {cls} %. Al final te "
                          "quedaba {end} %."),
        # telemetry
        "tel.open": "Ver en telemetría",
        "tel.none": "Telemetría: no hay grabación de esta carrera en el catálogo (NO DISPONIBLE).",
        "tel.one": "Telemetría: grabación de esta carrera en el catálogo: {file}.",
        "tel.many": "Telemetría: {n} grabaciones encajan con esta carrera; no se elige ninguna.",
        "tel.no_lap": "Este suceso no tiene vuelta con tiempos: no se puede situar en la telemetría.",
        "tel.lap": "Se abrirá la V{lap} ({start}–{end} s de sesión).",
    },
    "en-US": {
        "nav": "Race analysis",
        "heading": "Post-race analysis",
        "hint": ("Every race with your laps: the official result LMU saves at the end and, when there is one, the log Stintoryx "
                 "recorded live. MEASURED = LMU or Stintoryx data; CALCULATED = derived here from measured data; NOT AVAILABLE "
                 "= it does not exist and is never filled in. The demo is never recorded."),
        "reload": "Refresh",
        "running": "Reading…",
        "loaded": "{n} races with your laps.",
        "loaded_skipped": "{n} races with your laps · {skipped} unreadable result files skipped.",
        "none": ("No races to analyse yet. LMU saves each race's result when it ends (UserData/Log/Results) and Stintoryx "
                 "records its log during authorized live sessions."),
        "no_folder": "LMU's results folder was not found: choose the installation in History > Catalogue.",
        "failed": "Could not read: {reason}.",
        "select": "Choose a race to see its analysis.",
        "col.date": "Date", "col.track": "Circuit", "col.car": "Car", "col.source": "Source",
        "col.result": "Result", "col.laps": "Laps", "col.stops": "Stops",
        "src.lmu": "LMU", "src.lmu_log": "LMU + Stintoryx log", "src.nexo": "Stintoryx log",
        "result": "P{p} · P{cp}/{cn} class", "dnf": "retired",
        "reason.no_laps": "this race has no laps of yours",
        "reason.ambiguous_player": "the file marks several cars as yours: none is picked",
        "reason.no_player": "your car is not in this result",
        "reason.not_a_race": "the session is not a race",
        "reason.session_missing": "the session is no longer in the file",
        "reason.invalid_file": "invalid file", "reason.malformed": "damaged file",
        "reason.dtd_rejected": "file refused for safety", "reason.invalid_log": "invalid log",
        "reason.read_failed": "read error", "reason.timeout": "timed out", "reason.too_large": "too large",
        "sum.head": "{track} · {minutes} · {time}",
        "sum.minutes": "{n} min race", "sum.laps_race": "{n} lap race", "sum.race": "race",
        "sum.result": "Start P{grid} (P{cgrid} in class) → finish P{p} (P{cp} of {cn} in class): {gained} · {finish}",
        "sum.result_log": "Finish P{p} (P{cp} of {cn} in class) according to Stintoryx's log",
        "sum.laps": ("{laps} laps · best {best} (L{best_lap}) · clean median {median} · {stops} stops · "
                     "{contacts} contacts"),
        "sum.class_best_you": "Best lap of your class: yours.",
        "sum.class_best": "Best lap of your class: {driver}, {time} (L{lap}).",
        "sum.check_ok": "Class position worked out at every lap: it matches LMU's final classification ({cp}).",
        "sum.check_diff": "Warning: the class position worked out ({calc}) does not match LMU's ({lmu}).",
        "sum.check_na": "Class position worked out at every lap; no final check (the race was not finished).",
        "sum.source_lmu": "Source: LMU's official result ({file}) · MEASURED.",
        "sum.source_nexo": "Source: Stintoryx's log only ({file}): rivals, sectors and wear NOT AVAILABLE.",
        "sum.log_merged": "Stintoryx's log of this race: {file} · checked against LMU {ok}.",
        "sum.log_merged_ok": "(all matches)", "sum.log_merged_diff": "(with differences)",
        "sum.log_other": "The log {file} is not this race: not used.",
        "sum.log_invalid": "The log {file} cannot be read: not used.",
        "sum.gaps": " Parts of the log are missing: {n} gaps.",
        "chart.name": "Position history",
        "chart.legend": ("Overall position at each lap (MEASURED by LMU) of the class cars nearest to you at the flag; "
                         "yours highlighted. Dashed line: your class position (CALCULATED). ▲ stop."),
        "chart.legend_log": "Your overall position at each lap (MEASURED by Stintoryx); rivals NOT AVAILABLE. ▲ stop.",
        "chart.empty": "No positions per lap.",
        "tab.timeline": "Timeline", "tab.laps": "Laps", "tab.stints": "Stints", "tab.stops": "Stops",
        "tab.strategy": "Strategy",
        "tl.lap": "Lap", "tl.what": "Event", "tl.detail": "Detail", "tl.source": "Source",
        "ev.start": "Start", "ev.start_d": "P{grid} (P{cgrid} in class)",
        "ev.position": "Overall position", "ev.position_d": "P{a} → P{b}",
        "ev.class_position": "Class position", "ev.class_position_d": "P{a} → P{b}",
        "ev.stop": "Stop", "ev.stop_d": "in {inl} · out {outl} · loss {loss} s · P{a} → P{b}",
        "ev.contact": "Contact", "ev.contact_d": "with {other}{mag}{n}",
        "ev.contact_mag": " · magnitude {m} (LMU)", "ev.contact_n": " · {n} LMU reports",
        "ev.contact_them": " (reported by the other car)",
        "ev.best_lap": "Your best lap", "ev.best_lap_d": "{time}",
        "ev.class_best": "Class best lap", "ev.class_best_d": "{driver} · {time}",
        "ev.penalty": "Penalty", "ev.penalty_d": "outstanding: {n}",
        "ev.track_limits": "Track limits", "ev.track_limits_d": "warning {n}",
        "ev.flag_change": "Yellow flag", "ev.flag_change_d": "",
        "ev.finish": "Finish", "ev.finish_d": "P{p} (P{cp} in class) · {finish}",
        "ev.other": "{kind}",
        "source.measured": "MEASURED (LMU)", "source.nexo": "MEASURED (Stintoryx)", "source.calculated": "CALCULATED",
        "na": "NOT AVAILABLE",
        "lap.lap": "L", "lap.time": "Time", "lap.p": "P", "lap.cp": "Class P", "lap.pit": "Pits",
        "lap.ve": "VE %", "lap.fuel": "Fuel %", "lap.wear": "Tyres %", "lap.ahead": "Δ ahead", "lap.behind": "Δ behind",
        "lap.in": "in", "lap.out": "out",
        "st.n": "Stint", "st.span": "Laps", "st.laps": "No.", "st.median": "Median", "st.best": "Best",
        "st.trend": "Trend s/lap", "st.ve": "VE %/lap", "st.fuel": "Fuel %/lap", "st.ve_end": "VE at end",
        "st.wear": "Tyres at end", "st.compound": "Compound",
        "st.note": ("Median, best and trend: clean laps (not the first, in- or out-laps); trend = least-squares slope with "
                    "5 laps or more (CALCULATED). Use, what was left and wear: MEASURED by LMU (fraction of the tank and "
                    "of new tread)."),
        "sp.lap": "Lap", "sp.in": "In-lap", "sp.out": "Out-lap", "sp.loss": "Loss", "sp.pos": "Position",
        "sp.note": "Loss = in-lap + out-lap − 2 × your clean median (CALCULATED).",
        "sp.none": "No stops.",
        "str.head": "Comparison with your class. Each line states its origin; none is an order or a judgement of your driving.",
        "str.insufficient.few_laps": "No evaluation: fewer than 5 clean laps of yours.",
        "str.insufficient.no_class": "No evaluation: no class rivals with comparable laps.",
        "str.stops": "Stops: {n} (MEASURED). In your class {stopped} of {cars} cars stopped; median {median}.",
        "str.stop": ("Stop on L{lap}: {loss} s lost against your pace (CALCULATED); P{a} → P{b}. "
                     "Median loss in the class: {class_loss}."),
        "str.pace": ("Clean pace: median {you} (CALCULATED); median of your class rivals {cls}; {rank} of {cars} on pace."),
        "str.ve_load": ("Virtual energy at the start: {start} % (CALCULATED: left after L1 + used on L1, from LMU). {laps} laps "
                        "at {per_lap} %/lap needed ≈{need} %. Class median at the start: {cls} %. Left at the end: {end} %."),
        "str.fuel_load": ("Fuel at the start: {start} % of the tank (CALCULATED, from LMU). {laps} laps at {per_lap} %/lap "
                          "needed ≈{need} %. Class median at the start: {cls} %. Left at the end: {end} %."),
        "tel.open": "Show in telemetry",
        "tel.none": "Telemetry: no recording of this race in the catalogue (NOT AVAILABLE).",
        "tel.one": "Telemetry: recording of this race in the catalogue: {file}.",
        "tel.many": "Telemetry: {n} recordings fit this race; none is picked.",
        "tel.no_lap": "This event has no timed lap: it cannot be placed in the telemetry.",
        "tel.lap": "L{lap} will open ({start}–{end} s of session time).",
    },
}


# ENGINEER-CONTEXT-01: the Engineer on one analysed race
TEXTS["es-ES"].update({'ask_engineer': 'Consultar al Ingeniero', 'ctx.nav': 'Carrera', 'ctx.heading': 'Ingeniero · carrera analizada', 'ctx.hint': 'Lo que se puede decir de esta carrera con lo que existe: su análisis, tu memoria de pruebas con este coche y circuito, el Diagnóstico de su telemetría si hay grabación y tus observaciones. MEDIDO, CALCULADO, SUBJETIVO (tus palabras o veredictos), HIPÓTESIS (con la prueba que la comprobaría; su causa nunca se da por demostrada) y NO DISPONIBLE.', 'ctx.empty': 'Abre una carrera en Historial > Análisis de carrera y pulsa «Consultar al Ingeniero».', 'ctx.back': 'Volver al análisis', 'ctx.analyze_tel': 'Analizar la telemetría de esta carrera', 'ctx.words': 'Tus observaciones de esta carrera (opcional)', 'ctx.relate': 'Relacionar', 'ctx.prepare': 'Preparar prueba en Sesión guiada', 'ctx.prepared': 'Observaciones copiadas en Sesión guiada: interprétalas y planifica allí.', 'ctx.prepare_blocked': 'No se puede preparar: {why}.', 'ctx.id': 'Carrera: {track} · {file} ({session}) · REAL. Coche: {car} ({cls}). Piloto en Stintoryx: «{driver}». Base para la memoria: {base} — {memory}. Setup usado en la carrera: NO DISPONIBLE (LMU no lo guarda).', 'ctx.id_base': '{name} ({car}, {track}, SHA {sha}…)', 'ctx.no_base': 'ninguna', 'ctx.mem.linked': 'tu memoria de este coche y circuito está enlazada', 'ctx.mem.demo': 'el modo DEMO está activo: su memoria nunca se mezcla con una carrera real', 'ctx.mem.no_base': 'no hay Base seleccionada: tu memoria no se puede elegir', 'ctx.mem.other_track': 'la Base es de otro circuito', 'ctx.mem.unknown_car': 'no se puede confirmar que la Base sea el mismo coche', 'ctx.mem.other_car': 'la Base es de otro coche', 'ctx.sec.pace': 'Ritmo', 'ctx.sec.consistency': 'Consistencia', 'ctx.sec.positions': 'Posiciones', 'ctx.sec.stops': 'Paradas y carga', 'ctx.sec.contacts': 'Contactos', 'ctx.sec.car': 'Frenada, rotación y comportamiento del coche', 'ctx.sec.memory': 'Tu memoria de pruebas', 'ctx.sec.remarks': 'Tus observaciones', 'ctx.sec.hypotheses': 'Hipótesis comprobables y siguientes pruebas', 'ctx.label.measured': 'MEDIDO', 'ctx.label.calculated': 'CALCULADO', 'ctx.label.subjective': 'SUBJETIVO', 'ctx.label.hypothesis': 'HIPÓTESIS', 'ctx.label.na': 'NO DISPONIBLE', 'ctx.label.coach': 'DIAGNÓSTICO', 'ctx.best': 'Tu mejor vuelta: {time} (V{lap}).', 'ctx.class_best': 'Mejor vuelta de tu clase: {driver}, {time} (V{lap}).', 'ctx.class_pace': 'Ritmo en limpio {you} frente a {cls} de mediana de tu clase: {rank}.º de {cars}.', 'ctx.stint': 'Stint {n} (V{first}–V{last}): mediana {median}, tendencia {trend} s/v.', 'ctx.no_pace': 'Sin vueltas cronometradas.', 'ctx.few_laps': 'Solo {n} vueltas limpias: sin medida de consistencia.', 'ctx.spread': '{n} vueltas limpias: mediana {median}, rango intercuartílico {iqr} s.', 'ctx.slow_lap': 'V{lap} {time}: +{over} s sobre tu mediana{contact}.', 'ctx.slow_contact': '; LMU registra un contacto en esa vuelta (coincidencia, no causa demostrada)', 'ctx.slow_none': '; sin suceso registrado que la explique', 'ctx.start_finish': 'Salida P{grid} (P{cgrid} clase) → llegada P{p} (P{cp} clase).', 'ctx.stop_positions': 'En la parada de la V{lap} pasaste de P{a} a P{b}.', 'ctx.worst_lap': 'Mayor pérdida en pista: {n} puestos en la V{lap}{contact}.', 'ctx.worst_contact': ' (con contacto registrado por LMU)', 'ctx.no_positions': 'Sin posiciones por vuelta.', 'ctx.stops': 'Paradas: {n}; en tu clase pararon {stopped} de {cars}.', 'ctx.stop_loss': 'Parada de la V{lap}: {loss} s perdidos frente a tu ritmo (clase: {cls}).', 'ctx.ve_load': 'Energía al salir {start} % frente a ≈{need} % necesarios para {laps} vueltas; mediana de la clase {cls} %; al final {end} %.', 'ctx.fuel_load': 'Combustible al salir {start} % frente a ≈{need} % necesarios para {laps} vueltas; mediana de la clase {cls} %; al final {end} %.', 'ctx.strategy_few_laps': 'Sin comparación de estrategia: menos de 5 vueltas limpias.', 'ctx.strategy_no_class': 'Sin comparación de estrategia: no hay rivales de tu clase comparables.', 'ctx.contacts': '{n} contactos en las vueltas {laps}; el mayor, magnitud {mag} en la V{lap} con {other}. LMU no dice quién lo causó.', 'ctx.no_contacts': 'LMU no registra contactos tuyos.', 'ctx.contacts_not_logged': 'Contactos: el registro de Stintoryx no los guarda.', 'ctx.car_none': 'No hay grabación de telemetría de esta carrera en el catálogo: frenada, rotación y equilibrio no se pueden medir.', 'ctx.car_many': 'Varias grabaciones encajan con esta carrera: no se elige ninguna.', 'ctx.car_not_analyzed': 'Hay grabación de esta carrera ({file}): pulsa «Analizar la telemetría de esta carrera».', 'ctx.coach_none': 'Diagnóstico de {file}: sin hallazgos repetidos.', 'ctx.memory_demo': 'Modo DEMO activo: la memoria DEMO nunca se mezcla con una carrera real.', 'ctx.memory_no_base': 'Sin Base seleccionada: no se sabe qué memoria es la tuya para este coche y circuito.', 'ctx.memory_other_track': 'La Base seleccionada es de otro circuito: su memoria no se usa.', 'ctx.memory_unknown_car': 'No se puede confirmar que la Base sea el mismo coche: su memoria no se usa.', 'ctx.memory_other_car': 'La Base seleccionada es de otro coche: su memoria no se usa.', 'ctx.memory_empty': 'Todavía no hay pruebas reales tuyas con este coche y circuito.', 'ctx.test': '{date}: {changes} → {verdict}{measured}.', 'ctx.test_pending': '{date}: {changes} → prueba pendiente.', 'ctx.test_measured': ' (con evaluación medida)', 'ctx.pending': 'Tienes una prueba pendiente del {date} en Sesión guiada.', 'ctx.no_words': 'Escribe cómo sentiste el coche en esta carrera para relacionarlo.', 'ctx.remark': '«{what}»: {status}.', 'ctx.remark.no_telemetry': 'sin telemetría de esta carrera para contrastarlo', 'ctx.remark.not_checkable': 'el Diagnóstico no puede medir este tipo de observación', 'ctx.remark.contrasted': 'Diagnóstico: {rel}', 'ctx.remark_none': 'No se reconoce ningún síntoma en el texto: usa palabras como subviraje, sobreviraje, frenada o tracción.', 'ctx.h.ve_load_short': 'Con {start} % de energía no llegabas a {laps} vueltas (≈{need} % necesarios): la parada venía de la carga de salida.', 'ctx.h.fuel_load_short': 'Con {start} % de combustible no llegabas a {laps} vueltas (≈{need} % necesarios).', 'ctx.h.stint_fades': 'Tu ritmo empeora {trend} s/v en el stint {n}. Causa NO DEMOSTRADA: puede ser desgaste, carga, tráfico o conducción.', 'ctx.h.slow_laps': 'Las vueltas {laps} fueron lentas sin un suceso registrado que lo explique.', 'ctx.h.remarks_unchecked': '{n} de tus observaciones no se pueden contrastar todavía con datos.', 'ctx.t.start_with': 'Prueba: en tu próxima carrera de {laps} vueltas, salir con al menos {pct} % y comparar si la parada desaparece.', 'ctx.t.record_stint': 'Prueba: graba la telemetría de LMU en tu próxima carrera y analiza las V{first}–V{last} en Diagnóstico para ver en qué curvas se pierde el tiempo.', 'ctx.t.diagnose_stint': 'Prueba: en Diagnóstico, compara las V{first}–V{last} con las primeras vueltas del stint.', 'ctx.t.record_race': 'Prueba: graba la telemetría de LMU en tu próxima carrera para localizar dónde se pierde el tiempo.', 'ctx.t.diagnose_laps': 'Prueba: revisa esas vueltas en el Diagnóstico de la grabación de esta carrera.', 'ctx.t.record_remarks': 'Prueba: graba la telemetría en tu próxima sesión y contrasta tus observaciones en Diagnóstico.', 'ctx.t.diagnose_remarks': 'Prueba: analiza la telemetría de esta carrera para contrastarlas.'})
TEXTS["en-US"].update({'ask_engineer': 'Ask the Engineer', 'ctx.nav': 'Race', 'ctx.heading': 'Engineer · analysed race', 'ctx.hint': 'What can be said about this race with what exists: its analysis, your memory of tests with this car and circuit, the Diagnosis of its telemetry if it was recorded, and your remarks. MEASURED, CALCULATED, SUBJECTIVE (your words or verdicts), HYPOTHESIS (with the test that would check it; its cause is never taken as proven) and NOT AVAILABLE.', 'ctx.empty': 'Open a race in History > Race analysis and press «Ask the Engineer».', 'ctx.back': 'Back to the analysis', 'ctx.analyze_tel': "Analyse this race's telemetry", 'ctx.words': 'Your remarks about this race (optional)', 'ctx.relate': 'Relate', 'ctx.prepare': 'Prepare a test in Guided session', 'ctx.prepared': 'Remarks copied to Guided session: interpret them and plan there.', 'ctx.prepare_blocked': 'Cannot prepare it: {why}.', 'ctx.id': 'Race: {track} · {file} ({session}) · REAL. Car: {car} ({cls}). Driver in Stintoryx: «{driver}». Base for the memory: {base} — {memory}. Setup used in the race: NOT AVAILABLE (LMU does not save it).', 'ctx.id_base': '{name} ({car}, {track}, SHA {sha}…)', 'ctx.no_base': 'none', 'ctx.mem.linked': 'your memory of this car and circuit is linked', 'ctx.mem.demo': 'DEMO mode is on: its memory never mixes with a real race', 'ctx.mem.no_base': 'no Base selected: your memory cannot be chosen', 'ctx.mem.other_track': 'the Base is for another circuit', 'ctx.mem.unknown_car': 'the Base cannot be confirmed as the same car', 'ctx.mem.other_car': 'the Base is for another car', 'ctx.sec.pace': 'Pace', 'ctx.sec.consistency': 'Consistency', 'ctx.sec.positions': 'Positions', 'ctx.sec.stops': 'Stops and load', 'ctx.sec.contacts': 'Contacts', 'ctx.sec.car': 'Braking, rotation and car behaviour', 'ctx.sec.memory': 'Your memory of tests', 'ctx.sec.remarks': 'Your remarks', 'ctx.sec.hypotheses': 'Testable hypotheses and next tests', 'ctx.label.measured': 'MEASURED', 'ctx.label.calculated': 'CALCULATED', 'ctx.label.subjective': 'SUBJECTIVE', 'ctx.label.hypothesis': 'HYPOTHESIS', 'ctx.label.na': 'NOT AVAILABLE', 'ctx.label.coach': 'DIAGNOSIS', 'ctx.best': 'Your best lap: {time} (L{lap}).', 'ctx.class_best': 'Best lap of your class: {driver}, {time} (L{lap}).', 'ctx.class_pace': 'Clean pace {you} against {cls} median of your class: {rank} of {cars}.', 'ctx.stint': 'Stint {n} (L{first}–L{last}): median {median}, trend {trend} s/lap.', 'ctx.no_pace': 'No timed laps.', 'ctx.few_laps': 'Only {n} clean laps: no consistency measure.', 'ctx.spread': '{n} clean laps: median {median}, interquartile range {iqr} s.', 'ctx.slow_lap': 'L{lap} {time}: +{over} s over your median{contact}.', 'ctx.slow_contact': '; LMU records a contact on that lap (a coincidence, no cause proven)', 'ctx.slow_none': '; no recorded event explains it', 'ctx.start_finish': 'Start P{grid} (P{cgrid} class) → finish P{p} (P{cp} class).', 'ctx.stop_positions': 'At the stop on L{lap} you went from P{a} to P{b}.', 'ctx.worst_lap': 'Biggest loss on track: {n} places on L{lap}{contact}.', 'ctx.worst_contact': ' (with a contact recorded by LMU)', 'ctx.no_positions': 'No positions per lap.', 'ctx.stops': 'Stops: {n}; in your class {stopped} of {cars} stopped.', 'ctx.stop_loss': 'Stop on L{lap}: {loss} s lost against your pace (class: {cls}).', 'ctx.ve_load': 'Energy at the start {start} % against ≈{need} % needed for {laps} laps; class median {cls} %; at the end {end} %.', 'ctx.fuel_load': 'Fuel at the start {start} % against ≈{need} % needed for {laps} laps; class median {cls} %; at the end {end} %.', 'ctx.strategy_few_laps': 'No strategy comparison: fewer than 5 clean laps.', 'ctx.strategy_no_class': 'No strategy comparison: no comparable class rivals.', 'ctx.contacts': '{n} contacts on laps {laps}; the biggest, magnitude {mag} on L{lap} with {other}. LMU does not say who caused it.', 'ctx.no_contacts': 'LMU records no contacts of yours.', 'ctx.contacts_not_logged': "Contacts: Stintoryx's log does not keep them.", 'ctx.car_none': 'No telemetry recording of this race in the catalogue: braking, rotation and balance cannot be measured.', 'ctx.car_many': 'Several recordings fit this race: none is picked.', 'ctx.car_not_analyzed': "There is a recording of this race ({file}): press «Analyse this race's telemetry».", 'ctx.coach_none': 'Diagnosis of {file}: no repeated findings.', 'ctx.memory_demo': 'DEMO mode is on: the DEMO memory never mixes with a real race.', 'ctx.memory_no_base': 'No Base selected: which memory is yours for this car and circuit is unknown.', 'ctx.memory_other_track': 'The selected Base is for another circuit: its memory is not used.', 'ctx.memory_unknown_car': 'The Base cannot be confirmed as the same car: its memory is not used.', 'ctx.memory_other_car': 'The selected Base is for another car: its memory is not used.', 'ctx.memory_empty': 'No real tests of yours with this car and circuit yet.', 'ctx.test': '{date}: {changes} → {verdict}{measured}.', 'ctx.test_pending': '{date}: {changes} → test pending.', 'ctx.test_measured': ' (with a measured evaluation)', 'ctx.pending': 'You have a pending test from {date} in Guided session.', 'ctx.no_words': 'Write how the car felt in this race to relate it.', 'ctx.remark': '«{what}»: {status}.', 'ctx.remark.no_telemetry': 'no telemetry of this race to check it against', 'ctx.remark.not_checkable': 'the Diagnosis cannot measure this kind of remark', 'ctx.remark.contrasted': 'Diagnosis: {rel}', 'ctx.remark_none': 'No symptom recognised in the text: use words like understeer, oversteer, braking or traction.', 'ctx.h.ve_load_short': 'With {start} % energy you could not reach {laps} laps (≈{need} % needed): the stop came from the starting load.', 'ctx.h.fuel_load_short': 'With {start} % fuel you could not reach {laps} laps (≈{need} % needed).', 'ctx.h.stint_fades': 'Your pace drops {trend} s/lap in stint {n}. Cause NOT PROVEN: it may be wear, load, traffic or driving.', 'ctx.h.slow_laps': 'Laps {laps} were slow with no recorded event explaining it.', 'ctx.h.remarks_unchecked': '{n} of your remarks cannot be checked against data yet.', 'ctx.t.start_with': 'Test: in your next {laps}-lap race, start with at least {pct} % and see whether the stop goes away.', 'ctx.t.record_stint': 'Test: record LMU telemetry in your next race and analyse L{first}–L{last} in Diagnosis to see in which corners the time goes.', 'ctx.t.diagnose_stint': 'Test: in Diagnosis, compare L{first}–L{last} with the first laps of the stint.', 'ctx.t.record_race': 'Test: record LMU telemetry in your next race to find where the time is lost.', 'ctx.t.diagnose_laps': "Test: review those laps in the Diagnosis of this race's recording.", 'ctx.t.record_remarks': 'Test: record telemetry in your next session and check your remarks in Diagnosis.', 'ctx.t.diagnose_remarks': "Test: analyse this race's telemetry to check them."})


def text(key: str, **values: object) -> str:
    """Active-language text; Spanish is the reference catalog for any missing entry."""
    catalog = TEXTS.get(current_language(), TEXTS["es-ES"])
    template = catalog.get(key, TEXTS["es-ES"][key])
    return template.format(**values) if values else template
# RACE-DATA-02: the Engineer's sources of a rebuilt race
TEXTS["es-ES"].update({'ctx.sec.sources': 'Fuentes de la reconstrucción', 'ctx.src_files': 'La carrera se reconstruye con {n} resultados de LMU (tandas guardadas y reanudadas).', 'ctx.src_stint': 'Stint {n} (V{first}–V{last}): {covered} de {laps} vueltas con telemetría verificada, de {sources}.', 'ctx.src_stint_none': 'Stint {n} (V{first}–V{last}): sin telemetría verificada.', 'ctx.src_gaps': 'Vueltas sin telemetría: {laps}. Ninguna prueba de Diagnóstico puede apoyarse en ellas.', 'ctx.car_scope': 'Ese Diagnóstico es de {file} y solo cubre las vueltas {laps} de la carrera.'})
TEXTS["en-US"].update({'ctx.sec.sources': 'Sources of the reconstruction', 'ctx.src_files': 'The race is rebuilt from {n} LMU results (saved and resumed sittings).', 'ctx.src_stint': 'Stint {n} (L{first}–L{last}): {covered} of {laps} laps with verified telemetry, from {sources}.', 'ctx.src_stint_none': 'Stint {n} (L{first}–L{last}): no verified telemetry.', 'ctx.src_gaps': 'Laps without telemetry: {laps}. No Diagnosis test can rely on them.', 'ctx.car_scope': 'That Diagnosis is of {file} and covers race laps {laps} only.'})
TEXTS['es-ES'].update({'ctx.car_mixed': 'El Diagnóstico de {file} incluye vueltas que la clasificación final sustituyó: no se usa para esta carrera.'})
TEXTS['en-US'].update({'ctx.car_mixed': 'The Diagnosis of {file} includes laps the final classification replaced: it is not used for this race.'})
