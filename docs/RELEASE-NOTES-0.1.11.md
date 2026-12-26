# Stintoryx 0.1.11 · Evaluación

Primera versión pública de Stintoryx para Windows x64. Es software libre bajo [AGPL-3.0-only](https://github.com/JYrz4/Stintoryx/blob/v0.1.11/LICENSE), gratuito y sin garantía.

- Studio Signature e interfaz clásica. Telemetría, Historial, Garaje, Estrategia y Entrenador.
- Ingeniero de carrera local con memoria contextual y comparación de pruebas cortas. El acceso a canales y la comparabilidad dependen de la grabación. LIVE y voz están desactivados.
- Visualización de Circuit de la Sarthe en 2D y 3D. Contient des données IGN (BD ORTHO, LiDAR HD, BD TOPO), Licence Ouverte Etalab 2.0. [© OpenStreetMap contributors](https://www.openstreetmap.org/copyright), ODbL 1.0. La base derivada se ofrece en `Sarthe-Data-1.1.zip`.

## Novedades de seguridad

- Las grabaciones, resultados y respaldos se tratan como archivos no fiables: consultas con nombres literales, acceso externo cerrado y límites de recursos.
- El instalador solo retira archivos propios y rechaza carpetas con contenido ajeno.
- Runtime actualizado (Python 3.13.17 con Expat 2.8.5, OpenSSL 3.5.9, DuckDB 2.0.1).
- La copia de seguridad incluye las referencias de trazado y la biblioteca de juegos.
- Nueva identidad visual y [transparencia sobre IA](https://github.com/JYrz4/Stintoryx/blob/v0.1.11/AI-TRANSPARENCY.md).

Los binarios no llevan firma Authenticode: Windows puede mostrar un aviso de editor desconocido. Verifica los SHA-256.

## Descargas y requisitos

- `Stintoryx-Setup-0.1.11.exe` o `Stintoryx-0.1.11.zip`. Verifica tu descarga con `SHA256SUMS-0.1.11.txt`.
- Código fuente: `Stintoryx-Source-0.1.11.zip`, el árbol exacto del que se compilaron los paquetes. `SOURCE.txt`, dentro de cada paquete, indica su huella.
- `Qt-Sources-6.11.2.zip` y `Sarthe-Data-1.1.zip` se ofrecen desde la misma Release. Comprueba sus hashes con `SHA256SUMS-SOURCES.txt`.
- Necesitas el [Microsoft Visual C++ Redistributable v14 x64](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist/). Consulta el [manual](https://github.com/JYrz4/Stintoryx/blob/v0.1.11/docs/MANUAL.md) antes de actualizar y guarda una copia del perfil desde Ajustes.

La validación técnica utiliza grabaciones sintéticas. La evaluación en conducción real queda pendiente.
