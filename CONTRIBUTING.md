# Guía de contribución / Contributing to Stintoryx

Gracias por contribuir a Stintoryx. Este proyecto es software libre bajo la licencia **`AGPL-3.0-only`** ([LICENSE](LICENSE)).

## Requisitos de licencia y procedencia (DCO)

1. **Inbound = Outbound**: al enviar una contribución (pull request o parche), aceptas licenciarla bajo la misma licencia que el proyecto (`AGPL-3.0-only`), sin condiciones adicionales.
2. **Developer Certificate of Origin (DCO)**: incluye una línea `Signed-off-by` en tus commits certificando que tienes derecho a aportar el código:
   ```text
   Signed-off-by: Nombre o alias <correo@ejemplo.com>
   ```
3. **Política estricta de sala limpia (*clean room*)**: **no** se aceptan contribuciones que incluyan:
   - activos, texturas, modelos 3D, archivos de audio o código extraído de *Le Mans Ultimate* u otros videojuegos;
   - documentación propietaria o transcripciones de manuales comerciales;
   - credenciales, tokens de Steam, sesiones de usuario ni clientes dirigidos a APIs privadas o no documentadas;
   - grabaciones reales con datos identificables de terceros, rutas personales o secretos.
4. **Recursos de terceros**: cualquier nueva dependencia o conjunto de datos debe ser compatible con `AGPL-3.0-only` y documentar su autoría, versión y licencia en `THIRD_PARTY_NOTICES.md`.

## Entorno de desarrollo

Requisitos en Windows x64:

- **Python 3.13 x64**
- (Opcional, para compilar el ejecutable) MSVC Build Tools e Inno Setup 6

```powershell
# Crea .venv e instala dependencias de ejecución + desarrollo (pytest, Nuitka)
.\Preparar-Desarrollo.cmd

# Ejecutar la aplicación desde el código fuente
.\Abrir-Stintoryx.cmd

# Ejecutar la batería de pruebas
.\.venv\Scripts\python.exe -m pytest
```

## Convenciones técnicas

- **Separación de capas**: los paquetes de dominio (`src/stintoryx/*` salvo `ui/`) no deben importar `stintoryx.ui`, `PySide6` ni `shiboken6` (verificado por `tests/test_layering.py`).
- **Solo lectura sobre archivos del juego**: nunca modifiques ni escribas archivos temporales junto a las grabaciones, XML o SVM originales de LMU.
- **Seguridad en lectura**: conserva las defensas existentes en `race_segments.py`, `race_results.py` y `user_data.py` (`tests/test_security_fix_01.py`).
- **Acceso a datos en vivo**: mantén `LIVE_BLOCKED = True` y `APP_SESSION_GRANTS = False` en `src/stintoryx/live/__init__.py`. Cualquier futura integración con servicios externos requiere documentación oficial pública y autorización explícita del proyecto.
- **Datos sintéticos**: en pruebas, capturas e incidencias usa exclusivamente datos sintéticos.
- **Identidad visual**: no reutilices el logotipo ni la marca en forks modificados (ver [TRADEMARKS.md](TRADEMARKS.md)).

## Cómo enviar cambios

1. Crea una rama descriptiva a partir de `main`.
2. Añade o actualiza las pruebas correspondientes al cambio.
3. Ejecuta las pruebas afectadas (`pytest`) y comprueba que no hay regresiones de capas ni de seguridad.
4. Describe brevemente qué cambia, por qué y cómo lo has verificado.
