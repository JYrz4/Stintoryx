<img src="assets/stintoryx.png" width="72" alt="Logotipo de Stintoryx">

# Stintoryx

**Ingeniería de carrera para Le Mans Ultimate**

Revisa lo que ocurrió en pista, compara pruebas y prepara el siguiente stint. Stintoryx es una aplicación independiente de Windows, gratuita y de código cerrado.

[Descargas para Windows](https://github.com/JYrz4/Stintoryx/releases) · [Primeros pasos](MANUAL.md) · [Preguntas frecuentes](FAQ.md) · [Historial](CHANGELOG.md)

**0.1.10 · Evaluación.** Primera versión preparada para distribución pública. Las descargas aparecerán en Releases cuando se autorice su publicación.

![Studio Signature mostrando velocidad, freno, acelerador e inspector sobre datos sintéticos](assets/studio-telemetria-demo.png)

*Studio Signature con una grabación sintética.*

| Herramienta | Qué puedes hacer |
| --- | --- |
| Telemetría e Historial | Inspeccionar señales, vueltas y stints. Recuperar grabaciones y abrir resultados XML. |
| Ingeniero y Garaje | Revisar reglajes SVM, registrar sensaciones, evaluar pruebas A/B/A y consultar la memoria de cambios. |
| Estrategia | Planificar consumo, stints, paradas y escenarios. |
| Entrenador | Revisar sesiones y plantear ejercicios sobre oportunidades de conducción. |

La interpretación depende de los canales y de la comparabilidad de las grabaciones. El Ingeniero funciona con reglas y datos locales. LIVE y voz están desactivados. La evaluación técnica no incluye una sesión de conducción real.

## Requisitos

- Windows 10 1809 o posterior, o Windows 11, en un equipo x64.
- El visor 3D depende de la compatibilidad OpenGL del equipo.
- Los paquetes incluyen el entorno de Python. Windows necesita el [Microsoft Visual C++ Redistributable v14 x64](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist/).
- Para analizar una sesión, necesitas archivos compatibles de LMU. Puedes abrirlos con el juego cerrado.

## Instalación

1. En Releases elige el instalador de la versión disponible y coteja su SHA-256 con el manifiesto. Si prefieres el ZIP, extráelo completo en una carpeta propia.
2. Abre Stintoryx. En el paquete portátil, ejecuta `Stintoryx.exe`.
3. Abre una grabación en **Telemetría** o localiza tu instalación de LMU en **Ajustes**. Consulta el [manual](MANUAL.md) antes de actualizar o cambiar de equipo.

[Licencia](LICENSE.md) · [Privacidad](PRIVACY.md) · [Avisos de terceros](THIRD_PARTY_NOTICES.md) · [Fuentes y sustitución de Qt](QT-SOURCES.md)

Stintoryx es independiente y carece de afiliación oficial con Le Mans Ultimate.
