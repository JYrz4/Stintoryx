# Desarrollo de Stintoryx

## Requisitos

| Uso | Requisitos |
| --- | --- |
| Instalador y ZIP | Windows 10 1809 o posterior x64, o Windows 11 x64. Los paquetes incluyen el intérprete de Python y las bibliotecas de ejecución. |
| Código fuente | Windows x64 y [Python 3.13 x64](https://www.python.org/downloads/release/python-31317/), con `venv` y `pip`. Git es necesario si vas a clonar o trabajar con ramas. |
| Pruebas y desarrollo | Las dependencias de ejecución y pytest, instalados en `.venv`. `requirements-dev.txt` añade asimismo las herramientas de empaquetado Python para el flujo de desarrollo. |
| Compilación | Nuitka y herramientas C++ de Visual Studio, con MSVC x64 y Windows SDK. Inno Setup 6.7.4 para el instalador. Consulta [Compilar los paquetes](#compilar-los-paquetes). |

Python 3.13.17 x64 es la versión usada en la comprobación del entorno. `requirements.txt` fija
PySide6 para la interfaz, DuckDB para las grabaciones y psutil para la detección de procesos.
`requirements-dev.txt` añade pytest, Nuitka, ordered-set y zstandard. `pyproject.toml`
configura pytest y la ruta de importación; las versiones se mantienen en los archivos de requisitos.

El soporte declarado para Windows coincide con la [matriz de Qt 6.11](https://doc.qt.io/qt-6.11/supported-platforms.html#windows).
El visor 3D necesita un controlador gráfico con soporte OpenGL. El espacio que ocupan los archivos
de LMU, las grabaciones y una compilación de Nuitka depende de cada instalación. No se han verificado
mínimos de CPU, RAM o GPU. LMU solo es necesario para generar grabaciones y reglajes propios o
detectar su instalación. Para analizar una copia admitida puedes usar el selector de archivos.
LIVE y voz permanecen desactivados. El [Ingeniero](ENGINEER_INTELLIGENCE.md) funciona con reglas locales.

## Instalación y actualización

1. Instala Python de 64 bits desde la distribución oficial. Descomprime la copia completa o clona
   el repositorio.
2. Ejecuta `Preparar-Entorno.cmd`. Crea o reutiliza `.venv`, instala las versiones fijadas y ejecuta
   `pip check`. El entorno y las dependencias quedan dentro de la copia.
3. Ejecuta `Abrir-Stintoryx.cmd`. Añade `--classic-ui` en una consola para usar la otra interfaz.

Cuando actualices el código, vuelve a ejecutar el mismo preparador para aplicar los requisitos de la
revisión nueva. Usa `Preparar-Desarrollo.cmd` si también vas a ejecutar pruebas o compilar.
Los preparadores conservan las preferencias y no descargan modelos.

```powershell
.\Preparar-Entorno.cmd
.\.venv\Scripts\python.exe run_stintoryx.py --version
.\Abrir-Stintoryx.cmd --classic-ui
```

## Problemas habituales

- **Falta Python o Windows abre la Microsoft Store.** Usa el instalador x64 enlazado arriba.
  También puedes definir `STINTORYX_PYTHON` con la ruta absoluta de tu `python.exe` 3.13 x64.
- **La copia ha cambiado de ubicación o de Python base.** Renombra su carpeta `.venv` y vuelve
  a preparar el entorno. La carpeta del perfil sigue en `%LOCALAPPDATA%\Stintoryx`.
- **Pip no alcanza el índice.** Comprueba la red y el índice autorizado. Con una carpeta de ruedas
  compatibles puedes establecer `PIP_NO_INDEX=1` y `PIP_FIND_LINKS` con esa ruta y ejecutar el mismo preparador.
- **El arranque gráfico se cierra.** Ejecuta `.venv\Scripts\python.exe run_stintoryx.py` en una
  consola. Revisa el mensaje y el registro en `%LOCALAPPDATA%\Stintoryx\logs`.
- **No se indexan archivos de LMU.** Comprueba la ruta en Configuración y abre una copia cerrada de la
  grabación que quieras analizar. Los resultados y reglajes se abren en sus herramientas.
- **No encuentra C++ o Inno Setup.** Revisa los componentes del compilador y la variable
  `STINTORYX_ISCC` en [Compilar los paquetes](#compilar-los-paquetes).

## Pruebas y datos de trabajo

```powershell
.\Preparar-Desarrollo.cmd
$env:QT_QPA_PLATFORM = 'offscreen'
$env:PYTHONUTF8 = '1'
.\.venv\Scripts\python.exe -m pytest -q
Remove-Item Env:QT_QPA_PLATFORM
```

La suite incluye flujos con datos sintéticos. Algunas pruebas opcionales requieren grabaciones
locales y se omiten cuando faltan. Para abrir la aplicación durante las pruebas,
define `STINTORYX_HOME` con la ruta absoluta de una carpeta de prueba separada. Usa copias
autorizadas de LMU y conserva los originales.

## Compilar los paquetes

Necesitas [Visual Studio Build Tools](https://visualstudio.microsoft.com/downloads/#build-tools-for-visual-studio) con
C++ para escritorio, MSVC x64 y Windows SDK. Para el instalador, usa [Inno Setup](https://jrsoftware.org/isdl.php)
6.7.4, la versión validada. El compilador busca `ISCC.exe` en `%LOCALAPPDATA%\Programs\Inno Setup 6`. Si lo tienes en
otra ubicación, define `STINTORYX_ISCC` con su ruta absoluta. Nuitka puede descargar su herramienta de análisis de
DLL en la primera compilación.

```powershell
.\Preparar-Desarrollo.cmd
.\.venv\Scripts\python.exe packaging\build.py --public
```

El resultado queda en `build/<versión>-public/candidate/Evaluation/<versión>`: instalador, ZIP y manifiesto SHA-256.
`--no-installer` genera solo el ZIP y no necesita Inno Setup. `--compile-only` se detiene tras compilar.
Las bibliotecas de Qt se copian sin modificar desde los *wheels* oficiales y se cotejan byte a byte. El runtime de
Microsoft Visual C++ no se incluye: es un requisito del equipo.

Cada paquete lleva un `SOURCE.txt` con la huella SHA-256 del árbol de fuentes. Para comprobar que un paquete
procede de tu copia, compara ese valor con el que devuelve:

```powershell
.\.venv\Scripts\python.exe packaging\build.py --source-digest
```

Dos compilaciones del mismo código pueden diferir en marcas de tiempo del compilador. La huella identifica la fuente.
Si distribuyes una versión modificada, publica su código bajo AGPL-3.0-only, cambia `SOURCE_URL` en
`packaging/build.py` por tu dirección y sustituye la [marca](../TRADEMARKS.md).

## Ramas y versiones

- **`main`** conserva el código consolidado, incluida la evaluación verificada más reciente.
- **`dev/update`** reúne el código en desarrollo para evaluación. La exportación pública parte de
  `main` y excluye prototipos, datos de entrenamiento y el proveedor experimental de modelos.
  La versión interna del programa puede coincidir con la última entrega mientras se desarrolla la siguiente.
- **`feature/*`** y **`fix/*`** sirven para cambios que requieren aislamiento. Integra el trabajo
  revisado en la rama objetivo y prescinde de ramas exclusivas para pruebas, documentos o binarios.
- Las etiquetas `vX.Y.Z` identifican la revisión exacta de cada entrega. Conserva las etiquetas
  publicadas y el historial. La versión estable se decide en Releases y puede tener un commit anterior a `main`.

Antes de integrar cambios, consulta el estado de ramas, verifica las pruebas afectadas y conserva el
trabajo de otros colaboradores. [Arquitectura](ARCHITECTURE.md) · [Contribuir](../CONTRIBUTING.md)
