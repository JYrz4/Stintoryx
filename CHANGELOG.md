# Historial de cambios

## 0.1.11 · Evaluación

- Cierra los hallazgos de SECURITY-AUDIT-01: SQL con nombres de tabla externos, borrado amplio del instalador, política XML por codificación y Expat. Regresiones en `tests/test_security_fix_01.py`.
- DuckDB: una única apertura para la recuperación, sin extensiones ni acceso externo, configuración bloqueada, un hilo, 512 MB y temporales acotados. Los temporales se separan por perfil.
- Resultados XML decodificados de forma estricta y entregados siempre como UTF-8. Límites sobre el archivo abierto y la estructura.
- Respaldos con referencias de trazado y biblioteca de juegos. Restauración limitada a archivos personales, con vuelta atrás ante un fallo.
- `nvidia-smi`, `powercfg`, `tasklist` y PowerShell se resuelven desde System32.
- Runtime Python 3.13.17, Expat 2.8.5, OpenSSL 3.5.9 y DuckDB 2.0.1. El programa no escribe bytecode en su carpeta.
- Identidad visual aprobada en Windows, Studio, clásica e instalador. [Transparencia sobre IA](AI-TRANSPARENCY.md).
- Stintoryx pasa a ser software libre bajo [AGPL-3.0-only](LICENSE). La licencia sustituye a las condiciones de uso anteriores en el código, el instalador, el ZIP y Ajustes. Los componentes de terceros conservan las suyas y la [marca](TRADEMARKS.md) tiene política propia.
- Los paquetes incluyen `SOURCE.txt` con la huella del código fuente del que proceden.

## 0.1.10 · Candidato no publicado

- Perfil de compilación pública con conversación determinista. Los prompts y el proveedor experimental quedan en el código de desarrollo privado.
- Licencia bilingüe de uso personal no comercial compartida por el instalador y el ZIP. Qt sigue sustituible y dispone de fuentes acompañantes.
- Conserva La Sarthe con atribución y datos derivados preparados para distribución separada. El runtime de Microsoft Visual C++ se obtiene de Microsoft.

## 0.1.9 · Evaluación

- El Ingeniero aplica rectificaciones explícitas de fase, banda de velocidad y eje declarado. Las correcciones ambiguas suspenden la lectura anterior hasta aclararlas.
- La conversación conserva la sensación corregida entre turnos y vincula el contexto a la identidad del reglaje.
- La memoria pide revalidar una experiencia al cambiar el objetivo de sesión y conserva el resultado histórico.
- El verificador respeta la negación de comparaciones y comprueba tipos y relaciones en afirmaciones estructuradas.

## 0.1.8 · Evaluación

- Lee eventos de compuesto de una o cuatro columnas y conserva sus cambios sin atribuir posiciones de rueda.
- Añade exploración bajo demanda de plataforma, suspensión, neumáticos, frenada, tracción y condiciones.
- Separa relojes registrados, tiempo reconstruido e índice de muestras. La comparación de rangos exige esquema y unidad compatibles.
- Incorpora condiciones acreditadas al contexto del Ingeniero. La fase, el significado físico de ABS y la identidad de las ruedas permanecen pendientes de validación.

## 0.1.7 · Evaluación

- Conserva candidatos de los bordes de una prueba corta y permite recuperarlos.
  El emparejamiento GPS resuelve la identidad antes de evaluar las diferencias de velocidad y entrada.
- Registra procedencia y calidad de canales y condiciones disponibles por maniobra.
- Presenta hipótesis de conducción, mecánica, aerodinámica y condiciones junto a pruebas que permiten contrastarlas.
- Enlaza la evidencia con Telemetría, Entrenador, Historial y el parámetro del Garaje.
- Refuerza la validación de borradores por canal, fase y contradicción.

## 0.1.6 · 2026-11-30 · Evaluación

- Retira código auxiliar sin consumidores, incluido el renderizador con el que el antiguo chat construía HTML.
- Incorpora lanzadores para preparar y verificar el entorno local, arrancar desde código y compilar.
- Mantiene la distribución estable independiente del empaquetado de evaluación. El ZIP y el instalador
  excluyen utilidades de desarrollo de Qt y conservan sus bibliotecas y avisos de licencia.

## 0.1.5 · 2026-11-30 · Evaluación

- Studio Signature estrena un centro de sesión con plano de referencia, una mesa para el Ingeniero y
  carriles de Telemetría con eje y cursor compartidos.
- El banco avanzado muestra la holgura y las diferencias de velocidad cuando están acreditadas por el motor.
  Las rutas del ciclo, los planes, las comprobaciones A/B/A, la conversación y la memoria siguen disponibles.
- Estrategia dibuja stints y paradas con los presupuestos y tiempos del motor. Garaje vincula reglajes y zona
  del coche con sus instrumentos. Entrenador e Historial reorganizan evolución, catálogo y detalles.
- Apex, Carbon, Endurance y Silverstone admiten acento, tamaño de texto, densidad y movimiento. Los espacios
  de trabajo conservan sus paneles y la distribución de señales. Studio integra el marco de Windows 11.
- Se corrige la plantilla del Ingeniero que resume un reglaje candidato con cambios.
- Consulta el [sistema visual de Studio Signature](docs/STUDIO_SIGNATURE.md).

## 0.1.4 · 2026-11-29 · Evaluación

- El Ingeniero analiza maniobras sin vuelta completa. Para comparar dos pasadas exige identidad, trazado y alineación GPS, e indica las condiciones que limitan la evidencia.
- El historial de sesiones conserva las condiciones disponibles, la versión declarada de LMU, los factores de confusión y la calidad de la evidencia. Los ensayos de otro contexto piden revalidación.
- Las recomendaciones explican interacciones, efectos secundarios y holgura acreditada. Distinguen los síntomas en curvas lentas y rápidas y mantienen las restricciones existentes.
- El perfil admite preferencias por clase, coche y circuito. La conversación admite objetivos temporales y retiene borradores que usen canales ausentes u omitan contradicciones activas.
- Consulta la [guía de evaluación del Ingeniero](docs/ENGINEER_INTELLIGENCE.md) para los flujos y límites de esta versión.

## 0.1.3 · 2026-11-29

- La sesión guiada organiza preparación, sensaciones, propuestas, pruebas y análisis A/B/A en espacios
  diferenciados. Los pasos se adaptan al ancho de la ventana y la conversación puede plegarse en Studio.
- Estrategia mantiene las entradas y el resultado visibles a la vez, con el cálculo siempre accesible;
  los planes guardados y su comparación A/B disponen de una sección propia. La separación de paneles se
  guarda en el espacio de trabajo de Studio.
- El Entrenador separa historial, sesión, oportunidades y objetivos, adapta su distribución a ventanas
  estrechas y permite abrir la grabación seleccionada en Historial, además de Telemetría y el Ingeniero.
- Studio adapta el ancho de los paneles heredados y los campos de texto a su espacio de trabajo. El ajuste
  diferido del garaje se cancela al destruir la vista.

- Separación de la documentación de uso, desarrollo, compilación y publicación privada.
- Los avisos de privacidad describen el ping ICMP, los resúmenes locales de rendimiento y la IA opcional.
- La compilación genera la caché de geometría 3D a partir de los recursos del repositorio. Los paquetes omiten
  el bytecode generado por Python.
- El verificador admite los manifiestos antiguos con el ZIP en primer lugar.

## 0.1.2 · 2026-11-29

- Reorganización de los motores y las interfaces bajo `src/stintoryx`. Compatibilidad con los perfiles y
  formatos existentes, y con las invocaciones anteriores de workers.
- Construcción y promoción verificadas del instalador y el ZIP con SHA-256 en `Releases/Latest`.
  Las versiones anteriores se conservan en `Releases/Archive`.

## 0.1.1 · 2026-11-29

- Incorporación de Studio como interfaz predeterminada. La interfaz clásica sigue disponible con `--classic-ui`.
- Espacios de trabajo, densidad y paneles configurables sobre los motores existentes.

## 0.1.0 · 2026-11-28

- Primera distribución independiente para Windows, con instalador y ZIP portátil.
- Ingeniería, telemetría, garaje, historial, estrategia y rendimiento del PC.
