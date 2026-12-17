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
GPKG_POR_DISTRITO_DIR = os.path.join(DATA_DIR, "por_distrito")

# Modo GPKG: "single" (único) o "por_distrito" (un GPKG por distrito)
# Benchmark 62 distritos: por-distrito es 13.9% más rápido en export PDF
GPKG_MODE = "por_distrito"

# Pines OGR al GPKG (los GPKGs están en journal_mode=WAL; sin un handle abierto
# que mantenga vivo el ciclo -wal/-shm, los providers de QGIS fallan con
# "unable to open database file" al crear varias capas sobre el mismo archivo).
# Uno por archivo: propio + GPKGs de los vecinos.
_GPKG_PINS = {}


def _pin_gpkg(gpkg):
    """Fija journal_mode=WAL y mantiene un dataset OGR abierto (pin) del GPKG.

    Con journal_mode=DELETE, GDAL abre en "nolock" (sin locks) y el labeling
    falla silenciosamente -> PDF sin números de cuadrante/labels del mapa.
    Con WAL los opens nolock fallan y GDAL usa la ruta con locks -> correcto.
    Idempotente: si ya está pineado, no hace nada.
    """
    from osgeo import ogr
    if gpkg in _GPKG_PINS and _GPKG_PINS[gpkg] is not None:
        return
    try:
        import sqlite3
        con = sqlite3.connect(gpkg, timeout=10)
        con.execute("PRAGMA journal_mode=WAL")
        con.close()
    except Exception as e:
        log("  WARNING: no se pudo fijar journal_mode=WAL ({}): {}".format(
            gpkg, e))
    _GPKG_PINS[gpkg] = ogr.Open(gpkg)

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
    # OJO: en SHP/Coord_xy, m120_* = PolyLine (coord_xy) y v120_* = Point
    # (coord_xy_pt). Estaban invertidos y ambas FC caian en estilo neutro gris.
    "coord_xy": lambda n: _is_lamina_layer(n) and n.startswith("m"),
    "coord_xy_pt": lambda n: _is_lamina_layer(n) and n.startswith("v"),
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
    """Ruta al GPKG. Si GPKG_MODE=por_distrito, retorna data/por_distrito/{distrito}.gpkg."""
    if GPKG_MODE == "por_distrito" and distrito:
        return os.path.join(GPKG_POR_DISTRITO_DIR, "{}.gpkg".format(distrito))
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


def layer_src(lyr):
    try:
        return lyr.source() or ""
    except Exception:
        return ""


def _src_es_fc(src, uri):
    """True si el source de una capa apunta exactamente a esa URI de GPKG.

    Match del token layername exacto: un startswith simple confundiría
    `|layername=coord_xy` con `|layername=coord_xy_pt`. El sufijo `|...`
    (p. ej. `|subset=...` que QGIS agrega al source) se acepta.
    """
    return src == uri or src.startswith(uri + "|")


def _fc_geom_types(gpkg):
    """{fc: qgs geometry type} (0=punto, 1=línea, 2=polígono) desde el GPKG."""
    from osgeo import ogr
    ds = ogr.Open(gpkg)
    out = {}
    for i in range(ds.GetLayerCount()):
        lyr = ds.GetLayer(i)
        t = ogr.GT_Flatten(lyr.GetGeomType())
        if t == ogr.wkbPoint:
            out[lyr.GetName()] = 0
        elif t == ogr.wkbLineString:
            out[lyr.GetName()] = 1
        elif t == ogr.wkbPolygon:
            out[lyr.GetName()] = 2
        else:
            out[lyr.GetName()] = None
    ds = None
    return out


def _qgs_layer_for_fc(project, fc, pred, geom, used_ids):
    """Capa del QGS (SHP, aún sin reapuntar) cuyo predicado matchea la FC
    y cuyo tipo de geometría coincide. None si no hay."""
    if pred is None or geom is None:
        return None
    for lyr in project.mapLayers().values():
        if lyr.id() in used_ids:
            continue
        src = layer_src(lyr)
        if ".gpkg" in src:
            continue
        try:
            if lyr.geometryType() != geom:
                continue
            if pred(lyr.name() or ""):
                return lyr
        except Exception:
            continue
    return None


def load_gpkg_layers(project, distrito, lamina):
    """Carga capas del GPKG por-distrito re-apuntando las capas del QGS.

    Estrategia (respeta estilos y labels del QGS):
      1. Si ya existe una capa apuntando a la FC -> solo actualizar subset.
      2. Si existe capa del QGS cuyo predicado (FC_STYLE_PRED) matchea la FC
         y su geometría coincide -> capa nueva GPKG con renderer y labeling
         CLONADOS de la capa del QGS (clone()).
      3. Si no hay equivalente en el QGS -> la FC NO se muestra (el QGS es
         la referencia; nada de estilo neutro gris).
      4. Ademas, en modo por_distrito se crean capas extra con las FCs
         visibles de los GPKGs de los vecinos (mismo estilo clonado,
         subset ubigeo del vecino) para dibujar el alrededor.

    Subsets:
      - con campo lamina: (ubigeo=dist AND (lamina=lam OR lamina='' OR lamina IS NULL))
        [OR ubigeo IN (vecinos)]   (vecinos = UBIGEOS resueltos desde
        metadata/{VECINO}.json; en metadata vienen como nombres)
        El distrito propio NUNCA entra en el IN: anularia el filtro de lamina
        y se dibujarian lineas de otras laminas en el extent.
        Las features con lamina='' son distritales (manzanas, capa_*, ...) y
        deben mostrarse completas.
      - sin lamina: ubigeo IN (dist, vecinos)
    """
    from qgis.core import QgsVectorLayer
    from osgeo import gdal

    gpkg = gpkg_path(distrito)
    if not os.path.exists(gpkg):
        raise SystemExit("GPKG no encontrado: {} (ejecute migrar.cmd)".format(gpkg))
    meta = load_metadata(distrito)
    ubigeo = meta["ubigeo"]
    lam = lamina.replace("-", "").upper()

    # Vecinos: en metadata/*.json son NOMBRES ("MANCORA") pero el subset
    # compara contra el campo ubigeo ("200706") -> resolver nombre->ubigeo
    # via metadata/{VECINO}.json (si falta, se omite con warning).
    # Se guardan (nombre, ubigeo): el nombre para la ruta del GPKG
    # (data/por_distrito/{NOMBRE}.gpkg) y el ubigeo para los subsets.
    vecinos_res = []
    for v in [v.upper() for v in (meta.get("vecinos") or [])
              if v.upper() != ubigeo]:
        try:
            vu = load_metadata(v)["ubigeo"]
            if vu and vu != ubigeo:
                vecinos_res.append((v, vu))
        except SystemExit:
            log("  WARNING: sin metadata para el vecino {} (omitido)".format(v))
    vecinos = [vu for _, vu in vecinos_res]
    # Lista SQL de ubigeos visibles: distrito actual + vecinos
    visibles = [ubigeo] + vecinos
    in_list = ", ".join("'{}'".format(v) for v in visibles)

    # Descubrir FCs del GPKG + geometrías
    from osgeo import ogr

    # WAL + pin del GPKG propio (ver _pin_gpkg)
    _pin_gpkg(gpkg)

    ds = ogr.Open(gpkg)
    fc_names = [ds.GetLayer(i).GetName() for i in range(ds.GetLayerCount())]
    ds = None
    fc_geoms = _fc_geom_types(gpkg)

    root = project.layerTreeRoot()
    used_ids = set()
    shown, repointed, ocultas = [], [], []

    # Silenciar ruido SQLite de GDAL al combinar subset+leyenda (no fatal)
    gdal.PushErrorHandler("CPLQuietErrorHandler")
    try:
        for fc in fc_names:
            uri = "{}|layername={}".format(gpkg, fc)
            vl = None

            # 1) ¿alguna capa ya apunta a esta FC del GPKG PROPIO?
            #    (match exacto del token layername; ver _src_es_fc)
            prefijo = "{}|layername={}".format(gpkg, fc)
            for lyr in project.mapLayers().values():
                if _src_es_fc(layer_src(lyr), prefijo):
                    vl = lyr
                    break

            # 2) capa nueva GPKG con renderer/labeling CLONADOS del QGS.
            #    (setDataSource conserva el renderer pero deja los providers
            #    de label con índices de campo obsoletos -> no dibuja labels;
            #    importNamedStyle no aplica el símbolo. El clone funciona.)
            if vl is None:
                cand = _qgs_layer_for_fc(
                    project, fc, FC_STYLE_PRED.get(fc),
                    fc_geoms.get(fc), used_ids)
                if cand is not None:
                    nl = QgsVectorLayer(uri, fc, "ogr")
                    ok = nl.isValid()
                    if ok:
                        try:
                            nl.setRenderer(cand.renderer().clone())
                        except Exception:
                            ok = False  # sin renderer fiable -> no se muestra
                    if ok:
                        lbl = cand.labeling()
                        if lbl is not None:
                            try:
                                nl.setLabeling(lbl.clone())
                                nl.setLabelsEnabled(cand.labelsEnabled())
                            except Exception:
                                pass
                        project.addMapLayer(nl, True)
                        vl = nl
                        repointed.append("{}<-{}".format(fc, cand.name()))
                        used_ids.add(cand.id())

            # 3) sin capa equivalente en el QGS -> la FC NO se muestra.
            #    El QGS es la referencia: capas ausentes alla (capa_zonifica,
            #    capa_zonifica_poly, area_empalme, capa_rural, coord_xy lineas)
            #    salian con estilo neutro gris: "manzanas" grises y puntos
            #    grises que no van en el plano.
            if vl is None:
                ocultas.append(fc)
                continue

            used_ids.add(vl.id())

            # subset por lámina/ubigeo
            #   OJO: el distrito propio NO va en el IN (bug: anulaba el filtro
            #   de lamina y entraban lineas de otras laminas en el extent).
            has_lamina = vl.fields().indexOf("lamina") >= 0
            if has_lamina:
                subset = ("(ubigeo = '{u}' AND (lamina = '{l}' OR lamina = '' "
                          "OR lamina IS NULL))").format(u=ubigeo, l=lam)
                if vecinos:
                    subset += " OR ubigeo IN ({vec})".format(
                        vec=", ".join("'{}'".format(v) for v in vecinos))
            else:
                subset = "ubigeo IN ({vis})".format(vis=in_list)
            try:
                vl.setSubsetString(subset)
            except Exception:
                pass

            node = root.findLayer(vl)
            if node:
                node.setItemVisibilityChecked(True)
            shown.append(fc)
    finally:
        gdal.PopErrorHandler()

    # 4) Capas de los GPKGs de los vecinos (alrededores).
    #    En modo por_distrito los datos del vecino NO están en el GPKG propio:
    #    se crea una capa extra por FC visible, con el MISMO estilo clonado y
    #    subset solo por ubigeo del vecino (alrededores sin filtro de lámina).
    #    En modo single los rows del vecino ya están en el archivo y entran
    #    por el "OR ubigeo IN (vecinos)" del subset de arriba.
    shown_vec = []
    if vecinos_res and GPKG_MODE == "por_distrito":
        for vnom, vu in vecinos_res:
            vg = os.path.join(GPKG_POR_DISTRITO_DIR, "{}.gpkg".format(vnom))
            if not os.path.exists(vg):
                log("  WARNING: GPKG del vecino {} no encontrado: {}".format(
                    vnom, vg))
                continue
            _pin_gpkg(vg)
            vds = ogr.Open(vg)
            vfc_names = [vds.GetLayer(i).GetName()
                         for i in range(vds.GetLayerCount())]
            vds = None
            for fc in list(shown):
                if fc not in vfc_names:
                    continue
                uri_v = "{}|layername={}".format(vg, fc)
                vl_v = None
                for lyr in project.mapLayers().values():
                    if _src_es_fc(layer_src(lyr), uri_v):
                        vl_v = lyr
                        break
                if vl_v is None:
                    # estilo: clone de la capa propia equivalente
                    propias = [l for l in project.mapLayers().values()
                               if _src_es_fc(
                                   layer_src(l),
                                   "{}|layername={}".format(gpkg, fc))]
                    if not propias:
                        continue
                    nl = QgsVectorLayer(uri_v, "{}_{}".format(fc, vu), "ogr")
                    if not nl.isValid():
                        continue
                    try:
                        nl.setRenderer(propias[0].renderer().clone())
                    except Exception:
                        continue
                    lbl = propias[0].labeling()
                    if lbl is not None:
                        try:
                            nl.setLabeling(lbl.clone())
                            nl.setLabelsEnabled(propias[0].labelsEnabled())
                        except Exception:
                            pass
                    project.addMapLayer(nl, True)
                    vl_v = nl
                try:
                    vl_v.setSubsetString("ubigeo = '{}'".format(vu))
                except Exception:
                    pass
                node = root.findLayer(vl_v)
                if node:
                    node.setItemVisibilityChecked(True)
                shown_vec.append("{}({})".format(fc, vu))

    log("Capas GPKG visibles ({}): {}".format(len(shown), ", ".join(sorted(shown))))
    if shown_vec:
        log("Capas de vecinos ({}): {}".format(
            len(shown_vec), ", ".join(sorted(shown_vec))))
    if repointed:
        log("Estilos QGS clonados ({}): {}".format(
            len(repointed), ", ".join(sorted(repointed))))
    if ocultas:
        log("Capas ocultas - sin equivalente en el QGS ({}): {}".format(
            len(ocultas), ", ".join(sorted(ocultas))))
    if vecinos:
        log("Vecinos (ubigeos): {}".format(", ".join(vecinos)))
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

def _diag_labels(project, extent):
    """DIAG_LABELS=1: tras exportar, renderiza el mapa y cuenta píxeles
    amarillos (números de cuadrante) + estado de labeling por capa."""
    try:
        from qgis.core import QgsMapSettings, QgsMapRendererParallelJob
        from qgis.PyQt.QtCore import QSize
        from PIL import Image
    except Exception as e:
        log("DIAG: imports fallaron: {}".format(e))
        return
    layers = [l for l in project.mapLayers().values()
              if ".gpkg" in layer_src(l)]
    for l in layers:
        lbl = l.labeling()
        if lbl is not None:
            log("DIAG layer {:18s} labeling={:32s} enabled={}".format(
                l.name(), type(lbl).__name__, l.labelsEnabled()))
    ms = QgsMapSettings()
    ms.setOutputSize(QSize(1200, 1000))
    ms.setExtent(extent)
    ms.setDestinationCrs(project.crs())
    ms.setLayers(layers)
    job = QgsMapRendererParallelJob(ms)
    job.start()
    job.waitForFinished()
    import tempfile
    png = os.path.join(tempfile.gettempdir(), "diag_labels_map.png")
    job.renderedImage().save(png)
    img = Image.open(png).convert("RGB")
    amarillo = sum(1 for r, g, b in img.getdata()
                   if r > 210 and g > 200 and 90 < b < 180)
    log("DIAG map amarillo={}".format(amarillo))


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
    out = export_pdf(layout, distrito, lamina)
    if os.environ.get("DIAG_LABELS"):
        _diag_labels(project, extent)
    return out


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
    parser.add_argument("--gpkg-mode", choices=["single", "por_distrito"],
                        default="por_distrito",
                        help="Modo GPKG: por_distrito (default, más rápido) o single (único)")
    args = parser.parse_args()

    global GPKG_MODE
    GPKG_MODE = args.gpkg_mode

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
        global _GPKG_PINS
        _GPKG_PINS.clear()
        from qgis.core import QgsApplication
        QgsApplication.exitQgis()


if __name__ == "__main__":
    sys.exit(main())
