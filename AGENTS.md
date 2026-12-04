# AGENTS.md — Planos Arancelarios QGIS

Proyecto **paralelo** a `planos-arancelarios` (ArcPy): exporta planos arancelarios a PDF
usando **QGIS/PyQGIS** sobre proyectos `.qgz` + shapefiles locales. No toca el worker
ArcPy ni la cola `PLANO_JOB`.

## Estructura

```
planos-arancelarios-qgis/
├── QGS/                    Proyectos QGIS por distrito (HUANCAYO, LAGUNAS, PUCYURA)
├── SHP/                    Shapefiles por distrito (capas de lámina + distrito)
│   └── {DISTRITO}/
│       ├── Area_cuadrante/ c{ubi}_{lamina}.shp  ← define extent de cada lámina
│       ├── Pto_cuadrante/  p{ubi}_{lamina}.shp
│       ├── Coord_xy/       v{ubi}_{lamina}.shp, m{ubi}_{lamina}.shp
│       └── ... (Manzanas, Equipamiento, etc. son por distrito)
├── FORMATOS/
│   ├── PLANO_ARANCELARIO.qpt   ← TEMPLATE MAESTRO (18 labels con id, grid 9 slots)
│   └── {DISTRITO}_{n}.qpt      ← originales (backup de referencia)
├── metadata/               JSON por distrito (texto de labels)
│   └── {DISTRITO}.json
├── VALORES ARANCELARIOS/   Imágenes del layout (firmas + icono)
│   ├── jesteves.png        Firma derecha (123x128)
│   ├── chuaman.png         Firma izquierda (135x131)
│   └── INCONO_VALORES.jpg  Icono centro (419x414) — placeholder = EscudoPeru
├── scripts/
│   ├── exportar_laminas_qgis.py  Script PyQGIS (headless)
│   └── exportar.cmd              Wrapper → python-qgis-ltr.bat
├── salida/                 PDFs generados ({DISTRITO}_{LAMINA}.pdf)
└── _backup_original/       QGS + FORMATOS previos a la reescritura de paths
```

## Requisitos

- **QGIS LTR 3.44.15** en `C:\Program Files\QGIS 3.44.15\`
- PyQGIS **solo** vía `bin\python-qgis-ltr.bat` (setea `PYTHONPATH`/`QGIS_PREFIX_PATH`;
  el `python.exe` directo falla por AppLocker/Device Guard en esta máquina)
- **NO** usar `python-qgis-ltr.bat` con scripts llamados `enum.py` (sombrea el stdlib)

## Comandos

```bat
:: Láminas disponibles
scripts\exportar.cmd --distrito HUANCAYO --listar

:: Una lámina
scripts\exportar.cmd --distrito HUANCAYO --lamina A1

:: Todas las láminas del distrito
scripts\exportar.cmd --distrito HUANCAYO --todas
```

Salida: `salida/{DISTRITO}_{LAMINA}.pdf` (300 DPI).

**NO ejecutar dos exports en paralelo** sobre la misma carpeta `salida/`
(se pisan los PDFs y quedan en 0 bytes).

## Flujo del script (exportar_laminas_qgis.py)

1. `QgsApplication` headless + `project.read(QGS/{distrito}.qgz)`
2. Oculta capas no-SHP (`Google Satellite`, `io_recorrido`)
3. Detecta láminas: glob `SHP/{dist}/Area_cuadrante/c*_*.shp` → `A1`, `B2`…
4. `ensure_lamina_layers`: si el QGS no tiene las capas de esa lámina
   (ej. LAGUNAS solo trae A1), las carga desde SHP **solo si el proyecto ya
   usa ese prefijo con otra lámina** (respeta el set curado) + copia estilo
   del hermano (`exportNamedStyle`/`importNamedStyle` con `QDomDocument`)
5. Visibilidad por **nombre de archivo** (los SHP no traen campo `lamina`):
   - ON: `*_{lamina}.*` + capas distrito (sin sufijo de lámina)
   - OFF: otras láminas + Google Satellite + io_recorrido
6. Extent = bbox de `Area_cuadrante` de la lámina + margen 5%
7. Carga `PLANO_ARANCELARIO.qpt` vía `QgsPrintLayout.loadFromTemplate(doc, ctx, True)`
8. **`_fix_picture_paths`**: convierte rutas relativas de imágenes a absolutas
   (`loadFromTemplate` deja `../VALORES ARANCELARIOS/...` sin resolver →
   `isMissingImage=True`; sin este fix las firmas no salen en el PDF)
9. Setea 9 labels de metadata + **grid 3×3** (misma lógica que
   `_resaltar_lamina` de ArcPy: letra±1, número±1, solo si la vecina existe;
   centro = lámina actual)
10. Mapa principal: `setExtent(bbox)` + `setKeepLayerSet(False)`
11. `QgsLayoutExporter.exportToPdf` 300 DPI

## Template maestro (PLANO_ARANCELARIO.qpt)

Base: `HUANCAYO_1.qpt` con ids asignados:

| id | contenido |
|---|---|
| `lbl_distrito/provincia/departamento` | desde metadata JSON |
| `lbl_zona_utm` | `Sistema de Proyección UTM - Zona {n}\nDatum WGS84` |
| `lbl_escala`, `lbl_fecha`, `lbl_resolucion`, `lbl_vigencia` | desde JSON |
| `lbl_lamina_actual` | código grande de la lámina (A-1) |
| `lbl_grid_r{0-2}c{1-3}` | 9 slots del mini-grid (r2=arriba, r0=abajo; c1=izq, c3=der) |

Los 9 `.qpt` originales se mantienen como referencia; `_backup_original/` tiene
los previos a la reescritura de paths.

## Metadata por distrito

```json
{
  "distrito": "HUANCAYO",
  "provincia": "HUANCAYO",
  "departamento": "JUNIN",
  "zona_utm": 18,
  "escala": "1:5,000",
  "fecha": "24/10/2026",
  "resolucion": "RESOLUCIÓN MINISTERIAL N° 490-2026-EF/15",
  "vigencia": "EJERCICIO FISCAL 2027"
}
```

## Láminas por distrito (actual)

| Distrito | Láminas | CRS |
|---|---|---|
| HUANCAYO | A1, B1, B2, B3 | UTM 18S |
| LAGUNAS | A1, C4, D4, E3 | UTM 17S |
| PUCYURA | A1 | UTM 18S |

## Capa faltante conocida

`io_recorrido` (`io_rutas_arancel.gdb`) **no existe** en esta máquina —
la capa queda oculta en el export. Si aparece el GDB, apuntar el datasource
del QGS o quitar la capa del proyecto.

## Paths de imágenes (CRÍTICO)

- En el QPT: rutas relativas `../VALORES ARANCELARIOS/...` (funcionan desde
  `QGS/` y desde `FORMATOS/`)
- El script las convierte a absolutas tras `loadFromTemplate` — **no quitar**
  `_fix_picture_paths` si no, las firmas desaparecen del PDF
- `INCONO_VALORES.jpg` es un placeholder (EscudoPeru.jpg); reemplazar si se
  tiene el original

## Relación con planos-arancelarios (ArcPy)

| | planos-arancelarios (ArcPy) | planos-arancelarios-qgis (este) |
|---|---|---|
| Motor | ArcGIS 10.8 + Py2.7 | QGIS 3.44 + PyQGIS |
| Datos | GDB/SDE | SHP locales |
| Cola | worker MSSQL `PLANO_JOB` | CLI directo |
| Estado | producción | paralelo / nuevo |

La lógica de grid 3×3 y de filtros por lámina se replicó desde
`scripts/exportar_plano.py` (`_resaltar_lamina`, `aplicar_queries`,
`centrar_df_en_lamina`).

## Convenciones git

Commits en español, formato conventional:

```
<tipo>: <descripcion corta>
```

Tipos: `feat`, `fix`, `refactor`, `docs`, `chore`.
