"""Texts of the Stintoryx shell (navigation, Settings, first start). The engineer pages keep the i18n catalogue."""
from __future__ import annotations

from stintoryx.i18n import current_language

TEXTS = {
    'es-ES': {
        'nav.engineer': 'Ingeniero', 'nav.overlay': 'Overlay de pedales', 'nav.pc': 'Rendimiento del PC', 'nav.settings': 'Ajustes',
        'tagline': 'Ingeniero de carrera offline para Le Mans Ultimate',
        'settings.title': 'Ajustes',
        'settings.language': 'Idioma de la interfaz',
        'settings.language_note': 'Se aplica al volver a abrir Stintoryx.',
        'settings.lmu': 'Instalación de Le Mans Ultimate',
        'settings.lmu_steam': 'Detectada en Steam: {path}', 'settings.lmu_manual': 'Elegida a mano: {path}',
        'settings.lmu_none': 'No detectada. Puedes elegir la carpeta del juego o trabajar con archivos sueltos.',
        'settings.lmu_choose': 'Elegir carpeta de LMU…', 'settings.lmu_bad': 'Esa carpeta no es una instalación de LMU.',
        'settings.data': 'Tus datos', 'settings.data_note': 'Perfil, diario de pruebas, memoria de reglajes, estrategias '
        'y registros. Solo en este PC; desinstalar no los borra.',
        'settings.open_data': 'Abrir carpeta de datos', 'settings.backup': 'Copia de seguridad ahora',
        'settings.backup_done': 'Copia verificada en {path}', 'settings.backup_fail': 'No se pudo hacer la copia: {why}',
        'settings.updates': 'Actualizaciones',
        'settings.updates_note': 'Versión {version}. Para actualizar, ejecuta el instalador de la versión nueva: '
        'sustituye el programa y conserva tus datos. Stintoryx no se conecta a Internet para buscar actualizaciones.',
        'settings.privacy': 'Privacidad',
        'settings.privacy_note': 'Stintoryx analiza los archivos de LMU en modo de solo lectura y guarda tus datos en '
        'este PC. El monitor de rendimiento puede medir la latencia con un ping ICMP a un servidor al que ya se '
        'conecta LMU. Puedes desactivar el monitor en Ajustes. El Ingeniero usa reglas locales, sin modelos de IA. '
        'El overlay lee tus pedales y tu volante de la memoria de LMU solo si lo autorizas en cada sesión; no guarda '
        'ni envía esos datos.',
        'settings.legal': 'Licencias y avisos', 'settings.open_legal': 'Ver licencias de terceros',
        'settings.disclaimer': 'Stintoryx es software libre: © 2026 JYrz4 (Stintoryx), licencia GNU AGPL versión 3 (AGPL-3.0-only), sin ninguna garantía. '
        'Puedes redistribuirlo y modificarlo con sus condiciones. El texto completo está en LICENSE.txt, en la carpeta del '
        'programa, y el código fuente en https://github.com/JYrz4/Stintoryx. '
        'Stintoryx no está afiliado a Motorsport Games, Studio 397 ni al ACO. '
        '«Le Mans Ultimate» es una marca de sus titulares. Usa Qt 6.11.2 y Qt for Python (© The Qt Company Ltd. y '
        'colaboradores) bajo la licencia LGPL-3.0, sin modificar y sustituibles: código fuente y derechos en la carpeta licenses.',
        'welcome.title': 'Bienvenido a Stintoryx',
        'welcome.body': '<p>Stintoryx analiza tus grabaciones de telemetría, reglajes y resultados de '
        '<b>Le Mans Ultimate</b> y te propone qué probar, con la evidencia de cada consejo.</p>'
        '<ul><li>El análisis de sesiones funciona <b>sin conexión</b>. Consulta en Ajustes cómo se mide la latencia.</li>'
        '<li>Solo <b>lee</b> los archivos del juego; nunca escribe en ellos.</li>'
        '<li>Tus datos se guardan en tu PC: {data}</li></ul>'
        '<p>Para empezar, activa la grabación de telemetría en las opciones de LMU, da unas vueltas y abre la '
        'grabación en <b>Telemetría</b>, o elige un reglaje <code>.svm</code> en <b>Setup</b>.</p>',
        'welcome.lmu_found': 'LMU detectado en: {path}',
        'welcome.lmu_missing': 'No he encontrado LMU en Steam. Puedes elegir su carpeta en Ajustes.',
        'welcome.start': 'Empezar',
        'pc.title': 'Rendimiento del PC en LMU',
        'pc.note': 'Mientras juegas a LMU, Stintoryx mide CPU, memoria, GPU, temperatura y latencia con el servidor al '
        'que ya está conectado el juego, y guarda un resumen por partida. FPS y tiempos de fotograma exigen '
        'PresentMon, que no se incluye en esta versión.',
        'pc.off': 'La medición del rendimiento está desactivada.', 'pc.toggle': 'Medir el rendimiento mientras juego',
    },
    'en-US': {
        'nav.engineer': 'Engineer', 'nav.overlay': 'Input overlay', 'nav.pc': 'PC performance', 'nav.settings': 'Settings',
        'tagline': 'Offline race engineer for Le Mans Ultimate',
        'settings.title': 'Settings',
        'settings.language': 'Interface language',
        'settings.language_note': 'Applies the next time Stintoryx starts.',
        'settings.lmu': 'Le Mans Ultimate installation',
        'settings.lmu_steam': 'Found in Steam: {path}', 'settings.lmu_manual': 'Chosen manually: {path}',
        'settings.lmu_none': 'Not found. Choose the game folder, or work with individual files.',
        'settings.lmu_choose': 'Choose LMU folder…', 'settings.lmu_bad': 'That folder is not an LMU installation.',
        'settings.data': 'Your data', 'settings.data_note': 'Profile, test journal, setup memory, strategies and logs. '
        'Only on this PC; uninstalling keeps them.',
        'settings.open_data': 'Open data folder', 'settings.backup': 'Back up now',
        'settings.backup_done': 'Verified backup in {path}', 'settings.backup_fail': 'Backup failed: {why}',
        'settings.updates': 'Updates',
        'settings.updates_note': 'Version {version}. To update, run the new version\'s installer: it replaces the '
        'program and keeps your data. Stintoryx never goes online to look for updates.',
        'settings.privacy': 'Privacy',
        'settings.privacy_note': 'Stintoryx reads LMU files without modifying them and saves your data on this PC. '
        'The performance monitor may measure latency with an ICMP ping to a server LMU already connects to. '
        'You can switch monitoring off in Settings. The Engineer uses local rules, with no AI models. '
        'The overlay reads your pedals and steering from LMU memory only if you authorize it in each session; it never '
        'saves or sends that data.',
        'settings.legal': 'Licences and notices', 'settings.open_legal': 'View third-party licences',
        'settings.disclaimer': 'Stintoryx is free software: © 2026 JYrz4 (Stintoryx), GNU AGPL version 3 licence (AGPL-3.0-only), with no warranty. '
        'You may redistribute and modify it under its terms. The full text is in LICENSE.txt, in the program folder, and the '
        'source code at https://github.com/JYrz4/Stintoryx. '
        'Stintoryx is not affiliated with Motorsport Games, Studio 397 or the ACO. '
        '"Le Mans Ultimate" is a trademark of its owners. Uses Qt 6.11.2 and Qt for Python (© The Qt Company Ltd. and '
        'contributors) under the LGPL-3.0, unmodified and replaceable: source code and your rights in the licenses folder.',
        'welcome.title': 'Welcome to Stintoryx',
        'welcome.body': '<p>Stintoryx analyses your <b>Le Mans Ultimate</b> telemetry recordings, setups and results '
        'and suggests what to try next, with the evidence behind each piece of advice.</p>'
        '<ul><li>Session analysis works <b>offline</b>. See Settings for how latency is measured.</li>'
        '<li>It only <b>reads</b> game files; it never writes to them.</li>'
        '<li>Your data stay on your PC: {data}</li></ul>'
        '<p>To start, enable telemetry recording in the LMU options, drive a few laps and open the recording in '
        '<b>Telemetry</b>, or pick a <code>.svm</code> setup in <b>Setup</b>.</p>',
        'welcome.lmu_found': 'LMU found at: {path}',
        'welcome.lmu_missing': 'LMU was not found in Steam. You can choose its folder in Settings.',
        'welcome.start': 'Get started',
        'pc.title': 'PC performance in LMU',
        'pc.note': 'While you play LMU, Stintoryx measures CPU, memory, GPU, temperature and latency to the server the '
        'game is already connected to, and stores one summary per session. FPS and frame times need PresentMon, '
        'which this version does not include.',
        'pc.off': 'Performance measurement is off.', 'pc.toggle': 'Measure performance while I play',
    },
}


def text(key: str, **values) -> str:
    table = TEXTS.get(current_language(), TEXTS['es-ES'])
    value = table.get(key) or TEXTS['es-ES'][key]
    return value.format(**values) if values else value


def check() -> list:
    """Keys missing in one language (empty = complete)."""
    es, en = set(TEXTS['es-ES']), set(TEXTS['en-US'])
    return sorted(es ^ en)
