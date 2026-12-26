# Qt 6.11.2 source and library replacement / Fuentes y sustitución

The Stintoryx 0.1.11 binary release offers **Qt-Sources-6.11.2.zip** from the same GitHub Release as the installer and portable ZIP, at no charge. That companion download contains the source archives for Qt Base, Qt SVG, Qt Image Formats and PySide Setup (PySide6 and Shiboken6), with upstream SHA-256 values. Packaged builds also contain the LGPLv3 and GPLv3 texts and Qt attribution notices in `licenses/`.

When running from source, you install `PySide6==6.11.2` directly from PyPI or your own compatible build.

Close Stintoryx before replacing Qt libraries in a binary build. Back up the program folder or unpack a separate portable copy. In that copy replace the compatible libraries, Python bindings and plugins under `PySide6/` and `shiboken6/` with the corresponding files from your interface-compatible Windows x64 build. Replace related libraries and plugins together when required by their ABI. Start Stintoryx from that folder. The application loads those files dynamically at runtime under LGPL-3.0, and the project license preserves your right to modify them and debug those modifications. The Microsoft Visual C++ runtime is a separate system prerequisite.

## Español

La Release binaria de Stintoryx 0.1.11 ofrece **Qt-Sources-6.11.2.zip** junto al instalador y el ZIP portátil, sin coste, con los archivos fuente de Qt Base, Qt SVG, Qt Image Formats y PySide Setup (PySide6 y Shiboken6) y sus SHA-256 oficiales. Los paquetes compilados incluyen los textos LGPLv3, GPLv3 y los avisos de Qt en `licenses/`.

Al ejecutar desde el código fuente, `PySide6==6.11.2` se instala directamente desde PyPI o desde tu propia compilación compatible.

Para sustituir las bibliotecas Qt en un binario compilado, cierra Stintoryx, haz una copia de la carpeta (o usa el ZIP portátil) y reemplaza las bibliotecas, enlaces Python y plugins de `PySide6/` y `shiboken6/` por los de tu compilación compatible Windows x64. Arranca Stintoryx desde esa carpeta. Las bibliotecas se cargan dinámicamente bajo LGPL-3.0. El runtime de Microsoft Visual C++ es un requisito de sistema independiente.

[Releases de Stintoryx](https://github.com/JYrz4/Stintoryx/releases) · [Qt 6.11.2](https://download.qt.io/archive/qt/6.11/6.11.2/submodules/) · [PySide Setup 6.11.2](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.11.2-src/).
