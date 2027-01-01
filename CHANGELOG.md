# Historial de cambios

## Sin publicar

- Nueva apariencia Glass, por defecto: grafito satinado, paneles de cristal oscuro, tipografía Encode Sans y un acento de marca que se elige en Vista (rojo, marfil o cobre). El cristal se calcula una vez por tamaño de ventana, sin desenfoque en vivo.
- Barra lateral flotante de cristal, por grupos, con icono y nombre, que se puede plegar. Pestañas, botones y menús comparten el mismo acabado.
- Inicio pasa a ser el centro de operaciones: evolución de tus sesiones en cada circuito y coche, mejor vuelta, mediana y regularidad, vueltas de la sesión, dónde se va el tiempo sobre el mapa cenital, siguiente paso, ensayos y objetivos pendientes y últimas sesiones. Solo usa vueltas verificadas, y una grabación que no está en el catálogo no se mezcla con el historial.
- Los mapas de Inicio mantienen siempre la misma orientación y el trazado tiene más contraste. En pantallas ultrapanorámicas los paneles se reparten el ancho.
- Telemetría compara dos vueltas sobre los mismos metros de pista: diferencia acumulada, velocidad, freno, acelerador, dirección, marcha y revoluciones, con cursor, zoom y zona compartidos. Una lista ordena los tramos donde se gana o se pierde tiempo y da sus cifras. La vuelta comparada puede ser de otra grabación del mismo circuito y coche. El botón de Inicio abre el tramo que recomienda.
- Circuito es un mapa cenital con capas de velocidad, diferencia, frenada, acelerador y velocidad mínima. Elegir una zona en el mapa la elige en las gráficas, y al revés.
- Varias grabaciones, nueva pestaña de Telemetría: reúne las vueltas de todas las sesiones de un circuito y coche, con su procedencia, y compara mejor vuelta, mediana, regularidad y consumo. Se ordena y se filtra, avisa de lo que cambió entre sesiones (tipo, clima y reglaje) y abre dos vueltas elegidas en Trazas. Usa el catálogo: solo lee las dos grabaciones que comparas.
- Ingeniero pasa a ser una estación de trabajo en una sola página: situación del coche, conversación y ensayo. Basta con contar qué se nota; pregunta solo lo que falta y toma del contexto la Base y la grabación abierta cuando son compatibles.
- El Ingeniero distingue problemas activos, por comprobar, resueltos y descartados. Entiende «ya no subvira» y pregunta antes de retirar nada. Una pregunta no se anota como sensación.
- Cada afirmación del Ingeniero lleva su marca: medido, calculado, sensación, hipótesis, efecto esperado, regla general o resultado validado. Los tramos que respaldan un dato se abren en Telemetría.
- El resultado y la decisión de un ensayo ya no aparecen elegidos de antemano en la estación. Las páginas anteriores del Ingeniero siguen en Herramientas.
- Los canales de Telemetría se marcan en una fila sobre las gráficas, también en Circuito, que recuerda su propia elección.
- Vista empieza con Apariencia clara, que cambia al tema Día y vuelve al oscuro que usabas.
- Pulsar sobre un mapa o una gráfica ya no dibuja un recuadro azul. El recuadro aparece solo al usar el teclado.
- La vista anterior queda en la pestaña Por tiempo. Detalle, Stint y Comparar A/B no cambian.
- Canales visibles, paneles y tamaños de Telemetría se eligen y se recuerdan.
- El resto de secciones usa los colores y controles nuevos; su composición no ha cambiado todavía.
- La apariencia se elige en Vista. Los temas anteriores y su acento siguen disponibles en un submenú, y tu elección previa se conserva.
- Acabado visual unificado: un solo lienzo, dos niveles de panel, controles iguales en todas las páginas y todas las secciones a la vista en la barra lateral. El overlay comparte escala entre barras y gráfica, estrena volante y deja la marca DEMO fuera de la curva; dibujarlo cuesta menos que antes.
- Cambiar de tema actualiza también los paneles nativos, que conservaban los colores del tema anterior hasta reiniciar.
- Overlay de pedales y volante: ventana siempre visible sobre LMU, con gráfica, barras y volante. Tres acabados (Motorsport Premium por defecto), perfiles Ligero y Estándar, atajos globales y página propia de ajustes. Funciona en un proceso aparte, con prioridad reducida en Ligero. Muestra una demostración marcada como DEMO hasta que autorizas la lectura de LMU, en cada sesión y de solo lectura. El resto de LIVE sigue bloqueado.
- El Ingeniero responde sobre los datos del piloto: mejor vuelta, últimas carreras, consumo, diario, planes y grabaciones, en español e inglés. Cita la fuente, pregunta cuando hay varias opciones y enlaza con la página. Lee los archivos fuera del hilo de la interfaz y se puede cancelar.
- Memoria del piloto en `config/relmu_memory.json`, incluida en los respaldos.
- Geometría de trazado reutilizable por kilómetro y por curva.
- Reconoce más expresiones habituales sobre el comportamiento del coche.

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
