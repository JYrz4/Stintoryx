"""Gaming texts: the «Por juego» section, the advice and the short PresentMon states (ES reference, EN)."""
from __future__ import annotations

from stintoryx.ui.i18n import current_language

ES = {
    'title': 'POR JUEGO · historial, recomendaciones y tu perfil',
    'games.none': 'Aún no hay partidas registradas: se registran solas al jugar (más de 1 minuto).',
    'games.label': 'Juego:', 'btn.refresh': 'Actualizar',
    'sec.last': 'Última partida', 'sec.advice': 'Recomendaciones', 'sec.history': 'Historial', 'sec.profile': 'Tu perfil para este juego',
    'last.line': '{date} · {minutes} min · GPU media {gpu} % (p95 {gpu95} %) · {temp} °C máx · VRAM p95 {vram} % · '
                 'CPU media {cpu} % · juego {cores} núcleos · segundo plano {bg} % · latencia {rtt} ms',
    'col.date': 'Fecha', 'col.minutes': 'Min', 'col.gpu': 'GPU %', 'col.temp': '°C máx', 'col.vram': 'VRAM %',
    'col.cpu': 'CPU %', 'col.cores': 'Núcleos juego', 'col.rtt': 'Latencia ms',
    'profile.target': 'FPS objetivo (0 = sin objetivo)', 'profile.priority': 'Prioridad',
    'profile.settings': 'Ajustes que usas (resolución, calidad, DLSS…)', 'profile.notes': 'Notas',
    'btn.save': 'Guardar perfil', 'saved': 'Perfil guardado.', 'err': 'No se pudo guardar: {why}.',
    'prio.balanced': 'equilibrado', 'prio.fps': 'más FPS', 'prio.quality': 'calidad', 'prio.latency': 'baja latencia', 'prio.quiet': 'silencio',
    'kind.MEASURED': 'MEDIDO', 'kind.HYPOTHESIS': 'HIPÓTESIS',
    'a.gpu_bound': 'La GPU marca el ritmo (p95 {gpu_p95} %). Para más FPS: bajar resolución o calidad, o activar DLSS/FSR; la CPU tiene margen.',
    'a.cpu_bound': 'Probable límite de CPU: GPU media {gpu_avg} % mientras el juego usa {cores} núcleos con la CPU total al {cpu} %. Suele ser un hilo principal al límite: subir calidad gráfica no te costaría FPS; bajar opciones de CPU (tráfico, IA, distancia) sí ayuda.',
    'a.gpu_headroom': 'La GPU va holgada (media {gpu_avg} %): hay margen para más calidad si no hay límite de FPS.',
    'a.light_load': 'Carga ligera (GPU media {gpu_avg} %): menú, límite de FPS o V-Sync. No es un cuello de botella.',
    'a.throttle_thermal': 'La GPU se frena por temperatura en el {share} % de las muestras (máx {temp_max} °C): revisa la ventilación o la curva de ventiladores.',
    'a.throttle_power_cap': 'La GPU llega a su límite de consumo en el {share} % de las muestras: normal en cargas altas; solo importa si ves bajadas de FPS.',
    'a.throttle_hw_slowdown': 'Frenado de hardware en el {share} % de las muestras (suele ser temperatura o alimentación): revísalo.',
    'a.gpu_hot': 'GPU a {temp_max} °C de máxima: alta para tu tarjeta; revisa la ventilación.',
    'a.vram_full': 'VRAM al {vram_p95} % (p95): puede causar tirones. Bajar texturas o resolución.',
    'a.ram_full': 'RAM al {ram_p95} % (p95): cierra programas antes de jugar.',
    'a.background': 'Otros programas usan de media el {avg} % de la CPU mientras juegas: {top}.',
    'a.latency': 'Latencia al servidor {avg} ms de media (variación {jitter} ms): si notas retraso, prueba por cable o revisa la red.',
    'a.icmp_loss': 'El {loss} % de los pings al servidor no tuvo respuesta: muchos servidores ignoran el ping, así que solo es una pista.',
    'a.monitor_slower': 'El juego está en el monitor de {res} a {hz} Hz, y tienes otro a {best} Hz: si quieres más fluidez, juega en ese o sube su frecuencia.',
    'a.target_above_refresh': 'Tu objetivo de {target} FPS está por encima de los {hz} Hz del monitor donde juegas: no verás los fotogramas extra.',
    'a.power_plan': 'Plan de energía «{name}»: no es de alto rendimiento. Puede limitar relojes en algunos juegos.',
    'a.game_dvr': 'La grabación en segundo plano de la Xbox Game Bar está activada: tiene un coste pequeño; desactívala si no la usas.',
    'a.game_mode_off': 'El Modo Juego de Windows está desactivado.',
    'a.drift_gpu_temp': 'GPU más caliente que tu media en este juego: {now} °C frente a {usual} °C.',
    'a.drift_rtt_ms': 'Latencia peor que tu media en este juego: {now} ms frente a {usual} ms.',
    'a.drift_background_cpu': 'Más carga en segundo plano que tu media en este juego: {now} % frente a {usual} %.',
    'a.no_fps': 'Los FPS y tiempos de fotograma no se miden: Windows solo los da con permisos de administrador (PresentMon).',
    'none': '—',
}
EN = {
    'title': 'PER GAME · history, recommendations and your profile',
    'games.none': 'No sessions recorded yet: they are recorded on their own when you play (over 1 minute).',
    'games.label': 'Game:', 'btn.refresh': 'Refresh',
    'sec.last': 'Last session', 'sec.advice': 'Recommendations', 'sec.history': 'History', 'sec.profile': 'Your profile for this game',
    'last.line': '{date} · {minutes} min · GPU avg {gpu} % (p95 {gpu95} %) · {temp} °C max · VRAM p95 {vram} % · '
                 'CPU avg {cpu} % · game {cores} cores · background {bg} % · latency {rtt} ms',
    'col.date': 'Date', 'col.minutes': 'Min', 'col.gpu': 'GPU %', 'col.temp': '°C max', 'col.vram': 'VRAM %',
    'col.cpu': 'CPU %', 'col.cores': 'Game cores', 'col.rtt': 'Latency ms',
    'profile.target': 'Target FPS (0 = none)', 'profile.priority': 'Priority',
    'profile.settings': 'Settings you use (resolution, quality, DLSS…)', 'profile.notes': 'Notes',
    'btn.save': 'Save profile', 'saved': 'Profile saved.', 'err': 'Could not save: {why}.',
    'prio.balanced': 'balanced', 'prio.fps': 'more FPS', 'prio.quality': 'quality', 'prio.latency': 'low latency', 'prio.quiet': 'quiet',
    'kind.MEASURED': 'MEASURED', 'kind.HYPOTHESIS': 'HYPOTHESIS',
    'a.gpu_bound': 'The GPU sets the pace (p95 {gpu_p95} %). For more FPS: lower resolution or quality, or enable DLSS/FSR; the CPU has headroom.',
    'a.cpu_bound': 'Likely CPU limit: GPU avg {gpu_avg} % while the game uses {cores} cores with the whole CPU at {cpu} %. Usually one main thread at its limit: raising graphics would not cost FPS; lowering CPU options (traffic, AI, distance) helps.',
    'a.gpu_headroom': 'The GPU has headroom (avg {gpu_avg} %): room for more quality if there is no FPS cap.',
    'a.light_load': 'Light load (GPU avg {gpu_avg} %): a menu, an FPS cap or V-Sync. Not a bottleneck.',
    'a.throttle_thermal': 'The GPU slows down for temperature in {share} % of samples (max {temp_max} °C): check airflow or the fan curve.',
    'a.throttle_power_cap': 'The GPU reaches its power limit in {share} % of samples: normal under heavy load; only matters if FPS drops.',
    'a.throttle_hw_slowdown': 'Hardware slowdown in {share} % of samples (usually temperature or power delivery): check it.',
    'a.gpu_hot': 'GPU at {temp_max} °C max: high for your card; check airflow.',
    'a.vram_full': 'VRAM at {vram_p95} % (p95): may cause stutter. Lower textures or resolution.',
    'a.ram_full': 'RAM at {ram_p95} % (p95): close programs before playing.',
    'a.background': 'Other programs use {avg} % of the CPU on average while you play: {top}.',
    'a.latency': 'Server latency {avg} ms on average (variation {jitter} ms): if you feel lag, try a cable or check the network.',
    'a.icmp_loss': '{loss} % of pings to the server got no reply: many servers ignore ping, so it is only a hint.',
    'a.monitor_slower': 'The game is on the {res} monitor at {hz} Hz, and you have another at {best} Hz: for more smoothness play there or raise its refresh rate.',
    'a.target_above_refresh': 'Your {target} FPS target is above the {hz} Hz of the monitor you play on: you will not see the extra frames.',
    'a.power_plan': 'Power plan “{name}”: not a high-performance one. It may limit clocks in some games.',
    'a.game_dvr': "Xbox Game Bar's background recording is on: it has a small cost; turn it off if you do not use it.",
    'a.game_mode_off': "Windows' Game Mode is off.",
    'a.drift_gpu_temp': 'GPU hotter than your usual in this game: {now} °C against {usual} °C.',
    'a.drift_rtt_ms': 'Latency worse than your usual in this game: {now} ms against {usual} ms.',
    'a.drift_background_cpu': 'More background load than your usual in this game: {now} % against {usual} %.',
    'a.no_fps': 'FPS and frame times are not measured: Windows only gives them with administrator rights (PresentMon).',
    'none': '—',
}
TEXTS = {'es-ES': ES, 'en-US': EN}


def text(key, **values):
    catalog = TEXTS.get(current_language(), ES)
    template = catalog.get(key) or ES.get(key) or key
    try:
        return template.format(**values) if values else template
    except (KeyError, IndexError, ValueError):
        return template


def advice_text(item):
    d = dict(item.get('data') or {})
    if 'top' in d:
        d['top'] = ', '.join(f'{n} {c} %' for n, c in (d['top'] or [])[:3]) or '—'
    return text('a.' + item['id'], **d)
ES.update({ 'col.fps': 'FPS', 'col.low': '1 % low', 'col.stutter': 'Tirones/min', 'frames.line': 'Fotogramas (PresentMon): {fps_avg} FPS de media · 1 % low {fps_1low} · 0,1 % low {fps_01low} · frame time p50 {ft_p50} ms / p99 {ft_p99} ms · {stutter_per_min} tirones/min · {dropped_pct} % no mostrados · GPU limitando el {gpu_bound_pct} % · CPU esperando el {cpu_wait_pct} % · {present_mode} · V-Sync {vsync_pct} % · latencia {latency_ms} ms · cubre el {coverage_pct} % de la partida', 'frames.status.missing': 'FPS sin medir: PresentMon no está instalado en Stintoryx.', 'frames.status.tampered': 'FPS sin medir: el PresentMon de Stintoryx no coincide con la versión verificada; no se ejecuta.', 'frames.status.no_permission': 'FPS sin medir: tu usuario aún no está en «Usuarios del registro de rendimiento» (o falta cerrar sesión y volver a entrar).', 'frames.status.access_denied': 'FPS sin medir: Windows denegó la sesión de captura (permiso).', 'frames.status.failed': 'FPS sin medir: PresentMon no arrancó o no entregó datos.', 'frames.status.no_frames': 'FPS sin medir: PresentMon no vio fotogramas de este juego.', 'frames.status.off': 'FPS sin medir en esta partida (registrada antes de PresentMon).', 'a.frames_gpu_bound': 'La GPU marca el ritmo en el {gpu_bound} % de los fotogramas ({fps} FPS): para más FPS, bajar resolución o calidad, o DLSS/FSR.', 'a.frames_cpu_bound': 'La CPU marca el ritmo: la GPU solo limita el {gpu_bound} % de los fotogramas ({fps} FPS). Bajar opciones de CPU (tráfico, IA, distancia de visión) ayuda; subir gráficos apenas cuesta FPS.', 'a.frame_capped': 'Un límite de FPS o V-Sync sujeta el juego: la CPU espera en el {cpu_wait} % de los fotogramas ({fps} FPS). No es un cuello de botella.', 'a.stutters': '{per_min} tirones por minuto ({stutters} en la partida): suelen venir de compilación de shaders, carga de datos, VRAM llena o procesos en segundo plano.', 'a.uneven_pacing': 'Ritmo irregular: el 1 % low ({low} FPS) está muy por debajo de la media ({avg} FPS). Un límite de FPS algo por debajo de la media suele estabilizarlo.', 'a.dropped': 'El {pct} % de los fotogramas no llegó a mostrarse.', 'a.composed_present': 'El juego se presenta en modo «{mode}» (compuesto por Windows): añade latencia. Prueba pantalla completa o ventana sin bordes con «optimizaciones de pantalla completa».', 'a.below_target': '{fps} FPS de media, por debajo de tu objetivo de {target}.', 'a.above_refresh': '{fps} FPS de media en un monitor de {hz} Hz sin V-Sync: los fotogramas extra no se ven; un límite algo por debajo de {hz} reduce consumo y temperatura.', 'a.frames_partial': 'Los fotogramas cubren solo el {coverage} % de la partida: compárala con cautela.', 'a.drift_fps_avg': 'Menos FPS que tu media en este juego: {now} frente a {usual}.', 'a.drift_fps_1low': '1 % low peor que tu media en este juego: {now} frente a {usual} FPS.', 'a.drift_stutter_per_min': 'Más tirones que tu media en este juego: {now}/min frente a {usual}/min.', 'a.no_fps': 'FPS y tiempos de fotograma sin medir en esta partida: el cuello de botella de arriba es una hipótesis.'})
EN.update({ 'col.fps': 'FPS', 'col.low': '1 % low', 'col.stutter': 'Stutters/min', 'frames.line': 'Frames (PresentMon): {fps_avg} FPS avg · 1 % low {fps_1low} · 0.1 % low {fps_01low} · frame time p50 {ft_p50} ms / p99 {ft_p99} ms · {stutter_per_min} stutters/min · {dropped_pct} % not shown · GPU limiting {gpu_bound_pct} % · CPU waiting {cpu_wait_pct} % · {present_mode} · V-Sync {vsync_pct} % · latency {latency_ms} ms · covers {coverage_pct} % of the session', 'frames.status.missing': 'FPS not measured: PresentMon is not installed in Stintoryx.', 'frames.status.tampered': "FPS not measured: Stintoryx's PresentMon does not match the verified version; it is not run.", 'frames.status.no_permission': 'FPS not measured: your user is not in "Performance Log Users" yet (or needs to sign out and back in).', 'frames.status.access_denied': 'FPS not measured: Windows denied the capture session (permission).', 'frames.status.failed': 'FPS not measured: PresentMon did not start or gave no data.', 'frames.status.no_frames': 'FPS not measured: PresentMon saw no frames from this game.', 'frames.status.off': 'FPS not measured in this session (recorded before PresentMon).', 'a.frames_gpu_bound': 'The GPU sets the pace on {gpu_bound} % of frames ({fps} FPS): for more FPS lower resolution or quality, or use DLSS/FSR.', 'a.frames_cpu_bound': 'The CPU sets the pace: the GPU limits only {gpu_bound} % of frames ({fps} FPS). Lowering CPU options (traffic, AI, view distance) helps; raising graphics barely costs FPS.', 'a.frame_capped': 'An FPS cap or V-Sync holds the game: the CPU waits on {cpu_wait} % of frames ({fps} FPS). Not a bottleneck.', 'a.stutters': '{per_min} stutters per minute ({stutters} in the session): usually shader compilation, data streaming, full VRAM or background processes.', 'a.uneven_pacing': 'Uneven pacing: the 1 % low ({low} FPS) is far below the average ({avg} FPS). A cap a little under the average usually steadies it.', 'a.dropped': '{pct} % of frames were never shown.', 'a.composed_present': 'The game presents in "{mode}" mode (composed by Windows): it adds latency. Try fullscreen or borderless with fullscreen optimisations.', 'a.below_target': '{fps} FPS on average, below your {target} target.', 'a.above_refresh': '{fps} FPS on average on a {hz} Hz monitor without V-Sync: the extra frames are not seen; a cap a little under {hz} lowers power and heat.', 'a.frames_partial': 'Frames cover only {coverage} % of the session: compare it with care.', 'a.drift_fps_avg': 'Fewer FPS than your usual in this game: {now} against {usual}.', 'a.drift_fps_1low': '1 % low worse than your usual in this game: {now} against {usual} FPS.', 'a.drift_stutter_per_min': 'More stutters than your usual in this game: {now}/min against {usual}/min.', 'a.no_fps': 'FPS and frame times not measured in this session: the bottleneck above is a hypothesis.'})
ES.update({'a.vsync_capped': 'V-Sync activo: el juego va sincronizado con el monitor ({fps} FPS en un monitor de {hz} Hz). No es un cuello de botella; si quieres menos latencia, prueba un límite de FPS o G-Sync/FreeSync.'})
EN.update({'a.vsync_capped': 'V-Sync on: the game is synced to the monitor ({fps} FPS on a {hz} Hz monitor). Not a bottleneck; for lower latency try an FPS cap or G-Sync/FreeSync.'})
ES.update({'fs.fps': 'PresentMon {fps} FPS', 'fs.waiting': 'PresentMon esperando fotogramas',
           'fs.starting': 'PresentMon arrancando', 'fs.stopped': 'PresentMon parado', 'fs.ended': 'PresentMon terminado',
           'fs.failed': 'PresentMon sin datos', 'fs.access_denied': 'PresentMon sin permiso (acceso denegado)',
           'fs.missing': 'PresentMon no instalado', 'fs.tampered': 'PresentMon no verificado: no se ejecuta',
           'fs.no_permission': 'sin permiso para FPS (cierra sesión y vuelve a entrar)', 'fs.off': 'FPS sin medir'})
EN.update({'fs.fps': 'PresentMon {fps} FPS', 'fs.waiting': 'PresentMon waiting for frames',
           'fs.starting': 'PresentMon starting', 'fs.stopped': 'PresentMon stopped', 'fs.ended': 'PresentMon ended',
           'fs.failed': 'PresentMon gave no data', 'fs.access_denied': 'PresentMon denied (access denied)',
           'fs.missing': 'PresentMon not installed', 'fs.tampered': 'PresentMon not verified: not run',
           'fs.no_permission': 'no permission for FPS (sign out and back in)', 'fs.off': 'FPS not measured'})


def frames_state_text(state, fps=None):
    """One short phrase for the live state of PresentMon (the «Ahora» card and the FPS chart)."""
    if fps:
        return text('fs.fps', fps=fps)
    if state == 'capturing':
        return text('fs.waiting')
    return text('fs.' + (state or 'off')) if ('fs.' + (state or 'off')) in ES else text('fs.off')
ES.update({'nav.summary': 'Resumen', 'nav.performance': 'Rendimiento', 'nav.history': 'Historial', 'nav.profile': 'Perfil', 'nav.vision': 'Live Vision', 'tile.game': 'Juego', 'tile.fps': 'FPS', 'tile.gpu': 'GPU', 'tile.cpu': 'CPU del juego (núcleos)', 'tile.game.idle': 'Se detecta solo al abrirlo', 'tile.fps.last': 'última partida · 1 % low {low}', 'tile.last': 'última partida', 'tile.cpu.cores': 'última partida', 'tile.fps.process': 'PresentMon · {process}', 'tile.gpu.temp': '{temp} °C máx', 'tile.cpu.cost': 'coste de Stintoryx {cost} s de CPU', 'sum.last_title': 'Última partida válida', 'btn.more': 'Ver rendimiento', 'sum.last': '{game} · {date} · {minutes} min · {fps} FPS de media · 1 % low {low} · GPU media {gpu} %', 'sum.more': '… y {n} más en Rendimiento.', 'sum.no_valid': 'Aún no hay una partida válida de este juego.', 'last.no_valid': 'Ninguna partida válida de este juego todavía.', 'col.valid': 'Válida', 'valid.yes': 'Sí', 'invalid.idle_process': 'No (lanzador)', 'invalid.count': '{n} partida(s) no válida(s) en el historial: Stintoryx midió un proceso sin actividad (el lanzador). No se usan para recomendaciones ni comparaciones.', 'a.invalid_session': 'Partida no válida: Stintoryx midió un proceso que no era el juego (sin actividad de CPU, el lanzador). No se usa para recomendaciones ni comparaciones.', 'hist.note': 'Las partidas «No» se conservan pero no cuentan. Los tirones de partidas antiguas jugadas por encima de los Hz del monitor no son comparables y se muestran como «—».', 'profile.no_target': 'sin objetivo', 'profile.target': 'FPS objetivo', 'profile.settings_label': 'Ajustes', 'profile.notes_label': 'Notas', 'profile.why': 'El perfil ajusta las recomendaciones de este juego (por ejemplo, el FPS objetivo). Solo se guarda al pulsar «Guardar perfil».', 'games.label': 'Juego:'})
EN.update({'nav.summary': 'Summary', 'nav.performance': 'Performance', 'nav.history': 'History', 'nav.profile': 'Profile', 'nav.vision': 'Live Vision', 'tile.game': 'Game', 'tile.fps': 'FPS', 'tile.gpu': 'GPU', 'tile.cpu': 'Game CPU (cores)', 'tile.game.idle': 'Detected when you open it', 'tile.fps.last': 'last session · 1 % low {low}', 'tile.last': 'last session', 'tile.cpu.cores': 'last session', 'tile.fps.process': 'PresentMon · {process}', 'tile.gpu.temp': '{temp} °C max', 'tile.cpu.cost': 'Stintoryx cost {cost} s of CPU', 'sum.last_title': 'Last valid session', 'btn.more': 'See performance', 'sum.last': '{game} · {date} · {minutes} min · {fps} FPS avg · 1 % low {low} · GPU avg {gpu} %', 'sum.more': '… and {n} more in Performance.', 'sum.no_valid': 'No valid session of this game yet.', 'last.no_valid': 'No valid session of this game yet.', 'col.valid': 'Valid', 'valid.yes': 'Yes', 'invalid.idle_process': 'No (launcher)', 'invalid.count': '{n} invalid session(s) in the history: Stintoryx measured an idle process (the launcher). They are not used for advice or comparisons.', 'a.invalid_session': 'Invalid session: Stintoryx measured a process that was not the game (no CPU activity, the launcher). Not used for advice or comparisons.', 'hist.note': '"No" sessions are kept but do not count. Stutters of older sessions played above the monitor refresh rate are not comparable and show as "—".', 'profile.no_target': 'no target', 'profile.target': 'Target FPS', 'profile.settings_label': 'Settings', 'profile.notes_label': 'Notes', 'profile.why': 'The profile tunes this game\'s advice (for example the target FPS). It is only saved when you press "Save profile".', 'games.label': 'Game:'})
