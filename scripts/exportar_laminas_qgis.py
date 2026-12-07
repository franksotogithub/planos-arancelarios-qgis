# -*- coding: utf-8 -*-
"""Exporta planos arancelarios a PDF usando QGIS (PyQGIS headless).

Datos desde UN GeoPackage (data/planos_qgis.gpkg):
  - Todos los distritos migrados desde SHP en un solo archivo
  - Filtros por ubigeo/lamina via subset strings
  - Vecinos (metadata.vecinos) visibles como alrededores
  - Extent de la lámina desde area_cuadrante

Flujo:
  1. Abre QGS/{distrito}.qgz (CRS + config) y oculta todo lo que no sea GPKG
  2. Detecta láminas desde el GPKG (area_cuadrante WHERE ubigeo)
  3. Carga capas del GPKG con estilo copiado del SHP equivalente + subsets
  4. Carga PLANO_ARANCELARIO.qpt, setea labels + grid 3x3
  5. Centra mapa en bbox de la lámina, exporta PDF

Uso (vía exportar.cmd):
  exportar.cmd --distrito HUANCAYO --lamina A1
  exportar.cmd --distrito HUANCAYO --todas
"""
from __future__ import print_function

import argparse
import json
import os
import re
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SCRIPT_DIR)
QGS_DIR = os.path.join(ROOT, "QGS")
QPT_PATH = os.path.join(ROOT, "FORMATOS", "PLANO_ARANCELARIO.qpt")
META_DIR = os.path.join(ROOT, "metadata")
DATA_DIR = os.path.join(ROOT, "data")
OUT_DIR = os.path.join(ROOT, "salida")
GPKG_PATH = os.path.join(DATA_DIR, "planos_qgis.gpkg")

# Evitar FutureWarning de GDAL 3.x sobre UseExceptions
try:
    from osgeo import ogr as _ogr0
    _ogr0.DontUseExceptions()
except Exception:
    pass

LAYOUT_NAME = "PLANO_ARANCELARIO"
HIDE_ALWAYS = ("google satellite", "io_recorrido")
MARGIN_PCT = 0.05

# GPKG FC -> predicate para encontrar capa SHP del QGS cuyo estilo copiar
# (el QGS trae capas SHP con nombres c120_a1, m1201010, etc.)
def _is_lamina_layer(name):
    return layer_lamina(name) is not None


FC_STYLE_PRED = {
    "area_cuadrante": lambda n: _is_lamina_layer(n) and n.startswith("c"),
    "area_empalme": lambda n: _is_lamina_layer(n) and n.startswith("e"),
    "equipamiento": lambda n: not _is_lamina_layer(n) and n.startswith("e"),
    "pto_cuadrante": lambda n: _is_lamina_layer(n) and n.startswith("p"),
    "area_verde": lambda n: not _is_lamina_layer(n) and n.startswith("p"),
    "coord_xy": lambda n: _is_lamina_layer(n) and n.startswith("v"),
    "coord_xy_pt": lambda n: _is_lamina_layer(n) and n.startswith("m"),
    "manzanas": lambda n: not _is_lamina_layer(n) and n.startswith("m"),
    "asentamiento": lambda n: n.startswith("h"),
    "capa_auxiliar": lambda n: n.startswith("cl"),
    "capa_rural": lambda n: n.startswith("r"),
    "capa_zonifica": lambda n: n.startswith(("t", "z")),
    "capa_zonifica_poly": lambda n: n.startswith(("t", "z")),
    "limite_distri": lambda n: "limite" in n.lower(),
    "arancel": lambda n: n.lower() == "arancel",
    "arancel_etiqueta": lambda n: "etiqueta" in n.lower(),
}


def log(msg):
    print(msg)
    sys.stdout.flush()


# ---------------------------------------------------------------------------
# GPKG helpers (archivo único data/planos_qgis.gpkg)
# ---------------------------------------------------------------------------

def gpkg_path(distrito=None):
    """Ruta al GPKG único. distrito se ignora (mantenido por compatibilidad)."""
    return GPKG_PATH


def load_metadata(distrito):
    path = os.path.join(META_DIR, "{}.json".format(distrito))
    if not os.path.exists(path):
        raise SystemExit("Metadata no encontrada: {}".format(path))
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def detect_laminas(distrito):
    """Láminas del distrito desde el GPKG (area_cuadrante WHERE ubigeo)."""
    from osgeo import ogr

    gpkg = gpkg_path(distrito)
    if not os.path.exists(gpkg):
        raise SystemExit("GPKG no encontrado: {} (ejecute migrar.cmd)".format(gpkg))
    meta = load_metadata(distrito)
    ubigeo = meta["ubigeo"]

    ds = ogr.Open(gpkg)
    if ds is None:
        raise SystemExit("No se pudo abrir " + gpkg)
    lyr = ds.GetLayerByName("area_cuadrante")
    if lyr is None:
        ds = None
        return []
    laminas = set()
    lyr.SetAttributeFilter("ubigeo = '{}'".format(ubigeo))
    for f in lyr:
        try:
            v = f.GetField("lamina")
        except Exception:
            v = None
        if v:
            laminas.add(str(v).upper())
    lyr.SetAttributeFilter(None)
    ds = None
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
    """
    clean = current.replace("-", "").upper()
    available_clean = {a.replace("-", "").upper() for a in available}
    available_clean.add(clean)

    m = re.match(r"^([A-Z]+)(\d+)$", clean)
    if not m:
        return {}
    col_letter, row_num = m.group(1), int(m.group(2))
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
    """Si el nombre termina en _A1/_b2 -> código de lámina; si no None."""
    m = re.search(r"_([A-Za-z]+\d+)$", name or "")
    if m:
        return m.group(1).upper()
    return None


# ---------------------------------------------------------------------------
# PyQGIS — proyecto y capas GPKG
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


def hide_non_gpkg_layers(project):
    """Oculta todo lo que no sea una capa del GPKG (SHPs viejos, Satellite, io_recorrido)."""
    root = project.layerTreeRoot()
    hidden = []
    for layer in project.mapLayers().values():
        src = layer.source() or ""
        if ".gpkg" in src and "|layername=" in src:
            continue  # capa GPKG -> no tocar
        node = root.findLayer(layer)
        if node:
            node.setItemVisibilityChecked(False)
        hidden.append(layer.name())
    if hidden:
        log("Capas ocultas (SHP/otros): {}".format(", ".join(sorted(hidden))))


def _build_style_map(project):
    """Mapea FC del GPKG -> QDomDocument de estilo copiado del SHP del QGS."""
    from qgis.PyQt.QtXml import QDomDocument

    style_map = {}
    layers = list(project.mapLayers().values())
    for fc, pred in FC_STYLE_PRED.items():
        for lyr in layers:
            name = lyr.name() or ""
            if ".gpkg" in (layer_src(lyr) or ""):
                continue
            try:
                if pred(name):
                    doc = QDomDocument()
                    lyr.exportNamedStyle(doc)
                    style_map[fc] = doc
                    break
            except Exception:
                continue
    return style_map


def layer_src(lyr):
    try:
        return lyr.source() or ""
    except Exception:
        return ""


def load_gpkg_layers(project, distrito, lamina):
    """Carga/actualiza capas del GPKG único con subset por lámina + vecinos.

    Reglas de subset (GPKG único con todos los distritos):
      - capas con campo lamina: (ubigeo=dist AND lamina=lam) OR ubigeo IN (vecinos)
        (propia filtrada por lámina; vecinos visibles = alrededores)
      - capas sin lamina (manzanas, etc.): ubigeo=dist OR ubigeo IN (vecinos)
    """
    from qgis.core import QgsVectorLayer
    from osgeo import gdal

    gpkg = gpkg_path()
    if not os.path.exists(gpkg):
        raise SystemExit("GPKG no encontrado: {} (ejecute migrar.cmd)".format(gpkg))
    meta = load_metadata(distrito)
    ubigeo = meta["ubigeo"]
    lam = lamina.replace("-", "").upper()
    vecinos = meta.get("vecinos") or []
    vecinos = [v.upper() for v in vecinos if v.upper() != ubigeo]

    # Lista SQL de ubigeos visibles: distrito actual + vecinos
    visibles = [ubigeo] + vecinos
    in_list = ", ".join("'{}'".format(v) for v in visibles)

    style_map = _build_style_map(project)
    existing = {l.name(): l for l in project.mapLayers().values()}

    # Descubrir FCs del GPKG
    from osgeo import ogr
    ds = ogr.Open(gpkg)
    fc_names = [ds.GetLayer(i).GetName() for i in range(ds.GetLayerCount())]
    ds = None

    # Silenciar ruido SQLite de GDAL al combinar subset+leyenda (no fatal)
    gdal.PushErrorHandler("CPLQuietErrorHandler")
    shown = []
    try:
        for fc in fc_names:
            if fc in existing and ".gpkg" in layer_src(existing[fc]):
                vl = existing[fc]
            else:
                uri = "{}|layername={}".format(gpkg, fc)
                vl = QgsVectorLayer(uri, fc, "ogr")
                if not vl.isValid():
                    log("  WARNING: capa inválida en GPKG: {}".format(fc))
                    continue
                # estilo desde SHP equivalente
                if fc in style_map:
                    try:
                        vl.importNamedStyle(style_map[fc])
                    except Exception:
                        pass
                project.addMapLayer(vl, True)
                existing[fc] = vl

            # subset
            has_lamina = vl.fields().indexOf("lamina") >= 0
            if has_lamina:
                subset = "(ubigeo = '{u}' AND lamina = '{l}') OR ubigeo IN ({vis})".format(
                    u=ubigeo, l=lam, vis=in_list
                )
            else:
                subset = "ubigeo IN ({vis})".format(vis=in_list)
            try:
                vl.setSubsetString(subset)
            except Exception:
                pass

            node = project.layerTreeRoot().findLayer(vl)
            if node:
                node.setItemVisibilityChecked(True)
            shown.append(fc)
    finally:
        gdal.PopErrorHandler()

    log("Capas GPKG visibles ({}): {}".format(len(shown), ", ".join(sorted(shown))))
    if vecinos:
        log("Vecinos visibles: {}".format(", ".join(vecinos)))
    return shown


def lamina_extent(project, distrito, lamina):
    """BBox de area_cuadrante del distrito+lámina, con margen, en CRS del proyecto."""
    from qgis.core import (
        QgsVectorLayer,
        QgsRectangle,
        QgsCoordinateTransform,
    )

    gpkg = gpkg_path(distrito)
    meta = load_metadata(distrito)
    ubigeo = meta["ubigeo"]
    lam = lamina.replace("-", "").upper()

    uri = "{}|layername=area_cuadrante".format(gpkg)
    vl = QgsVectorLayer(uri, "extent_{}".format(lam), "ogr")
    if not vl.isValid():
        raise SystemExit("No se pudo abrir area_cuadrante de " + gpkg)
    vl.setSubsetString("ubigeo = '{}' AND lamina = '{}'".format(ubigeo, lam))
    ext = vl.extent()
    if ext.isEmpty() or ext.width() == 0:
        raise SystemExit(
            "Sin datos en area_cuadrante para {} {}".format(distrito, lamina))

    project_crs = project.crs()
    if vl.crs() != project_crs:
        xform = QgsCoordinateTransform(vl.crs(), project_crs, project)
        ext = xform.transformBoundingBox(ext)

    w, h = ext.width(), ext.height()
    mx, my = w * MARGIN_PCT, h * MARGIN_PCT
    ext = QgsRectangle(ext.xMinimum() - mx, ext.yMinimum() - my,
                       ext.xMaximum() + mx, ext.yMaximum() + my)
    log("Extent {}: {:.0f},{:.0f} -> {:.0f},{:.0f}".format(
        lam, ext.xMinimum(), ext.yMinimum(), ext.xMaximum(), ext.yMaximum()))
    return ext


# ---------------------------------------------------------------------------
# Layout (QPT) — sin cambios respecto a la versión SHP
# ---------------------------------------------------------------------------

def load_layout(project):
    """Carga el template maestro como layout nuevo (reemplaza si existe)."""
    from qgis.PyQt.QtXml import QDomDocument
    from qgis.core import QgsPrintLayout, QgsReadWriteContext

    if not os.path.exists(QPT_PATH):
        raise SystemExit("Template no encontrado: {}".format(QPT_PATH))

    lm = project.layoutManager()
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

    loadFromTemplate deja rutas relativas que QGIS no resuelve ->
    isMissingImage=True; sin este fix las firmas no salen en el PDF.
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
    """Escribe el grid 3x3 en lbl_grid_r{dr+1}c{dc+2}."""
    ok = 0
    for dr in (1, 0, -1):
        for dc in (-1, 0, 1):
            slot = "lbl_grid_r{}c{}".format(dr + 1, dc + 2)
            text = grid.get((dr, dc)) or ""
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
            if main_map is None or item.rect().width() > main_map.rect().width():
                main_map = item
    if main_map is None:
        log("WARNING: no se encontró item Map en el layout")
        return False
    main_map.setExtent(extent)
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

    load_gpkg_layers(project, distrito, lamina)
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
        description="Exporta planos arancelarios a PDF (QGIS/PyQGIS + GeoPackage)")
    parser.add_argument("--distrito", required=True,
                        help="Nombre de distrito (QGS/ y data/)")
    parser.add_argument("--lamina", default=None,
                        help="Lámina (ej: A1, B2). Ignorada con --todas")
    parser.add_argument("--todas", action="store_true",
                        help="Exporta todas las láminas del distrito")
    parser.add_argument("--listar", action="store_true",
                        help="Lista láminas disponibles y sale")
    args = parser.parse_args()

    distrito = args.distrito.upper()
    gpkg = gpkg_path(distrito)
    if not os.path.exists(gpkg):
        raise SystemExit(
            "GPKG no encontrado: {}\nEjecute: scripts\\migrar.cmd --distrito {}".format(
                gpkg, distrito))

    laminas = detect_laminas(distrito)
    if not laminas:
        raise SystemExit(
            "No hay láminas en {} (area_cuadrante vacío para el ubigeo)".format(gpkg))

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
        hide_non_gpkg_layers(project)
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
