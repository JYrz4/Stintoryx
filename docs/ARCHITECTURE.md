# Arquitectura de Stintoryx

`run_stintoryx.py` inicia la aplicación desde el checkout y es el punto de entrada de Nuitka.
`src/stintoryx/cli.py` selecciona el modo gráfico o invoca un worker de la lista permitida.
La distribución compilada usa el mismo flujo en su ejecutable.

| Área en `src/stintoryx` | Responsabilidad |
| --- | --- |
| `core` | Rutas, ajustes, backups y transporte de workers |
| `telemetry`, `tracks` | Lectura DuckDB, vueltas y segmentos, referencias y recursos 3D |
| `sessions`, `live` | Catálogo, resultados XML, análisis de sesiones y contratos de captura y reproducción |
| `setups`, `engineering` | Reglajes SVM, su historial, recomendaciones, evidencias, sesiones de ingeniería y respuestas sobre los datos del piloto |
| `driving`, `radio` | Análisis de conducción, entrenamiento y mensajes |
| `overlay` | Entradas del piloto para el overlay: muestreo, historial, preferencias y lectura autorizada de LMU |
| `strategy` | Estrategia, simulación, Pit Wall y competición |
| `system`, `ai` | Entorno de juego, rendimiento del PC e interfaces de IA sin proveedor en la exportación pública |
| `ui`, `i18n` | Ventanas PySide6 de Studio y clásica, widgets, apariencia y traducciones |

Ambas interfaces llaman a las mismas áreas funcionales. Los motores son independientes de PySide6.
Los lectores DuckDB se ejecutan en procesos aislados coordinados por `core.paths.worker_command`.
Con código fuente se inicia el lanzador con Python, y en la distribución se invoca el mismo ejecutable.
Si añades un worker, actualiza la lista de `cli.py` y su prueba de arranque. El compilador incluye esa
lista. El despachador también acepta las invocaciones `core.*` publicadas en 0.1.1.

## Recursos y datos

- `assets/` y `data/tracks/` contienen recursos de lectura. Se buscan junto al ejecutable
  en la distribución y en la raíz del checkout al ejecutar desde código.
- La caché regenerable `vertices.f32` y su manifiesto se generan a partir de los mosaicos GLB.
  Git conserva los recursos de origen. La compilación prepara la caché en su carpeta de salida.
- El perfil mantiene la ruta `%LOCALAPPDATA%\Stintoryx`, las rutas relativas de los archivos y las versiones
  de esquema de 0.1.1. Define `STINTORYX_HOME` con una ruta absoluta para probar con un perfil independiente.
  Los ajustes y el espacio de trabajo de Studio (`config/studio.ini`) están incluidos en los backups.
- Los identificadores históricos forman parte del contrato de compatibilidad. Se conservan las etiquetas JSON
  `nexo.*`, los archivos de apariencia `nexo-appearance-v*`, la tabla `nexo_segment` y el protocolo
  `NEXO_LIVE/1`. Así, ambas versiones leen los mismos datos sin conversión. Los perfiles, las configuraciones
  y los backups guardan valores y estructuras sin serializar nombres de módulos Python.
- El adaptador E2 usa el nombre y contrato del proveedor opcional. El modelo y el paquete del proveedor quedan
  fuera de la distribución. LIVE y voz permanecen desactivadas.
- El overlay (`ui/overlay/worker.py`) es un worker de larga vida: recibe órdenes JSON por stdin, publica su estado por
  stdout y termina cuando se cierra stdin. Es el único que abre `LMU_Data` (`overlay/lmu_source.py`): solo lectura, con
  la autorización recibida en esa sesión y tras comprobar la huella de las cabeceras del SDK. No depende de
  `LIVE_BLOCKED`, que sigue cerrando la fuente LIVE general.
- Las pruebas opcionales leen grabaciones de `STINTORYX_TEST_RECORDINGS` y el proveedor E2 de
  `STINTORYX_TEST_E2_ROOT`. La batería normal usa perfiles y datos de prueba aislados.

`Releases/Archive` conserva los binarios para volver a una versión anterior. El historial de Git conserva
su código. Consulta la [compilación de paquetes](DESARROLLO.md#compilar-los-paquetes).

Stintoryx se originó en el ingeniero de carrera del proyecto NEXO el 28 de noviembre de 2026.
