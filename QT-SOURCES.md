# Qt 6.11.2 source and library replacement / Fuentes y sustitución

The Stintoryx 0.1.10 release will offer **Qt-Sources-6.11.2.zip** from the same GitHub Release as the installer and portable ZIP, at no charge. That companion download contains the source archives for Qt Base, Qt SVG, Qt Image Formats and PySide Setup (PySide6 and Shiboken6), with upstream SHA-256 values. The package also contains the LGPLv3 and GPLv3 texts and Qt attribution notices.

Close Stintoryx before replacing its Qt libraries. Back up the program folder or unpack a separate portable copy. In that copy replace the compatible libraries, Python bindings and plugins under `PySide6/` and `shiboken6/` with the corresponding files from your interface-compatible Windows x64 build. Replace related libraries and plugins together when required by their ABI. Start Stintoryx from that folder. The application loads those files at runtime, and its licence permits debugging those changes. The Microsoft Visual C++ runtime is a separate system prerequisite.

La Release de Stintoryx 0.1.10 ofrecerá **Qt-Sources-6.11.2.zip** en el mismo sitio que el instalador y el ZIP portátil, sin coste. Incluye los archivos fuente de Qt Base, Qt SVG, Qt Image Formats y PySide Setup (PySide6 y Shiboken6), junto con los SHA-256 publicados por Qt. El paquete de aplicación incluye los textos de LGPLv3 y GPLv3 y los avisos correspondientes.

Cierra Stintoryx y haz una copia de la carpeta del programa, o extrae otra copia portátil. Sustituye en ella las bibliotecas, los enlaces Python y los plugins de `PySide6/` y `shiboken6/` por los archivos correspondientes de tu compilación compatible para Windows x64. Sustituye juntos los archivos que compartan ABI y arranca Stintoryx desde esa carpeta. Se cargan en tiempo de ejecución y la licencia permite depurar las modificaciones. El runtime de Microsoft Visual C++ es un requisito de sistema independiente.

[Releases de Stintoryx](https://github.com/JYrz4/Stintoryx/releases) · [Qt 6.11.2](https://download.qt.io/archive/qt/6.11/6.11.2/submodules/) · [PySide Setup 6.11.2](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.11.2-src/).
