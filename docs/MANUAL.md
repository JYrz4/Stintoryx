# Manual de usuario

Este manual describe el desarrollo de `dev/update`. Para probarlo, [ejecuta el código fuente](../README.md#ejecutar-desde-el-código-fuente). Las descargas de 0.1.11 no incluyen los cambios de esta rama.

## Instalar o actualizar la versión publicada

Comprueba que tu Windows x64 tenga el [Microsoft Visual C++ Redistributable v14 x64](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist/). Si falta, instálalo desde Microsoft antes de usar Stintoryx.

En [Releases](https://github.com/JYrz4/Stintoryx/releases), el instalador y el ZIP portátil de cada versión comparten un manifiesto SHA-256. En PowerShell, abre la carpeta de descargas y ejecuta `Get-FileHash -Algorithm SHA256 -LiteralPath .\NOMBRE-DEL-ARCHIVO`. Compara el valor con la línea del mismo nombre. Si difiere, descarga de nuevo desde el Release oficial.

Para actualizar con el instalador, cierra Stintoryx, guarda una copia desde **Ajustes** y ejecuta el nuevo instalador. Para el ZIP, extrae la versión nueva en otra carpeta. Por defecto, la instalación y la edición portátil comparten los datos de `%LOCALAPPDATA%\Stintoryx`. Las copias de seguridad se guardan aparte. Las evaluaciones se identifican como *Pre-release* en GitHub.

Stintoryx es software libre bajo AGPL-3.0-only y se ofrece sin garantía. El instalador muestra la licencia. El ZIP la incluye en `LICENSE.txt`, y `SOURCE.txt` indica el código fuente del paquete.

## Revisar una sesión

1. En **Telemetría**, abre una grabación DuckDB de LMU. **Trazas** pone la mejor vuelta y la siguiente sobre los mismos metros de pista. Cambia cualquiera de las dos arriba; **Otra grabación…** trae una vuelta del mismo circuito y coche. Blanco es la referencia y azul la comparada.
   - Pulsa un tramo de **Dónde se gana o se pierde** para acercarlo y ver sus cifras. Arrastra sobre una gráfica para elegir tu propia zona. La rueda acerca, y con Mayús desplaza. **Vuelta entera** lo muestra todo otra vez.
   - **Circuito** muestra la misma zona sobre el mapa. El ancho de la pista es un dibujo: la grabación no mide sus límites.
   - Marca o desmarca los **Canales** en la fila que hay sobre las gráficas. **Paneles** elige qué bloques se ven. Arrastra los bordes para repartir el espacio.
   - La diferencia metro a metro se calcula con la distancia que LMU registra cada décima de segundo. Su final puede apartarse algo de los tiempos oficiales, y la pantalla lo avisa.
   - Si la grabación no permite comparar por distancia, **Por tiempo** muestra sus canales sobre el reloj.
   - **Varias grabaciones** reúne las vueltas de todas tus sesiones de un circuito y coche. Marca las grabaciones, filtra por tipo de sesión y ordena pulsando una cabecera. Pulsa dos vueltas (la primera es la referencia) y **Comparar en Telemetría**. La misma letra en **Reglaje** es el mismo reglaje registrado; el asterisco avisa de que cambió durante la sesión. Una diferencia de tiempo no demuestra por sí sola el efecto de un reglaje.
2. Usa **Comparar A/B** para cruzar sesiones compatibles. Revisa el estado de alineación antes de interpretar diferencias. Una prueba corta puede aportar información parcial aunque carezca de vuelta oficial.
3. En **Ingeniero**, cuenta qué hace el coche con tus palabras. No hace falta rellenar nada antes. Si falta un dato, como la fase de la curva, te lo pregunta.
   - **Problemas** separa lo activo, lo que queda por comprobar, lo resuelto y lo descartado. Si algo ya no ocurre, dilo o pulsa **Ya no ocurre**. **Corregir lo que dije** abre tu descripción completa.
   - Con tu reglaje **Base** elegido propone ajustes. Usa la grabación abierta si es de ese coche y circuito, y sus botones llevan al tramo que respalda cada dato.
   - Cada frase lleva su marca: medido, calculado, sensación, hipótesis, efecto esperado o resultado validado. Solo una medida atribuible al cambio cuenta como validada.
   - **Preparar ensayo** guarda el plan. Aplica tú el cambio en LMU, conduce A, B y A2, y guarda cómo fue y qué harás. Para comparar las tandas hay que leer antes el historial en Entrenador.
   - **Memoria** muestra los ensayos, lo aprendido y lo que recuerda de ti, que puedes corregir u olvidar.
   - El Ingeniero público usa reglas y cálculos locales. La integración experimental con Ollama queda fuera de esta rama pública. Falta validar el Ingeniero con un modelo local real y con un ensayo A/B/A conducido.
   - **Herramientas** abre la sesión guiada, el diagnóstico, el diario y las demás páginas de detalle.
4. En **Garaje**, abre un SVM para revisar parámetros y diferencias. En **Historial**, recupera grabaciones, reglajes vinculados y resultados XML. En **Entrenador**, selecciona una grabación y revisa las oportunidades de conducción.

En **Estrategia**, revisa las entradas de ritmo y consumo antes de usar las estimaciones de stints y paradas. Los resultados dependen de esos supuestos.

## Overlay de pedales y volante

1. Pon LMU en ventana sin bordes. En pantalla completa exclusiva el overlay puede quedar oculto.
2. En la barra lateral de Studio, abre **Overlay** y pulsa **Activar overlay**. Sin autorización de lectura verás una demostración marcada como DEMO.
3. Pulsa **Mover y redimensionar**, colócalo y pulsa **Bloquear para conducir**. Bloqueado no recibe clics ni quita el foco. El atajo predeterminado para cambiar de modo es `Ctrl+Alt+E`.
4. Para ver tus pedales marca **Autorizo leer los pedales y el volante de LMU en esta sesión**. Hay que marcarlo cada vez que abres Stintoryx.

Por defecto, `Ctrl+Alt+O` lo muestra u oculta. Puedes cambiar ambos atajos en **Overlay**. Oculto no captura ni dibuja. La gráfica se corta cuando se pierde la señal y el historial atenuado no es la entrada actual. El volante dibujado indica la posición relativa, no los grados reales. Si una actualización de LMU cambia su SDK, el overlay deja de leer hasta que se compruebe la nueva versión.

## Interfaz y soporte

Studio es el espacio predeterminado. **Vista > Apariencia clara** cambia al tema claro y vuelve al oscuro. Puedes iniciar la interfaz clásica con `Stintoryx.exe --classic-ui`. Desde **Configuración** puedes revisar el monitor de rendimiento y gestionar las copias de seguridad.

Si una señal falta, comprueba la grabación y su referencia temporal. Si el visor 3D falla, comprueba que el equipo dispone de un controlador gráfico con OpenGL. Para resolver incidencias, consulta las [preguntas frecuentes](FAQ.md).
