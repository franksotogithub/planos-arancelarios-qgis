# AGENTS.md — Planos Arancelarios QGIS

Proyecto **paralelo** a `planos-arancelarios` (ArcPy): exporta planos arancelarios a PDF
usando **QGIS/PyQGIS** sobre **GPKG por distrito** (no SHP en runtime, no ArcPy).
No toca el worker ArcPy ni la cola `PLANO_JOB`.

## Estructura

```
planos-arancelarios-qgis/
├── QGS/                    Proyectos QGIS por distrito (CRS + config; capas SHP ocultas)
├── data/
│   ├── planos_qgis.gpkg    GPKG único (para SDE download / referencia)
│   └── por_distrito/       ← BASE POR DISTRITO: {DIST}.gpkg (default export)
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
│   ├── migrar_a_gpkg.py       SHP → GPKG único (una vez / al actualizar SHP)
│   ├── build_per_district.py  SHP → GPKGs por-distrito
│   ├── marcar_frentes.py      MARCA/MARCA_V + VAL_V2027 (reglas de label)
│   ├── migrar.cmd             Wrapper migración
│   ├── exportar_laminas_qgis.py  Script PyQGIS (headless) — lee GPKG por-distrito
│   ├── benchmark_export.py    Benchmark único vs por-distrito
│   ├── exportar.cmd           Wrapper → python-qgis-ltr.bat
│   └── test.cmd               Wrapper pytest (--full = re-export)
├── tests/                  pytest: validación de PDFs + integración (re-export)
├── salida/                 PDFs generados ({DISTRITO}_{LAMINA}.pdf)
└── _backup_original/       QGS + FORMATOS previos a la reescritura de paths
```

## Benchmark: GPKG por-distrito vs único (62 distritos, 34 con datos)

| Métrica | GPKG único | GPKG por-distrito |
|---|---|---|
| Tamaño | 207 MB (1 file) | 218.7 MB (62 files) |
| Build | ~99s | ~89s |
| **Export PDF (34 láminas)** | 318.9s (9.38s/prom) | **274.5s (8.07s/prom)** |
| Velocidad | — | **13.9% más rápido** |

**Ganador: por-distrito** — cada export abre solo su archivo pequeño (~0.1-197 MB)
sin subset query costoso sobre archivo grande. El GPKG único se mantiene para
SDE download (un solo archivo).

**Default:** `GPKG_MODE = "por_distrito"` en `exportar_laminas_qgis.py`.
Override: `--gpkg-mode single` para usar el GPKG único.

## Requisitos

- **QGIS LTR 3.44.15** en `C:\Program Files\QGIS 3.44.15\` (GDAL 3.13.3 + GPKG)
- PyQGIS **solo** vía `bin\python-qgis-ltr.bat` (setea `PYTHONPATH`/`QGIS_PREFIX_PATH`;
  el `python.exe` directo falla por AppLocker/Device Guard en esta máquina)
- **NO** usar `python-qgis-ltr.bat` con scripts llamados `enum.py` (sombrea el stdlib)

## Comandos

```bat
:: 1) Migrar SHP → GPKG (por-distrito para export, único para SDE)
scripts\migrar.cmd --force
scripts\build_per_district.py                        (todos, salta existentes)
scripts\build_per_district.py --distrito HUANCAYO,LAGUNAS,PUCYURA --force  (reconstruye)
scripts\migrar.cmd --distrito HUANCAYO   (añade solo ese distrito al GPKG único)

:: 2) Láminas disponibles
scripts\exportar.cmd --distrito HUANCAYO --listar

:: 3) Exportar (default: por-distrito)
scripts\exportar.cmd --distrito HUANCAYO --lamina A1
scripts\exportar.cmd --distrito HUANCAYO --todas
scripts\exportar.cmd --distrito HUANCAYO --lamina A1 --gpkg-mode single  (usar GPKG único)

:: 4) Tests (pytest, python del sistema; HUANCAYO/LAGUNAS/PUCYURA = 9 láminas)
scripts\test.cmd            :: valida los PDFs existentes en salida\ (rápido)
scripts\test.cmd --full     :: además re-exporta las 9 láminas (~35 s)

:: 5) MARCA/MARCA_V + VAL_V2027 (PyQGIS: python-qgis-ltr.bat)
bin\python-qgis-ltr.bat scripts\marcar_frentes.py --distrito "RICARDO PALMA"
bin\python-qgis-ltr.bat scripts\marcar_frentes.py --add-val-2027 --all
```

Salida: `salida/{DISTRITO}_{LAMINA}.pdf` (300 DPI).

**NO ejecutar dos exports en paralelo** sobre la misma carpeta `salida/`
(se pisan los PDFs y quedan en 0 bytes).

**Gotcha WAL/nolock (CRÍTICO):** los GPKG por-distrito deben abrirse con
`journal_mode=WAL`. Si quedan en `DELETE`, GDAL los abre en modo `nolock`
(sin locks) y el **labeling del mapa falla silenciosamente** → PDF sin
números de cuadrante ni labels (solo sale el layout). Además cada export
invierte el modo, así que el bug *alternaba*. `load_gpkg_layers()` fija
`PRAGMA journal_mode=WAL` al inicio; **no quitar**. El pin OGR
(`_GPKG_PIN`) mantiene vivo el ciclo `-wal/-shm` para que los providers de
QGIS no fallen con `unable to open database file`.

## Flujo de migración

### GPKG por-distrito (para export) — build_per_district.py

1. Crea `data/por_distrito/{DIST}.gpkg` para cada distrito en `metadata/`
2. Cada archivo contiene solo las capas de ese distrito
3. Mismos campos `ubigeo` y `lamina` que el GPKG único

### GPKG único (para SDE download) — migrar_a_gpkg.py

1. Crea/regenera `data/planos_qgis.gpkg` con TODOS los distritos de `metadata/`
2. Importa los SHP de `SHP/{DIST}/` → FC con nombre de carpeta
   (`Area_cuadrante`→`area_cuadrante`, `Manzanas`→`manzanas`, …)
3. Añade campos **`ubigeo`** (del JSON) y **`lamina`** (parseado del filename:
   `c120_a1`→`A1`; capas distrito sin sufijo → vacío)
4. Si una carpeta mezcla familias de geometría (point/line/poly) → FC separados
   con sufijo (`_pt`/`_line`/`_poly`)

## Flujo de export (exportar_laminas_qgis.py)

1. `QgsApplication` headless + `project.read(QGS/{distrito}.qgz)`
2. **Oculta todo lo que no sea GPKG** (SHPs viejos del QGS, Google Satellite, io_recorrido)
3. Detecta láminas desde el GPKG (`SELECT DISTINCT lamina FROM area_cuadrante WHERE ubigeo=X`)
4. `load_gpkg_layers`: carga cada FC del GPKG con:
   - **Subset** (capas con `lamina`): `(ubigeo=dist AND (lamina=lam OR lamina='' OR lamina IS NULL))`
     `[OR ubigeo IN (vecinos)]` — el distrito propio **nunca** va en el IN
     (anulaba el filtro de lámina y entraban líneas de otras láminas);
     `lamina=''` = capas distritales (manzanas, capa_*, ...) completas.
   - Capas sin lamina → `ubigeo IN (dist, vecinos)`
   - **Estilo clonado del SHP equivalente del QGS** (`renderer.clone()` +
     `labeling.clone()`; ver `FC_STYLE_PRED` — ojo: `m120_*`=línea→coord_xy,
     `v120_*`=punto→coord_xy_pt)
   - **Sin capa equivalente en el QGS → la FC NO se muestra** (el QGS es la
     referencia; nada de estilo neutro gris). Hoy ocultas: `area_empalme`,
     `capa_rural`, `capa_zonifica`, `capa_zonifica_poly`, `coord_xy` (líneas)
   - `gdal.PushErrorHandler(CPLQuietErrorHandler)` alrededor (evita ruido SQLite)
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

**Modo GPKG:** default `por_distrito` (lee `data/por_distrito/{DIST}.gpkg`).
Override: `--gpkg-mode single` (lee `data/planos_qgis.gpkg`).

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
- `vecinos`: distritos visibles como alrededores en el export
  (LAGUNAS: `["MANCORA"]`; PUCYURA: `["MANCORA","COCACHACRA"]`; HUANCAYO: `[]`)

### Vecinos (implementado)

- En `metadata/*.json` los vecinos son **nombres** (`"MANCORA"`); el export
  los resuelve a **ubigeo** (`200706`) vía `metadata/{VECINO}.json` antes de
  armar los subsets (si falta la metadata del vecino, se omite con warning).
- Modo `por_distrito`: los datos del vecino no están en el GPKG propio, así
  que `load_gpkg_layers` crea **capas extra** por FC visible con las capas
  del GPKG del vecino (`data/por_distrito/{VECINO}.gpkg`), con el mismo
  estilo clonado y subset `ubigeo='{vecino}'` (alrededores sin filtro de
  lámina). Capa propia = `{fc}`; capa de vecino = `{fc}_{ubigeo}`.
- Modo `single`: no hay capas extra — los rows del vecino entran por el
  `OR ubigeo IN (vecinos)` del subset (ya con ubigeos correctos).
- `step1` (reusar capa existente) matchea por **prefijo exacto** del GPKG
  propio (`{propio.gpkg}|layername={fc}`) para no confundir las capas de
  los vecinos con la propia.
- WAL + pin OGR (`_pin_gpkg`) se aplica a **cada** GPKG abierto (propio y
  de vecinos); ver gotcha WAL/nolock en Comandos.

### MARCA / MARCA_V + VAL_V2027 (`scripts/marcar_frentes.py`)

Los QGS etiquetan `manzanas` con reglas que dependen de estos campos:
`MARCA != 2` → etiqueta de **VALOR** (`VAL_V2027`); `MARCA_V != 2` →
etiqueta de **NOMBRE de vía** (`TIPO || ' ' || NOMBRE`).

- **`VAL_V2027`**: columna que usan los QGS pero solo la traían
  HUANCAYO/LAGUNAS/PUCYURA; `--add-val-2027 --all` la agrega (copia de
  `VAL_V2026`) a los SHP y GPKGs que faltan (32 con manzanas).
- **Regla de emparejamiento** (frentes enfrentados: lados A/B del mismo eje
  vial con rangos proyectados solapados; referencia:
  `asignar_marca` de planos-arancelarios):
  - `MARCA` (valor): `VAL_V2027` iguales ≠ 0 → `A=1, B=2`
    (**2 = ocultar: el valor del frente es igual al del frente enfrentado**);
    distintos → `3,3`; sin eje → `3`; valor 0/NULL → `NULL`.
  - `MARCA_V` (nombre): `TIPO+NOMBRE` iguales (NOMBRE ≠ vacío/"S/N") →
    `A=1, B=2`; distintos → `3,3`; sin eje → `3`; sin nombre → `NULL`.
  - **Sub-regla anti-superposición**: si `MARCA_V=1` y `MARCA=1`, el nombre
    (offset `LabelDistance` +0.5 mm) se pisa con el valor (−1 mm) → el
    frente pasa a **`MARCA_V=3`** (nombre al otro lado, −3.4 mm). Solo
    afecta la combinación1+1 (RICARDO PALMA:15 frentes); `MV=1` con
    `MARCA=3` queda (anclas a3.1 mm) y sin valor tampoco cambia.
- **Estado (rollout)**: recalculado en **todos los distritos con `manzanas`**
  (29 + RICARDO PALMA; ~130 s en total, LIMA el más lento con ~99 s por
  465k frentes). Excluidos: `HUANCAYO/LAGUNAS/PUCYURA` (conservan sus
  valores originales de origen, PDFs aprobados intactos). GPKGs sin capa
  `manzanas` se saltan. Verificación: spot-check CANTA (valores + nombres
  visibles) + `test.cmd --full` 12/12.
- Los ejes de la GDB (`eje_vial`) pueden venir **fragmentados** (p. ej.
  RICARDO PALMA: 15 453 piezas) → se disuelven con `unaryUnion` antes de
  emparejar; si no, los rangos son degenerados y salen **0 pares**.
- La GDB está en **WGS84** y el GPKG en UTM → `leer_ejes` reproyecta.
- Escritura en **SHP (DBF) y GPKG** (así un rebuild desde SHP no pierde
  los valores). Gotchas de escritura: GPKG solo vía **OGR update** (los
  triggers rtree llaman `ST_IsEmpty`, que sqlite3 plano no tiene) y usar
  **`SetFieldNull`** (no `UnsetField`, que revienta el bind en GPKG).
- Correr con `python-qgis-ltr.bat` (necesita osgeo + qgis.core); verificar
  el resultado exportando el distrito y revisando valores/nombres en el PDF.

## Láminas por distrito (actual)

| Distrito | Láminas | CRS |
|---|---|---|
| HUANCAYO | A1, B1, B2, B3 | UTM 18S |
| LAGUNAS | A1, C4, D4, E3 | UTM 17S |
| PUCYURA | A1 | UTM 18S |

## Capa faltante conocida

`io_recorrido` (`io_rutas_arancel.gdb`) **no existe** en esta máquina —
la capa queda oculta en el export (ya viene oculta en el QGS).

## Descarga desde SDE (PENDIENTE — red)

`descargar_arancel.py` (por escribir) bajará `sde.VA_PLANOS_ARANCELARIOS`
al GPKG único vía `planos-arancelarios/scripts/sde_bulk.py` (pyodbc, sin ArcPy).
**Estado actual:** `10.5.112.232:1433` inalcanzable desde esta máquina
(ping OK, TCP timeout — sin ruta/VPN al GIS). Reintentar cuando haya red.
Para SDE download usar GPKG único (`data/planos_qgis.gpkg`); para export
usar por-distrito (`data/por_distrito/`).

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
| Datos | GDB/SDE | **UN GeoPackage local** |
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
