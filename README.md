<img src="assets/brand/stintoryx-logo.png" width="320" alt="Logotipo de Stintoryx">

# Stintoryx

> **Desarrollo en curso · `dev/update` · B03.3**
>
> Esta rama contiene código en evaluación. Las descargas de Windows y las capturas corresponden a 0.1.11. Para probar estos cambios, sigue [Ejecutar desde el código fuente](#ejecutar-desde-el-código-fuente).
>
> El Ingeniero público funciona con reglas locales. Quedan pendientes la validación con un modelo local real y un ensayo A/B/A en pista con un piloto. La exportación pública excluye la integración experimental con modelos.

Estación de ingeniería de carrera para **Le Mans Ultimate (LMU)**. Revisa telemetría, compara vueltas y reglajes, prepara ensayos y planifica stints desde el mismo espacio de trabajo.

Stintoryx es una aplicación independiente para Windows y software libre bajo la licencia **`AGPL-3.0-only`** ([LICENSE](LICENSE) · [NOTICE](NOTICE)).

[Descargas para Windows](https://github.com/JYrz4/Stintoryx/releases) · [Manual](docs/MANUAL.md) · [Preguntas frecuentes](docs/FAQ.md) · [Notas de 0.1.11](docs/RELEASE-NOTES-0.1.11.md) · [Historial](CHANGELOG.md)

## Funcionalidades

![Inicio de Studio Signature con el circuito de La Sarthe y una sesión sintética](docs/images/studio-signature-home.png)

[Ver Telemetría con cursor compartido e inspector](docs/images/studio-signature-telemetry.png) ·
[Sistema visual Studio Signature](docs/STUDIO_SIGNATURE.md)

| Herramienta | Qué puedes hacer |
| --- | --- |
| **Telemetría e Historial** | Inspeccionar señales, vueltas, stints y grabaciones DuckDB. Abrir resultados XML y comparar sesiones compatibles. |
| **Ingeniero y Garaje** | Revisar reglajes SVM, diagnosticar con el contexto del piloto y evaluar ensayos A/B/A. Consultar memoria, preferencias y comparaciones de maniobras cuando hay evidencia suficiente. |
| **Estrategia** | Planificar consumo, paradas, stints y escenarios de carrera. |
| **Overlay** | Ver pedales, volante y su gráfica reciente sobre LMU en ventana sin bordes. Lee la memoria compartida del juego solo si lo autorizas en cada sesión. |
| **Entrenador** | Revisar el rendimiento de las sesiones y definir ejercicios a partir de oportunidades de conducción. |
| **Visor 2D/3D** | Visualizar trazado y vueltas sobre Circuit de la Sarthe (datos públicos IGN / OpenStreetMap). |

Las capturas usan datos sintéticos. El análisis histórico lee los archivos de LMU en modo **solo lectura** sin modificarlos. **LIVE y voz están desactivados** (`LIVE_BLOCKED = True`, `APP_SESSION_GRANTS = False`). El overlay de pedales tiene un acceso propio y separado: solo lectura, autorizado en cada sesión. El Ingeniero funciona con reglas y cálculos deterministas locales, sin modelos de IA. La validación técnica usa grabaciones sintéticas y no acredita una sesión de conducción real.

## Requisitos

- Windows 10 1809 o posterior (x64), o Windows 11 (x64).
- **Python 3.13 x64** para ejecutar desde código fuente o compilar.
- Soporte OpenGL en el equipo para el visor 3D.
- Para paquetes compilados de Windows: [Microsoft Visual C++ Redistributable v14 x64](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist/).
- Para compilar el instalador de Windows: MSVC Build Tools e [Inno Setup 6](https://jrsoftware.org/).

## Instalar la versión publicada para Windows

1. En [Releases](https://github.com/JYrz4/Stintoryx/releases) elige el instalador o el ZIP portátil y coteja su SHA-256 con `SHA256SUMS-<versión>.txt`. Los binarios no llevan firma Authenticode y Windows puede mostrar un aviso de editor desconocido.
2. Abre Stintoryx. Con el ZIP, extrae la carpeta completa y ejecuta `Stintoryx.exe`.
3. Abre una grabación en **Telemetría** o localiza tu instalación de LMU en **Ajustes**. El [manual](docs/MANUAL.md) explica cómo actualizar y hacer copias de seguridad.

## Ejecutar desde el código fuente

```powershell
# 1. Preparar entorno virtual (.venv) con dependencias de ejecución
.\Preparar-Entorno.cmd

# 2. Abrir Stintoryx (Studio Signature por defecto)
.\Abrir-Stintoryx.cmd

# Interfaz clásica opcional
.\.venv\Scripts\python.exe run_stintoryx.py --classic-ui

# Verificar versión sin abrir interfaz gráfica
.\.venv\Scripts\python.exe run_stintoryx.py --version
```

También puedes instalar manualmente en un entorno limpio de Python 3.13 x64:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run_stintoryx.py
```

## Pruebas y compilación

```powershell
# Instalar dependencias de desarrollo y compilación (pytest, Nuitka)
.\Preparar-Desarrollo.cmd

# Ejecutar pruebas
.\.venv\Scripts\python.exe -m pytest

# Compilar el ZIP portátil y el instalador (Nuitka + Inno Setup)
.\.venv\Scripts\python.exe packaging\build.py --public
# Solo ZIP portátil de vista previa (sin instalador):
.\.venv\Scripts\python.exe packaging\build.py --public --no-installer
```

Consulta [docs/DESARROLLO.md](docs/DESARROLLO.md) y [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) para más detalles técnicos. Cada paquete incluye `SOURCE.txt`, con la etiqueta y la huella del árbol de fuentes del que procede. `packaging\build.py --source-digest` calcula la de tu copia.

## Documentación, licencias y gobernanza

- [Licencia AGPL-3.0-only](LICENSE) · [Avisos de copyright](NOTICE)
- [Avisos de terceros y datos geográficos (Qt, Python, DuckDB, psutil, IGN, OSM)](THIRD_PARTY_NOTICES.md)
- [Fuentes y sustitución de Qt (LGPL-3.0)](QT-SOURCES.md)
- [Política de uso de marca y logotipo](TRADEMARKS.md)
- [Cómo contribuir (DCO y sala limpia)](CONTRIBUTING.md)
- [Política de seguridad y vulnerabilidades](SECURITY.md)
- [Privacidad](PRIVACY.md) · [Transparencia sobre IA](AI-TRANSPARENCY.md) · [Historial de cambios](CHANGELOG.md)

## Aviso de independencia

Stintoryx no está afiliado, patrocinado ni respaldado por Motorsport Games, Studio 397, el Automobile Club de l'Ouest (ACO) ni el FIA WEC. «Le Mans Ultimate» y «Le Mans» son marcas de sus respectivos titulares y se citan solo para describir compatibilidad.
