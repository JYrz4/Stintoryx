# Política de seguridad / Security Policy

## Versiones soportadas

| Versión | Estado |
| --- | --- |
| `0.1.11` | Soportada |
| `< 0.1.11` (evaluaciones previas) | Sin soporte; actualiza a la versión más reciente |

## Cómo comunicar una vulnerabilidad

**No publiques vulnerabilidades de seguridad en issues públicos.**

1. Utiliza **GitHub Private Vulnerability Reporting** (*Security → Report a vulnerability*) en <https://github.com/JYrz4/Stintoryx/security/advisories/new>. Si el formulario no está disponible, abre un issue que solo pida un canal privado, sin describir el fallo.
2. Incluye:
   - versión afectada (y si es código fuente, ZIP portátil o instalador);
   - pasos mínimos de reproducción usando **únicamente datos sintéticos**;
   - impacto observado (lectura/escritura fuera de perfil, ejecución de código, fuga de datos, denegación de servicio, etc.).
3. **No incluyas** grabaciones reales con datos personales, credenciales, tokens ni rutas privadas innecesarias.

## Tiempos orientativos de respuesta

Stintoryx es un proyecto mantenido de forma voluntaria y sin presupuesto comercial:

- Acuse de recibo objetivo: **7 días**.
- Valoración inicial y clasificación: **14 días**.
- Publicación coordinada del aviso y corrección cuando el fallo esté reproducido y sea aplicable.

## Alcance

**Dentro de alcance:**
- Parsers de grabaciones DuckDB (`race_duckdb.py`, `race_segments.py`), resultados XML (`race_results.py`) y reglajes SVM.
- Copia, verificación y restauración de perfiles (`core/user_data.py`).
- Instalador de Windows (`packaging/stintoryx.iss`), incluyendo manejo seguro de carpetas compartidas.
- Ejecución de procesos auxiliares (`cli.py`, `paths.system_tool`) y aislamiento de rutas.
- Cualquier fuga accidental de datos personales o acceso no autorizado a red.

**Fuera de alcance:**
- Ausencia de firma Authenticode en binarios gratuitos (la integridad se verifica mediante los manifiestos `SHA256SUMS`).
- Vulnerabilidades propias de *Le Mans Ultimate*, Steam o del sistema operativo Windows (comunícalas a sus respectivos titulares).
- Informes automatizados sin reproducción ni impacto concreto.
