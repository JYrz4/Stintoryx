# Studio Signature

## Glass en la rama de desarrollo

Glass es la apariencia oscura predeterminada de Studio. En **Vista > Color de marca** se elige
el acento de Glass. **Vista > Apariencia clara** alterna entre Día y la última apariencia oscura.
Noche y Día conservan las paletas de Relieve. Los cuatro temas previos siguen en **Vista > Temas anteriores**.
`appearance` guarda la apariencia y `theme` y `accent` conservan las preferencias anteriores.
La implementación está en `src/stintoryx/ui/studio/glass.py` y `skin.py`.

- **Inicio.** Reúne la evolución por circuito y coche, las vueltas de la sesión, el mapa y los ensayos pendientes.
- **Tipografía.** Encode Sans variable (OFL 1.1), con Bahnschrift como alternativa.

- **Telemetría y Circuito.** `analysis.py` reúne una sola selección (referencia, comparada, zona y cursor)
  para trazas (`lanes.py`), mapa (`circuit.py`) y listas. `laps.py` pone las dos vueltas en el eje de
  distancia; los números salen de `compare_laps` y de la comparación por tramos ya existentes.
  `others.py` elige una vuelta de otra grabación con el contrato de Comparar A/B. `versus` (azul) es
  siempre la vuelta comparada. Entre tiempos oficiales y curva manda el oficial, y la diferencia se avisa.
  `many.py` reúne varias grabaciones con el catálogo y las cifras del entrenador, y separa lo que se puede
  alinear de lo que sería una prueba controlada. El recuadro de foco solo aparece con el teclado (`KeyFocus`).

- **Ingeniero:** `engineer.py` reúne situación, conversación y ensayo en una página, sobre los paneles del motor, que no cambia.
  `talk.py` es la conversación y `evidence.py` la marca de cada tipo de afirmación: forma, palabra y color. El ámbar queda
  para lo no demostrado y el verde de validado exige una medida atribuible. Las páginas de detalle siguen en Herramientas.

Adaptadas en composición: navegación, cabecera, Inicio, Telemetría, Circuito e Ingeniero. Las demás secciones heredan color, tipografía
y controles; su composición está pendiente de aprobación.

Lo que sigue describe los temas anteriores y la distribución de esas secciones.

## Antecedentes de los temas anteriores

Apex Signature fija el contraste y la lectura: crono tabular, cabecera de instrumento,
acento lima y superficies grafito con cantos finos. Engineering Pro aporta la distribución
configurable, la alineación de señales y las vistas auxiliares. Motorsport Atelier aporta
la profundidad bajo el plano de circuito y el tratamiento de los materiales. Se conservan
las nueve exploraciones de Inicio, Ingeniero y Telemetría bajo
`Releases/Capturas/Studio-Signature`. Se realizaron con el producto y su lector de pruebas.

La composición se decide por tarea. Inicio abre con el crono y el plano. El Ingeniero se lee
como un ciclo, con la holgura acreditada y los deltas de maniobra en los puntos donde se toman
decisiones. Telemetría alinea los carriles y reserva el inspector para el cursor y sus canales.
Garaje mantiene el esquema ligado a la selección del SVM y enlaza los instrumentos del coche y
el visor 3D actual. Estrategia añade una línea comparativa en vueltas equivalentes o en tiempo
si el motor ha simulado el plan. Entrenador enfatiza sus curvas de evolución y la sesión
seleccionada. Historial mantiene catálogo y detalle juntos en amplio, y los apila en compacto.

La geometría de referencia de La Sarthe proviene del recurso de la aplicación. Se muestra
cuando no hay sesión o la identidad del circuito coincide y falta la trayectoria. Su
rotulación distingue el recurso estático de la trayectoria y su cursor sincronizado.
Las recomendaciones y evidencias provienen de los servicios actuales. Las visualizaciones
ocultan el rango o el delta si el motor no lo acredita.

## Sistema visual

| Tema | Material y contraste |
| --- | --- |
| Apex | Grafito ligeramente cálido, lima y superficies satinadas. |
| Carbon | Grafito neutro, borde más recto y rojo claro. |
| Endurance | Azules con mayor contraste entre capas para trabajo nocturno. |
| Silverstone | Superficies claras de papel, paneles neutros y verde oscuro. |

La paleta mantiene roles semánticos de éxito, aviso, error e información en oscuros y claro.
El acento puede seguir al tema o elegirse en el menú Vista. El tamaño de texto, la densidad,
las transiciones, el rail y los paneles tienen controles accesibles. Las preferencias de
Studio se conservan en el perfil, con densidad, paneles y carriles por espacio de trabajo.
La disposición del analizador permite carriles alineados o gráficos auxiliares en paralelo.

La barra de título utiliza los atributos DWM de Windows 11. Conserva marco, arrastre, menú
de sistema y botones de ventana nativos. Otros sistemas usan la barra original del sistema.
[Microsoft Learn · DWMWINDOWATTRIBUTE](https://learn.microsoft.com/en-us/windows/win32/api/dwmapi/ne-dwmapi-dwmwindowattribute)

## Capturas reproducibles

Desde la raíz, con PySide6 y DuckDB del entorno virtual:

    .venv/Scripts/python.exe -B scripts/capture_studio.py studies
    .venv/Scripts/python.exe -B scripts/capture_studio.py studio
    .venv/Scripts/python.exe -B scripts/capture_studio.py home
    .venv/Scripts/python.exe -B scripts/capture_studio.py telemetry

Las capturas usan el producto, un perfil aislado y fixtures sintéticos rotulados DEMO.
El informe de rendimiento registra tiempos observados de la ventana real y del gráfico
principal, en la resolución y escala que constan en el JSON. La calibración de una
grabación real en un circuito y el comportamiento en otro equipo dependen de su fuente
y de sus recursos 3D.
