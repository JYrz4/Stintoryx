# Privacidad

Stintoryx analiza grabaciones localmente. La aplicación no requiere cuenta y carece de anuncios, telemetría de uso y comprobación automática de actualizaciones.

- Lee grabaciones DuckDB, reglajes SVM y resultados XML sin modificarlos.
- El perfil, preferencias, memoria y registros se guardan por defecto en `%LOCALAPPDATA%\Stintoryx`. Las copias de seguridad se guardan aparte. Algunos registros y catálogos pueden contener rutas locales. Desde **Ajustes** puedes localizar y copiar estos datos.
- El monitor de rendimiento, activado por defecto, guarda un resumen local por sesión. Puede incluir métricas del equipo y nombres de hasta cinco procesos de fondo. Si detecta una conexión IPv4 de LMU, puede enviar un ping ICMP cada 30 segundos para estimar latencia. No envía grabaciones ni datos del piloto. El resumen guarda latencia y pérdida sin conservar la IP de destino. Puedes desactivar el monitor en **Ajustes**.
- Si un paquete ofrece conversación opcional, viene desactivada. Al configurarla expresamente, envía el mensaje y el contexto de consulta a Ollama en el mismo equipo. LIVE y voz permanecen desactivados.

GitHub gestiona la descarga y las incidencias de acuerdo con su propia política. Un reporte podría ser visible para otras personas. No compartas grabaciones, perfiles, trazas completas, rutas personales, credenciales ni detalles identificables. [Política de privacidad de GitHub](https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement).
