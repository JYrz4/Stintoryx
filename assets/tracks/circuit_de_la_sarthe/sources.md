# Fuentes — Circuit de la Sarthe (TRACK-SARTHE-REBUILD-01)

Todas las fuentes se consultaron el 2026-11-10/11. **No** se usaron geometrías anteriores (GPT-6, Astra/Codex, Antigravity), ni activos de LMU ni de otros juegos, ni vídeos.

| # | Fuente | Organismo / URL | Fecha de los datos | Resolución | Licencia | Uso en el paquete | Incertidumbre |
|---|---|---|---|---|---|---|---|
| 1 | BD ORTHO HR (capa WMS-R `HR.ORTHOIMAGERY.ORTHOPHOTOS`) | IGN, `https://data.geopf.fr/wms-r/wms` | PVA Sarthe 2025, vuelo **2025-07-09** (grafo de mosaico `ORTHOIMAGERY.ORTHOPHOTOS.GRAPHE-MOSAIQUAGE:graphe_bdortho`, dep 72) | 0,20 m | Licence Ouverte Etalab 2.0 | Clasificación de píxeles → todas las superficies, líneas blancas y pianos | ±0,3–0,8 m por objeto (campo `uncertainty_m`) |
| 2 | LiDAR HD MNT 0,5 m | IGN, URL por tesela en `IGNF_LIDAR-HD_METADONNEE:metadata` (WFS `data.geopf.fr/wfs/ows`) | misión 23LHD2HG, vuelo **2024-01-19 → 2024-01-28**, edición 2024-12-20, clasificación IGN_AUTO_V5 | 0,5 m; IGN69 / Lambert-93 | Licence Ouverte 2.0 | Terreno, perfil, rasante, pendientes | Altimetría del MNT; precisión de producto IGN, no verificada localmente |
| 3 | LiDAR HD MNH 0,5 m | IGN (mismas teselas) | ídem | 0,5 m | Licence Ouverte 2.0 | Barreras, muro de boxes, árboles/edificios (clase "alto"), estructuras sobre la pista, cubiertas de puentes (MNS = MNT + MNH) | ±0,5 m planimetría en barreras |
| 4 | BD TOPO V3 `troncon_de_route`, `terrain_de_sport`, `equipement_de_transport` | IGN WFS `BDTOPO_V3:*` | versión servida en la consulta | vector | Licence Ouverte 2.0 | Guía de la vuelta (9,3 km de tramos con nombre "Circuit des 24 Heures du Mans"); exclusión de otras carreteras al calcular escapatorias | — (no es geometría entregada) |
| 5 | OpenStreetMap (Overpass, espejo `maps.mail.ru`) | © colaboradores de OSM | consulta del 2026-11-10 | vector | **ODbL 1.0** | (a) guía del tramo permanente (ruta más corta por las vías `highway=raceway`); (b) guía del pit lane (ids en `PIT_IDS`); (c) nombres de curvas y nodo de salida/meta (`TRACK_MARKERS`); (d) capa de referencia de barreras (`geom_status=osm_reference_unverified`) | Aproximada; ±2 m o más |
| 6 | Datos del trazado | ACO, `24h-lemans.com/en/news/a-tough-yet-exhilarating-circuit-49101`; Wikipedia "Circuit de la Sarthe" | 13,626 km desde 2018 | — | citas breves | Longitud oficial, fechas de las chicanes | — |

**Atribución obligatoria si se redistribuye:** «Contient des données IGN (BD ORTHO, LiDAR HD, BD TOPO) — Licence Ouverte 2.0» y «© OpenStreetMap contributors, ODbL». Las capas `TRACK_MARKERS` y las barreras OSM derivan de OSM; si se publica el GeoPackage, la base de datos derivada queda sujeta a ODbL (share-alike). La guía OSM solo orientó el muestreo; los bordes de las superficies proceden de la ortofoto IGN.

Datos en bruto conservados en `sources/raw/` (GeoJSON de IGN y JSON de Overpass) para reproducibilidad.

## V1.1: usos adicionales de las mismas fuentes (no se añadió ninguna fuente nueva)
- `sources/edge_overrides.geojson`: dos líneas de borde de la parrilla **medidas** en la BD ORTHO 2025 (centro de la carrera blanca cada 2 m, ajuste robusto, RMS 0,06–0,09 m). Licencia: Etalab 2.0 (derivado IGN).
- **Entrada a boxes:** la decisión se toma por topología OSM (ODbL): nodo inicial de la vía 257057570 compartido con la vía 1101935465 «Circuit Bugatti», a 107 m del eje de las 24 h, así que queda excluida.

## Hechos del trazado utilizados
- Configuración de las 24 Horas, 13,626 km (ACO: «the circuit now measures 13.626 kilometres»), vigente desde las obras de las Porsche Curves de 2017–2018.
- Chicanes de Hunaudières desde 1990 (en OSM: «Chicane Daytona» y «Chicane Michelin»); chicane Dunlop desde 1987; curvas Ford desde 1968; Raccordement y Porsche Curves desde 1972.
- Sentido horario. Se **deduce** del orden oficial de secciones (Tertre Rouge → Hunaudières → Mulsanne → Arnage → Porsche → Ford) y se comprueba por el área con signo de la vuelta (negativa). Ninguna fuente consultada lo dice literalmente.
- Tramos públicos: D338 (Hunaudières), D140/D139 (Mulsanne → Arnage → Porsche). Tramos permanentes: Porsche → Ford → recta de boxes → Dunlop → Esses → Tertre Rouge. El pit lane es compartido con el circuito Bugatti.
