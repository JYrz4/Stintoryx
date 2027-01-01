# Privacidad / Privacy

Stintoryx analiza grabaciones localmente. La aplicación no requiere cuenta y carece de anuncios, telemetría de uso y comprobación automática de actualizaciones.

- Lee grabaciones DuckDB, reglajes SVM y resultados XML en modo **solo lectura**, sin modificarlos ni escribir archivos temporales junto a los originales.
- El perfil, preferencias, memoria y registros se guardan por defecto en `%LOCALAPPDATA%\Stintoryx`. Las copias de seguridad se guardan aparte (`%LOCALAPPDATA%\Stintoryx_Backups`). Algunos registros y catálogos pueden contener rutas locales. Desde **Ajustes** puedes localizar y copiar estos datos.
- El monitor de rendimiento, activado por defecto, guarda un resumen local por sesión. Puede incluir métricas del equipo y nombres de hasta cinco procesos de fondo. Si detecta una conexión IPv4 de LMU, puede enviar un ping ICMP cada 30 segundos para estimar latencia. No envía grabaciones ni datos del piloto. El resumen guarda latencia y pérdida sin conservar la IP de destino. Puedes desactivar el monitor en **Ajustes**.
- El overlay de pedales y volante lee la memoria compartida de LMU en modo solo lectura y **solo si lo autorizas en cada sesión**. La autorización no se guarda. Los datos leídos se muestran en pantalla: no se graban ni se envían.
- El Ingeniero funciona con reglas y datos locales deterministas. **LIVE y voz están desactivados.** La distribución pública no incluye proveedores ni modelos de IA.

GitHub gestiona las descargas e incidencias conforme a su propia política. No compartas grabaciones reales con datos personales, perfiles, rutas privadas, credenciales ni tokens en incidencias públicas. [Política de privacidad de GitHub](https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement).
