# Avisos de terceros / Third-party notices

Los componentes de terceros y los conjuntos de datos geográficos conservan sus propias licencias independientes y **no** se relicencian bajo `AGPL-3.0-only`. Los textos completos de las licencias incluidas para el empaquetado de Windows se encuentran en `packaging/licenses/` (y en `licenses/` junto a `Stintoryx.exe` en los paquetes compilados).

## Bibliotecas y herramientas

| Componente | Versión | Licencia independiente | Notas y ubicación del aviso |
| --- | --- | --- | --- |
| Qt (Core, GUI, Widgets, OpenGL, OpenGL Widgets, SVG; plugins de plataforma, estilo, SVG e ICO) | 6.11.2 | **LGPL-3.0** | © The Qt Company Ltd. y colaboradores. En los paquetes compilados se distribuye sin modificar, separado en `PySide6/` y sustituible en tiempo de ejecución. Consulta [QT-SOURCES.md](QT-SOURCES.md) (en los paquetes, `licenses/Qt-SOURCE-and-replacement.txt`), `packaging/licenses/Qt-LGPL-3.0.txt`, `packaging/licenses/Qt-GPL-3.0.txt` y `packaging/licenses/Qt-third-party-notices.txt`. |
| Qt for Python (PySide6, Shiboken6) | 6.11.2 | **LGPL-3.0** | Archivos originales del wheel en `PySide6/` y `shiboken6/`, sustituibles por el usuario. |
| CPython (compilación `python-build-standalone 20261021`), OpenSSL 3.5.9, Expat 2.8.5, libffi, libmpdec, zlib y otros | 3.13.17 | **PSF-2.0** y licencias incorporadas (MIT, BSD, Apache-2.0, zlib) | Avisos literales en `packaging/licenses/python-PSF.txt` y `packaging/licenses/python-incorporated.txt`. |
| DuckDB | 2.0.1 | **MIT** | Lectura de grabaciones de telemetría. Texto en `packaging/licenses/duckdb-MIT.txt`. |
| psutil | 7.2.2 | **BSD-3-Clause** | Métricas de procesos y sistema. Texto en `packaging/licenses/psutil-BSD-3-Clause.txt`. |
| Nuitka (biblioteca de ejecución) | 4.4 | **AGPL-3.0** con *Nuitka Runtime Library Exception 1.0* | Herramienta de compilación y runtime. Texto en `packaging/licenses/nuitka-runtime-library-exception.txt`. |
| Inno Setup | 6.7.4 | **Inno Setup License** | Empaquetador del instalador de Windows; cargador sin modificar. [jrsoftware.org](https://jrsoftware.org/). |
| Encode Sans (tipografía variable, ejes `wdth` y `wght`) | Google Fonts, fuente `6407de8` | **SIL OFL 1.1** | © 2020 The Encode Project Authors, con nombre de fuente reservado «Encode Sans». Archivo `assets/ui/EncodeSans.ttf` sin modificar, SHA-256 `7735320abb63a1022d086c938872dae32754db733ecd4dcd402f2a445cbeb43f`. Se carga solo dentro de Stintoryx y no se instala en Windows. Texto en `packaging/licenses/EncodeSans-OFL-1.1.txt`. Una versión modificada debe cambiar de nombre. |
| pytest / ordered-set / zstandard | 9.1.1 / 4.1.0 / 0.25.0 | MIT / MIT / BSD-3-Clause | Solo desarrollo y compilación (`requirements-dev.txt`). No se distribuyen en la aplicación compilada. |
| Microsoft Visual C++ Redistributable x64 | v14 | Términos de Microsoft | **Prerrequisito externo**, descargable desde Microsoft. Sus DLL no se redistribuyen en los paquetes públicos de Stintoryx. |

## Datos geográficos — Circuit de la Sarthe

El modelo 2D/3D de Circuit de la Sarthe (`data/tracks/sarthe_v1_1`, `assets/tracks/circuit_de_la_sarthe/corners.json`) conserva las licencias independientes de sus fuentes públicas:

- **IGN**: «Contient des données IGN (BD ORTHO, LiDAR HD, BD TOPO) — Licence Ouverte Etalab 2.0». Ortofoto de Sarthe de julio de 2025, LiDAR HD de enero de 2024 (edición diciembre de 2024) y consultas BD TOPO de noviembre de 2026. [Licencias francesas](https://www.data.gouv.fr/pages/legal/licences).
- **OpenStreetMap**: «© OpenStreetMap contributors, ODbL 1.0». Datos consultados en noviembre de 2026 para guías de trazado y boxes, referencias de barreras y marcadores. [Copyright OSM](https://www.openstreetmap.org/copyright) · [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/).
- **Base derivada (ODbL 1.0 §4.4 / §4.6)**: La Release acompaña la aplicación con [`Sarthe-Data-1.1.zip`](https://github.com/JYrz4/Stintoryx/releases) (GeoPackage derivado, selección OSM e insumos de la malla) bajo ODbL 1.0, manteniendo la atribución Etalab 2.0 de IGN.
- Detalles de procedencia y fechas: [`assets/tracks/circuit_de_la_sarthe/sources.md`](assets/tracks/circuit_de_la_sarthe/sources.md).

## Identidad visual y recursos propios

- Los glifos `assets/ui/check.svg` y `assets/ui/chevron_down.svg` son polilíneas geométricas de tres puntos creadas para Stintoryx el 6 de diciembre de 2026.
- El logotipo y las insignias derivadas se rigen por [TRADEMARKS.md](TRADEMARKS.md) y su origen está documentado en [AI-TRANSPARENCY.md](AI-TRANSPARENCY.md).
- No se incluyen modelos 3D de coches, archivos ni activos de Le Mans Ultimate ni de ningún otro juego. Los coches se dibujan con siluetas genéricas generadas procedimentalmente.

## Independencia respecto a terceros

Stintoryx no está afiliado, patrocinado ni respaldado por Motorsport Games, Studio 397, el Automobile Club de l'Ouest (ACO) ni el FIA WEC. «Le Mans Ultimate» y «Le Mans» son marcas de sus respectivos titulares y se citan únicamente para indicar compatibilidad.
