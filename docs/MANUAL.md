# Manual de usuario

## Instalar o actualizar

Comprueba que tu Windows x64 tenga el [Microsoft Visual C++ Redistributable v14 x64](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist/). Si falta, instálalo desde Microsoft antes de usar Stintoryx.

En [Releases](https://github.com/JYrz4/Stintoryx/releases), el instalador y el ZIP portátil de cada versión comparten un manifiesto SHA-256. En PowerShell, abre la carpeta de descargas y ejecuta `Get-FileHash -Algorithm SHA256 -LiteralPath .\NOMBRE-DEL-ARCHIVO`. Compara el valor con la línea del mismo nombre. Si difiere, descarga de nuevo desde el Release oficial.

Para actualizar con el instalador, cierra Stintoryx, guarda una copia desde **Ajustes** y ejecuta el nuevo instalador. Para el ZIP, extrae la versión nueva en otra carpeta. Por defecto, la instalación y la edición portátil comparten los datos de `%LOCALAPPDATA%\Stintoryx`. Las copias de seguridad se guardan aparte. Las evaluaciones se identifican como *Pre-release* en GitHub.

Stintoryx es software libre bajo AGPL-3.0-only y se ofrece sin garantía. El instalador muestra la licencia. El ZIP la incluye en `LICENSE.txt`, y `SOURCE.txt` indica el código fuente del paquete.

## Revisar una sesión

1. En **Telemetría**, abre una grabación DuckDB de LMU. Selecciona vuelta o tramo y canal. El cursor muestra el valor disponible y su referencia temporal.
2. Usa **Comparar A/B** para cruzar sesiones compatibles. Revisa el estado de alineación antes de interpretar diferencias. Una prueba corta puede aportar información parcial aunque carezca de vuelta oficial.
3. En **Ingeniero**, registra la sensación, el objetivo y las condiciones. Usa las propuestas para planificar el ensayo. Confirma tú qué reglaje se aplicó y qué cambió entre tandas.
4. En **Garaje**, abre un SVM para revisar parámetros y diferencias. En **Historial**, recupera grabaciones, reglajes vinculados y resultados XML. En **Entrenador**, selecciona una grabación y revisa las oportunidades de conducción.

En **Estrategia**, revisa las entradas de ritmo y consumo antes de usar las estimaciones de stints y paradas. Los resultados dependen de esos supuestos.

## Interfaz y soporte

Studio es el espacio predeterminado. Puedes iniciar la interfaz clásica con `Stintoryx.exe --classic-ui`. Desde **Ajustes** puedes revisar el monitor de rendimiento y gestionar las copias de seguridad.

Si una señal falta, comprueba la grabación y su referencia temporal. Si el visor 3D falla, comprueba que el equipo dispone de un controlador gráfico con OpenGL. Para resolver incidencias, consulta las [preguntas frecuentes](FAQ.md).
