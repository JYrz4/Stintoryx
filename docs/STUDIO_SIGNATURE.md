# Studio Signature

## Dirección elegida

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

Las capturas usan el producto, un perfil aislado y fixtures sintéticos rotulados DEMO.
El informe de rendimiento registra tiempos observados de la ventana real y del gráfico
principal, en la resolución y escala que constan en el JSON. La calibración de una
grabación real en un circuito y el comportamiento en otro equipo dependen de su fuente
y de sus recursos 3D.
