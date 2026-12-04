# AGENTS.md — Planos Arancelarios QGIS

Proyecto **paralelo** a `planos-arancelarios` (ArcPy): exporta planos arancelarios a PDF
usando **QGIS/PyQGIS** sobre **GeoPackage por distrito** (no SHP en runtime, no ArcPy).
No toca el worker ArcPy ni la cola `PLANO_JOB`.

## Estructura

```
planos-arancelarios-qgis/
├── QGS/                    Proyectos QGIS por distrito (CRS + config; capas SHP ocultas)
├── data/                   ← BASE DE DATOS por distrito (GeoPackage)
│   └── {DISTRITO}/
│       └── planos_{DISTRITO}.gpkg   capas distrito + vecinos, campos ubigeo+lamina
├── SHP/                    Shapefiles origen (backup / re-migración; NO se leen en export)
│   └── {DISTRITO}/         Area_cuadrante, Manzanas, Coord_xy, ...
├── shapes-plans-arancelarios/  Catálogo completo copiado de planos-arancelarios (2.8 GB)
├── FORMATOS/
│   ├── PLANO_ARANCELARIO.qpt   ← TEMPLATE MAESTRO (18 labels con id, grid 9 slots)
│   └── {DISTRITO}_{n}.qpt      ← originales (backup de referencia)
├── metadata/               JSON por distrito (labels + ubigeo + vecinos)
│   └── {DISTRITO}.json
├── VALORES ARANCELARIOS/   Imágenes del layout (firmas + icono)
│   ├── jesteves.png        Firma derecha (123x128)
│   ├── chuaman.png         Firma izquierda (135x131)
│   └── INCONO_VALORES.jpg  Icono centro (419x414) — placeholder = EscudoPeru
├── scripts/
│   ├── migrar_a_gpkg.py       SHP → GPKG (una vez / al actualizar SHP)
│   ├── migrar.cmd             Wrapper migración
│   ├── exportar_laminas_qgis.py  Script PyQGIS (headless) — lee GPKG
│   └── exportar.cmd           Wrapper → python-qgis-ltr.bat
├── salida/                 PDFs generados ({DISTRITO}_{LAMINA}.pdf)
└── _backup_original/       QGS + FORMATOS previos a la reescritura de paths
```

## Por qué GeoPackage (no FileGDB, no SHP en runtime)

Benchmark (3 distritos, mismas consultas):

| Métrica | FileGDB | GeoPackage |
|---|---|---|
| Apertura | 4.6 ms | **2.5 ms** |
| Features importados | 9,637 (perdió 379) | **10,016 (completo)** |
| Quirks | promueve Line→Multi, FID raros | ninguno |

GDB **por distrito** (no una sola): export más rápido, exports en paralelo sin
contención de locks, alineado con QGS por distrito y con `download_arancel --ubigeo`.

## Requisitos

- **QGIS LTR 3.44.15** en `C:\Program Files\QGIS 3.44.15\` (GDAL 3.13.3 + OpenFileGDB/GPKG)
- PyQGIS **solo** vía `bin\python-qgis-ltr.bat` (setea `PYTHONPATH`/`QGIS_PREFIX_PATH`;
  el `python.exe` directo falla por AppLocker/Device Guard en esta máquina)
- **NO** usar `python-qgis-ltr.bat` con scripts llamados `enum.py` (sombrea el stdlib)

## Comandos

```bat
:: 1) Migrar SHP → GPKG (si se actualizan los shapes)
scripts\migrar.cmd --todos --force
scripts\migrar.cmd --distrito HUANCAYO --force

:: 2) Láminas disponibles
scripts\exportar.cmd --distrito HUANCAYO --listar

:: 3) Exportar
scripts\exportar.cmd --distrito HUANCAYO --lamina A1
scripts\exportar.cmd --distrito HUANCAYO --todas
```

Salida: `salida/{DISTRITO}_{LAMINA}.pdf` (300 DPI).

**NO ejecutar dos exports en paralelo** sobre la misma carpeta `salida/`
(se pisan los PDFs y quedan en 0 bytes).

## Flujo de migración (migrar_a_gpkg.py)

1. Por distrito de `metadata/*.json`: crea `data/{DIST}/planos_{DIST}.gpkg`
2. Importa todos los SHP de `SHP/{DIST}/` → FC con nombre de carpeta
   (`Area_cuadrante`→`area_cuadrante`, `Manzanas`→`manzanas`, …)
3. Añade campos **`ubigeo`** (del JSON) y **`lamina`** (parseado del filename:
   `c120_a1`→`A1`; capas distrito sin sufijo → vacío)
4. Si una carpeta mezcla familias de geometría (point/line/poly) → FC separados
   con sufijo (`_pt`/`_line`/`_poly`)
5. Importa también los **vecinos** de `metadata[{DIST}].vecinos` al MISMO GPKG
   (con su propio ubigeo) → el export muestra distrito + alrededores

## Flujo de export (exportar_laminas_qgis.py)

1. `QgsApplication` headless + `project.read(QGS/{distrito}.qgz)`
2. **Oculta todo lo que no sea GPKG** (SHPs viejos del QGS, Google Satellite, io_recorrido)
3. Detecta láminas desde el GPKG (`SELECT DISTINCT lamina FROM area_cuadrante WHERE ubigeo=X`)
4. `load_gpkg_layers`: carga cada FC del GPKG con:
   - **Subset**: capas con `lamina` → `(ubigeo=dist AND lamina=lam) OR ubigeo<>dist`
     (propia filtrada por lámina; **vecinos siempre visibles** = alrededores)
   - Capas sin lamina (manzanas…) → sin subset
   - Estilo copiado del SHP equivalente del QGS (`exportNamedStyle`/`importNamedStyle`)
   - `gdal.PushErrorHandler(CPLQuietErrorHandler)` alrededor (evita ruido SQLite
     no-fatal de gpkg_ogr_contents al combinar subset+leyenda)
5. Extent = bbox de `area_cuadrante` (ubigeo+lamina) + margen 5%
6. Carga `PLANO_ARANCELARIO.qpt` vía `QgsPrintLayout.loadFromTemplate(doc, ctx, True)`
7. **`_fix_picture_paths`**: convierte rutas relativas de imágenes a absolutas
   (`loadFromTemplate` deja `../VALORES ARANCELARIOS/...` sin resolver →
   `isMissingImage=True`; sin este fix las firmas no salen en el PDF)
8. Setea 9 labels de metadata + **grid 3×3** (misma lógica que
   `_resaltar_lamina` de ArcPy: letra±1, número±1, solo si la vecina existe;
   centro = lámina actual)
9. Mapa principal: `setExtent(bbox)` + `setKeepLayerSet(False)`
10. `QgsLayoutExporter.exportToPdf` 300 DPI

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
  "ubigeo": "120101",
  "provincia": "HUANCAYO",
  "departamento": "JUNIN",
  "zona_utm": 18,
  "escala": "1:5,000",
  "fecha": "24/10/2026",
  "resolucion": "RESOLUCIÓN MINISTERIAL N° 490-2026-EF/15",
  "vigencia": "EJERCICIO FISCAL 2027",
  "vecinos": []
}
```

- `ubigeo`: 6 dígitos INEI (derivado del filename: `m1201010`→`120101`)
- `vecinos`: distritos cuyas capas se importan al GPKG para alrededores
  (LAGUNAS: `["MANCORA"]`; PUCYURA: `["MANCORA","COCACHACRA"]`; HUANCAYO: `[]`)

## Láminas por distrito (actual)

| Distrito | Láminas | CRS | GPKG |
|---|---|---|---|
| HUANCAYO | A1, B1, B2, B3 | UTM 18S | data/HUANCAYO/ (3.2 MB, 10821 feats) |
| LAGUNAS | A1, C4, D4, E3 | UTM 17S | data/LAGUNAS/ (572 KB, +MANCORA) |
| PUCYURA | A1 | UTM 18S | data/PUCYURA/ (340 KB, +MANCORA+COCACHACRA) |

## Capa faltante conocida

`io_recorrido` (`io_rutas_arancel.gdb`) **no existe** en esta máquina —
la capa queda oculta en el export (ya viene oculta en el QGS).

## Descarga desde SDE (PENDIENTE — red)

`descargar_arancel.py` (por escribir) bajará `sde.VA_PLANOS_ARANCELARIOS`
al GPKG vía `planos-arancelarios/scripts/sde_bulk.py` (pyodbc, sin ArcPy).
**Estado actual:** `10.5.112.232:1433` inalcanzable desde esta máquina
(ping OK, TCP timeout — sin ruta/VPN al GIS). Reintentar cuando haya red.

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
| Datos | GDB/SDE | **GeoPackage local por distrito** |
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
