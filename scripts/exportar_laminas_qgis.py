# -*- coding: utf-8 -*-
"""Exporta planos arancelarios a PDF usando QGIS (PyQGIS headless).

Flujo:
  1. Abre QGS/{distrito}.qgz
  2. Oculta capas no-SHP (Google Satellite, io_recorrido)
  3. Detecta láminas desde SHP/{distrito}/Area_cuadrante/c*_*.shp
  4. Filtra visibilidad de capas por lámina (nombre de archivo)
  5. Carga FORMATOS/PLANO_ARANCELARIO.qpt y setea labels + grid 3x3
  6. Centra el mapa en el bbox de la lámina
  7. Exporta PDF a salida/{distrito}_{lamina}.pdf

Uso (vía exportar.cmd):
  exportar.cmd --distrito HUANCAYO --lamina A1
  exportar.cmd --distrito HUANCAYO --todas
"""
from __future__ import print_function

import argparse
import glob
import json
import os
import re
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SCRIPT_DIR)
QGS_DIR = os.path.join(ROOT, "QGS")
QPT_PATH = os.path.join(ROOT, "FORMATOS", "PLANO_ARANCELARIO.qpt")
META_DIR = os.path.join(ROOT, "metadata")
SHP_DIR = os.path.join(ROOT, "SHP")
OUT_DIR = os.path.join(ROOT, "salida")

LAYOUT_NAME = "PLANO_ARANCELARIO"
HIDE_ALWAYS = ("google satellite", "io_recorrido")
MARGIN_PCT = 0.05


def log(msg):
    print(msg)
    sys.stdout.flush()


# ---------------------------------------------------------------------------
# Láminas / grid
# ---------------------------------------------------------------------------

def detect_laminas(distrito):
    """Láminas del distrito desde nombres de shapefile: c120_a1.shp -> A1."""
    pattern = os.path.join(SHP_DIR, distrito, "Area_cuadrante", "c*_*.shp")
    laminas = set()
    for path in glob.glob(pattern):
        base = os.path.splitext(os.path.basename(path))[0]
        m = re.match(r"c\d+_(.+)$", base, re.I)
        if m:
            laminas.add(m.group(1).upper())
    return sorted(laminas)


def display_lamina(code):
    """A1 -> A-1 ; D16 -> D-16 (formato de display del plano)."""
    m = re.match(r"^([A-Za-z]+)(\d+)$", code)
    if not m:
        return code
    return "{}-{}".format(m.group(1).upper(), m.group(2))


def compute_grid(current, available):
    """Grid 3x3 de láminas vecinas (misma lógica que _resaltar_lamina ArcPy).

    Returns dict {(dr, dc): display_code_or_None}
      dr: +1 arriba, 0 centro, -1 abajo
      dc: -1 izq, 0 centro, +1 der
    Centro (0,0) siempre es la actual si existe en available.
    """
    clean = current.replace("-", "").upper()
    available_clean = {a.replace("-", "").upper() for a in available}
    available_clean.add(clean)

    m = re.match(r"^([A-Z]+)(\d+)$", clean)
    if not m:
        return {}
    col_letter, row_num = m.group(1), int(m.group(2))
    # Solo primera letra para distritos actuales (A-Z); multi-letra se toma completo
    col_index = ord(col_letter[0]) - ord("A")

    grid = {}
    for dr in (1, 0, -1):
        for dc in (-1, 0, 1):
            c_idx = col_index + dc
            r_num = row_num + dr
            if 0 <= c_idx <= 25 and r_num >= 1:
                candidate = "{}{}".format(chr(ord("A") + c_idx), r_num)
                if candidate in available_clean:
                    grid[(dr, dc)] = display_lamina(candidate)
                else:
                    grid[(dr, dc)] = None
            else:
                grid[(dr, dc)] = None
    return grid


def layer_lamina(name):
    """Si el nombre de capa termina en _A1/_b2 -> código de lámina; si no None."""
    m = re.search(r"_([A-Za-z]+\d+)$", name or "")
    if m:
        return m.group(1).upper()
    return None


def ensure_lamina_layers(project, distrito, lamina):
    """Carga shapes de la lámina que falten en el proyecto (estilo del hermano).

    El QGS puede no traer todas las láminas (ej. LAGUNAS solo tiene A1).
    Regla: solo se añade un shape `X_{lamina}` si el proyecto ya tiene
    `X_{otra_lamina}` (mismo prefijo) — así se respeta el set de capas
    curado del QGS (no se meten e*/m* si el QGS nunca los usó).
    """
    from qgis.core import QgsVectorLayer
    from qgis.PyQt.QtXml import QDomDocument

    lam = lamina.replace("-", "").upper()
    existing = {l.name(): l for l in project.mapLayers().values()}

    # Prefijos de capas con lámina ya presentes en el proyecto
    prefixes = set()
    for name in existing:
        if layer_lamina(name):
            prefixes.add(name.rsplit("_", 1)[0])

    added = []
    base = os.path.join(SHP_DIR, distrito)
    if not os.path.isdir(base):
        return added
    for folder in sorted(os.listdir(base)):
        fpath = os.path.join(base, folder)
        if not os.path.isdir(fpath):
            continue
        for shp in sorted(glob.glob(os.path.join(fpath, "*.shp"))):
            name = os.path.splitext(os.path.basename(shp))[0]
            if layer_lamina(name) != lam:
                continue
            if name in existing:
                continue
            prefix = name.rsplit("_", 1)[0]
            if prefix not in prefixes:
                continue  # el QGS no usa este tipo de capa por lámina
            # Hermano: mismo prefijo, otra lámina
            sibling = None
            for oname, olyr in existing.items():
                if (oname.rsplit("_", 1)[0] == prefix
                        and layer_lamina(oname) != lam):
                    sibling = olyr
                    break
            vl = QgsVectorLayer(shp, name, "ogr")
            if not vl.isValid():
                log("  WARNING: shape inválido: {}".format(shp))
                continue
            if sibling is not None:
                doc = QDomDocument()
                sibling.exportNamedStyle(doc)
                vl.importNamedStyle(doc)
            project.addMapLayer(vl, True)
            node = project.layerTreeRoot().findLayer(vl)
            if node:
                node.setItemVisibilityChecked(False)
            existing[name] = vl
            added.append(name)

    if added:
        log("Capas añadidas al proyecto: {}".format(", ".join(added)))
    return added


# ---------------------------------------------------------------------------
# Metadata
# ---------------------------------------------------------------------------

def load_metadata(distrito):
    path = os.path.join(META_DIR, "{}.json".format(distrito))
    if not os.path.exists(path):
        raise SystemExit("Metadata no encontrada: {}".format(path))
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# PyQGIS
# ---------------------------------------------------------------------------

def init_qgis():
    from qgis.core import QgsApplication
    qgs = QgsApplication([], False)
    qgs.initQgis()
    return qgs


def open_project(distrito):
    from qgis.core import QgsProject
    qgs_path = os.path.join(QGS_DIR, "{}.qgz".format(distrito))
    if not os.path.exists(qgs_path):
        raise SystemExit("Proyecto no encontrado: {}".format(qgs_path))
    project = QgsProject.instance()
    if not project.read(qgs_path):
        raise SystemExit("No se pudo leer el proyecto: {}".format(qgs_path))
    log("Proyecto abierto: {}".format(qgs_path))
    return project


def hide_non_shp_layers(project):
    """Oculta Google Satellite, io_rutas y cualquier capa no deseada."""
    from qgis.core import QgsMapLayer
    root = project.layerTreeRoot()
    hidden = []
    for layer in project.mapLayers().values():
        name = (layer.name() or "").lower()
        if any(h in name for h in HIDE_ALWAYS):
            node = root.findLayer(layer)
            if node:
                node.setItemVisibilityChecked(False)
            hidden.append(layer.name())
    if hidden:
        log("Capas ocultas: {}".format(", ".join(hidden)))


def apply_layer_visibility(project, distrito, lamina):
    """Solo capas de la lámina + capas distrito (sin sufijo de lámina)."""
    from qgis.core import QgsProject
    root = project.layerTreeRoot()
    lam = lamina.replace("-", "").upper()
    shown, hidden = [], []
    for layer in project.mapLayers().values():
        name = layer.name() or ""
        lname = name.lower()
        if any(h in lname for h in HIDE_ALWAYS):
            continue  # ya oculta
        cap_lam = layer_lamina(name)
        if cap_lam is None:
            # Capa distrito (m*, h*, e*, cl*, p*1010, etc.) -> visible
            visible = True
        else:
            visible = (cap_lam == lam)
        node = root.findLayer(layer)
        if node:
            node.setItemVisibilityChecked(visible)
        (shown if visible else hidden).append(name)
    log("Capas visibles ({}): {}".format(len(shown), ", ".join(sorted(shown))))
    if hidden:
        log("Capas ocultas por lámina ({}): {}".format(len(hidden), ", ".join(sorted(hidden))))


def lamina_extent(project, distrito, lamina):
    """BBox de Area_cuadrante de la lámina, con margen, en CRS del proyecto."""
    from qgis.core import (
        QgsVectorLayer,
        QgsRectangle,
        QgsCoordinateTransform,
        QgsProject,
    )
    lam = lamina.replace("-", "").upper()
    shp = os.path.join(SHP_DIR, distrito, "Area_cuadrante")
    # buscar c*_a1.shp (case-insensitive)
    matches = [
        p for p in glob.glob(os.path.join(shp, "c*_*.shp"))
        if layer_lamina(os.path.splitext(os.path.basename(p))[0]) == lam
    ]
    if not matches:
        raise SystemExit(
            "No se encontró shape de cuadrante para lámina {} en {}".format(lamina, shp))
    path = matches[0]
    vl = QgsVectorLayer(path, "extent_{}".format(lam), "ogr")
    if not vl.isValid():
        raise SystemExit("Shape inválido: {}".format(path))
    ext = vl.extent()  # en CRS de la capa (UTM)
    # Transformar a CRS del proyecto si difiere
    project_crs = project.crs()
    if vl.crs() != project_crs:
        xform = QgsCoordinateTransform(vl.crs(), project_crs, project)
        ext = xform.transformBoundingBox(ext)
    # Margen %
    w, h = ext.width(), ext.height()
    mx, my = w * MARGIN_PCT, h * MARGIN_PCT
    ext = QgsRectangle(ext.xMinimum() - mx, ext.yMinimum() - my,
                       ext.xMaximum() + mx, ext.yMaximum() + my)
    log("Extent {}: {:.0f},{:.0f} -> {:.0f},{:.0f}".format(
        lam, ext.xMinimum(), ext.yMinimum(), ext.xMaximum(), ext.yMaximum()))
    return ext


def load_layout(project):
    """Carga el template maestro como layout nuevo (reemplaza si existe).

    API QGIS 3.x: se crea un QgsPrintLayout vacío, se añade al manager y
    se usa QgsLayout.loadFromTemplate(document, context, clearExisting).
    """
    from qgis.PyQt.QtXml import QDomDocument
    from qgis.core import QgsPrintLayout, QgsReadWriteContext

    if not os.path.exists(QPT_PATH):
        raise SystemExit("Template no encontrado: {}".format(QPT_PATH))

    lm = project.layoutManager()
    # Quitar layout previo con el mismo nombre
    for lay in list(lm.layouts()):
        if lay.name() == LAYOUT_NAME:
            lm.removeLayout(lay)

    with open(QPT_PATH, encoding="utf-8") as f:
        xml = f.read()
    doc = QDomDocument()
    doc.setContent(xml)

    layout = QgsPrintLayout(project)
    layout.setName(LAYOUT_NAME)
    if not lm.addLayout(layout):
        raise SystemExit("addLayout devolvió False")

    context = QgsReadWriteContext()
    items, ok = layout.loadFromTemplate(doc, context, True)
    if not ok:
        raise SystemExit("loadFromTemplate devolvió ok=False")
    log("Layout cargado: {} ({} items)".format(LAYOUT_NAME, len(layout.items())))
    _fix_picture_paths(layout, project)
    return layout


def _fix_picture_paths(layout, project):
    """Rutas absolutas para las imágenes (firmas/icono).

    loadFromTemplate deja rutas relativas ('../VALORES ARANCELARIOS/...')
    que QGIS no resuelve contra el home del proyecto -> isMissingImage=True.
    Se convierten a absolutas usando el homePath del proyecto (QGS/).
    """
    from qgis.core import QgsLayoutItemPicture
    home = project.homePath() or os.path.dirname(project.fileName())
    fixed, missing = [], []
    for item in layout.items():
        if not isinstance(item, QgsLayoutItemPicture):
            continue
        pp = item.picturePath() or ""
        if not pp:
            missing.append("(vacío)")
            continue
        if not os.path.isabs(pp):
            abs_path = os.path.normpath(os.path.join(home, pp))
            item.setPicturePath(abs_path)
            pp = abs_path
        if os.path.exists(pp):
            fixed.append(os.path.basename(pp))
        else:
            missing.append(pp)
    if fixed:
        log("Imágenes resueltas: {}".format(", ".join(fixed)))
    if missing:
        log("WARNING imágenes no encontradas: {}".format(", ".join(missing)))


def set_label(layout, item_id, text):
    item = layout.itemById(item_id)
    if item is None:
        log("  WARNING: label no encontrado: {}".format(item_id))
        return False
    if not hasattr(item, "setText"):
        log("  WARNING: item {} no es label".format(item_id))
        return False
    item.setText(text)
    return True


def apply_labels(layout, meta, lamina_display):
    from qgis.core import QgsLayoutItemLabel  # noqa: F401 (type check opcional)
    pairs = [
        ("lbl_distrito", "DISTRITO: {}".format(meta["distrito"])),
        ("lbl_provincia", "PROVINCIA: {}".format(meta["provincia"])),
        ("lbl_departamento", "DEPARTAMENTO: {}".format(meta["departamento"])),
        ("lbl_zona_utm",
         "Sistema de Proyección UTM - Zona {}\nDatum WGS84".format(meta["zona_utm"])),
        ("lbl_escala", "Escala: {}".format(meta["escala"])),
        ("lbl_fecha", meta["fecha"]),
        ("lbl_resolucion", meta["resolucion"]),
        ("lbl_vigencia", "VIGENCIA: {}".format(meta["vigencia"])),
        ("lbl_lamina_actual", lamina_display),
    ]
    ok = 0
    for lid, text in pairs:
        if set_label(layout, lid, text):
            ok += 1
    log("Labels metadata: {}/{}".format(ok, len(pairs)))
    return ok


def apply_grid(layout, current_display, grid):
    """Escribe el grid 3x3 en lbl_grid_r{dr+1}c{dc+2}.

    Mapeo de offsets a ids del template:
      dr: +1 arriba -> r2, 0 centro -> r1, -1 abajo -> r0   (r = dr+1)
      dc: -1 izq    -> c1, 0 centro -> c2, +1 der  -> c3   (c = dc+2)
    """
    ok = 0
    for dr in (1, 0, -1):
        for dc in (-1, 0, 1):
            slot = "lbl_grid_r{}c{}".format(dr + 1, dc + 2)
            text = grid.get((dr, dc)) or ""
            # Centro: forzar lámina actual aunque compute_grid falle
            if dr == 0 and dc == 0:
                text = current_display
            if set_label(layout, slot, text):
                ok += 1
    log("Grid 3x3: {}/9 slots".format(ok))
    return ok


def set_map_extent(layout, extent):
    from qgis.core import QgsLayoutItemMap
    main_map = None
    for item in layout.items():
        if isinstance(item, QgsLayoutItemMap):
            # rect() en mm; el mapa principal es el más ancho
            if main_map is None or item.rect().width() > main_map.rect().width():
                main_map = item
    if main_map is None:
        log("WARNING: no se encontró item Map en el layout")
        return False
    main_map.setExtent(extent)
    # Asegurar que sigue al proyecto (no layer set fijo)
    try:
        main_map.setKeepLayerSet(False)
    except Exception:
        pass
    log("Map extent seteado (id={!r}, rect w={:.1f}mm)".format(
        main_map.id() or "", main_map.rect().width()))
    return True


def export_pdf(layout, distrito, lamina):
    from qgis.core import QgsLayoutExporter
    if not os.path.isdir(OUT_DIR):
        os.makedirs(OUT_DIR)
    lam = lamina.replace("-", "").upper()
    out_path = os.path.join(OUT_DIR, "{}_{}.pdf".format(distrito, lam))
    exporter = QgsLayoutExporter(layout)
    settings = QgsLayoutExporter.PdfExportSettings()
    settings.dpi = 300
    result = exporter.exportToPdf(out_path, settings)
    # ExportResult: 0 = Success
    if int(result) != 0:
        log("ERROR exportToPdf result={}".format(result))
        return None
    log("PDF: {}".format(out_path))
    return out_path


# ---------------------------------------------------------------------------
# Pipeline por lámina
# ---------------------------------------------------------------------------

def exportar_lamina(project, distrito, meta, lamina):
    lam_display = display_lamina(lamina)
    log("\n=== {} lámina {} ({}) ===".format(distrito, lamina, lam_display))

    ensure_lamina_layers(project, distrito, lamina)
    apply_layer_visibility(project, distrito, lamina)
    extent = lamina_extent(project, distrito, lamina)

    layout = load_layout(project)
    apply_labels(layout, meta, lam_display)

    laminas = detect_laminas(distrito)
    grid = compute_grid(lamina, laminas)
    apply_grid(layout, lam_display, grid)

    set_map_extent(layout, extent)
    return export_pdf(layout, distrito, lamina)


def main():
    parser = argparse.ArgumentParser(
        description="Exporta planos arancelarios a PDF (QGIS/PyQGIS)")
    parser.add_argument("--distrito", required=True,
                        help="Nombre de distrito (carpeta en QGS/ y SHP/)")
    parser.add_argument("--lamina", default=None,
                        help="Lámina (ej: A1, B2). Ignorada con --todas")
    parser.add_argument("--todas", action="store_true",
                        help="Exporta todas las láminas del distrito")
    parser.add_argument("--listar", action="store_true",
                        help="Lista láminas disponibles y sale")
    args = parser.parse_args()

    distrito = args.distrito.upper()
    laminas = detect_laminas(distrito)
    if not laminas:
        raise SystemExit(
            "No hay láminas en {}/Area_cuadrante".format(
                os.path.join(SHP_DIR, distrito)))

    if args.listar:
        print("Láminas de {}: {}".format(distrito, ", ".join(laminas)))
        return 0

    if args.todas:
        targets = laminas
    elif args.lamina:
        lam = args.lamina.replace("-", "").upper()
        if lam not in laminas:
            raise SystemExit(
                "Lámina {} no existe. Disponibles: {}".format(
                    args.lamina, ", ".join(laminas)))
        targets = [lam]
    else:
        raise SystemExit("Use --lamina X o --todas (o --listar)")

    meta = load_metadata(distrito)
    qgs_app = init_qgis()
    try:
        project = open_project(distrito)
        hide_non_shp_layers(project)
        results = []
        for lam in targets:
            path = exportar_lamina(project, distrito, meta, lam)
            results.append(path)
        ok = sum(1 for p in results if p)
        log("\nListo: {}/{} PDFs".format(ok, len(results)))
        return 0 if ok == len(results) else 1
    finally:
        from qgis.core import QgsApplication
        QgsApplication.exitQgis()


if __name__ == "__main__":
    sys.exit(main())
