# -*- coding: utf-8 -*-
"""Automatiza MARCA / MARCA_V en manzanas (frentes) y agrega VAL_V2027 si falta.

Reglas de negocio (labels del QGS sobre manzanas):
  - MARCA   -> etiqueta de VALOR (rule filter "MARCA" != 2)
  - MARCA_V -> etiqueta de NOMBRE de via (rule filter "MARCA_V" != 2)

Emparejamiento de frentes enfrentados (mismo eje vial, lados A/B con rangos
proyectados solapados), referencia: asignar_marca() de
planos-arancelarios/scripts/crear_vias_desde_aranceles.py:

  MARCA:
    VAL_V2027 iguales y != 0  -> lado A = 1 (muestra), lado B = 2
                                (2 = "ocultar: el valor de arancel del frente
                                es igual al del frente enfrentado")
    valores distintos         -> 3 y 3
    sin eje cercano           -> 3
    valor 0 / NULL            -> NULL (sin etiqueta de valor)
  MARCA_V:
    TIPO+NOMBRE iguales (NOMBRE valido) -> A = 1, B = 2
    distintos / sin par                -> 3
    sin eje                            -> 3
    sin nombre (NULL / vacio / "S/N")  -> NULL

Notas tecnicas:
  - Los ejes de la GDB pueden venir fragmentados (p.ej. RICARDO PALMA con
    15k piezas): se fusionan con unaryUnion + lineMerge antes de emparejar.
  - Se escribe en el SHP (DBF, update in-place) y en el GPKG por-distrito
    (sqlite UPDATE por fid), asi un rebuild desde SHP no pierde los valores.
  - VAL_V2027: los QGS etiquetan con ese campo pero solo lo tienen
    HUANCAYO/LAGUNAS/PUCYURA; se agrega copiando VAL_V2026 donde falte.

Correr con el Python de QGIS (osgeo + qgis.core):
  scripts\\marcar_frentes.py --distrito "RICARDO PALMA"
  scripts\\marcar_frentes.py --add-val-2027 --all
  python-qgis-ltr.bat scripts\\marcar_frentes.py --distrito CANTA
"""
from __future__ import print_function

import argparse
import glob
import os
import re
import sqlite3
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SCRIPT_DIR)
SHP_DIR = os.path.join(ROOT, "SHP")
META_DIR = os.path.join(ROOT, "metadata")
GPKG_DIR = os.path.join(ROOT, "data", "por_distrito")
GDB_ROOT = r"D:\proyectos\planos-arancelarios\data\gdb_por_ubigeo"

VAL_SRC = "VAL_V2026"   # origen de la copia
VAL_DST = "VAL_V2027"   # campo que usan los QGS para etiquetar
DIST_EJE_MAX = 50.0     # metros: frente sin eje cercano -> MARCA=3


def log(msg):
    print(msg)
    sys.stdout.flush()


def load_meta(distrito):
    path = os.path.join(META_DIR, "{}.json".format(distrito))
    if not os.path.exists(path):
        raise SystemExit("Metadata no encontrada: {}".format(path))
    with open(path, encoding="utf-8") as f:
        import json
        return json.load(f)


def manzanas_shp(distrito):
    """Primer .shp de SHP/{DIST}/Manzanas (None si no hay)."""
    hits = glob.glob(os.path.join(SHP_DIR, distrito, "Manzanas", "*.shp"))
    return hits[0] if hits else None


# ---------------------------------------------------------------------------
# VAL_V2027 (SHP via OGR update / GPKG via sqlite)
# ---------------------------------------------------------------------------

def ensure_val_shp(shp_path):
    """Agrega VAL_V2027 (copia de VAL_V2026) al DBF si falta. True si cambia."""
    from osgeo import ogr
    ds = ogr.Open(shp_path, update=1)
    if ds is None:
        log("  WARNING: no se pudo abrir (update) {}".format(shp_path))
        return False
    lyr = ds.GetLayer(0)
    defn = lyr.GetLayerDefn()
    names = [defn.GetFieldDefn(i).GetName() for i in range(defn.GetFieldCount())]
    if VAL_DST in names:
        ds = None
        return False
    if VAL_SRC not in names:
        log("  WARNING: {} no tiene {} ni {}".format(shp_path, VAL_DST, VAL_SRC))
        ds = None
        return False
    src_i = defn.GetFieldIndex(VAL_SRC)
    src_fd = defn.GetFieldDefn(src_i)
    new_fd = ogr.FieldDefn(VAL_DST, src_fd.GetType())
    new_fd.SetWidth(src_fd.GetWidth())
    new_fd.SetPrecision(src_fd.GetPrecision())
    if lyr.CreateField(new_fd) != 0:
        log("  WARNING: CreateField {} fallo".format(VAL_DST))
        ds = None
        return False
    dst_i = lyr.GetLayerDefn().GetFieldIndex(VAL_DST)
    lyr.StartTransaction()
    n = 0
    for feat in lyr:
        v = feat.GetField(src_i)
        if v is not None:
            feat.SetField(dst_i, float(v))
            lyr.SetFeature(feat)
            n += 1
    lyr.CommitTransaction()
    ds = None
    log("  SHP +{}: {} filas copiadas de {}".format(VAL_DST, n, VAL_SRC))
    return True


def ensure_val_gpkg(gpkg_path):
    """Agrega VAL_V2027 al GPKG (copia de VAL_V2026) si falta o esta vacio.

    Se hace con OGR (update): los triggers rtree del GPKG usan ST_IsEmpty,
    que solo el driver GDAL registra (sqlite3 plano falla).
    """
    from osgeo import ogr
    ds = ogr.Open(gpkg_path, update=1)
    if ds is None:
        log("  WARNING: no se pudo abrir (update) {}".format(gpkg_path))
        return False
    lyr = ds.GetLayerByName("manzanas")
    if lyr is None:
        ds = None
        log("  WARNING: {} sin tabla manzanas".format(gpkg_path))
        return False
    defn = lyr.GetLayerDefn()
    names = [defn.GetFieldDefn(i).GetName() for i in range(defn.GetFieldCount())]
    if VAL_SRC not in names:
        ds = None
        log("  WARNING: {} no tiene {}".format(gpkg_path, VAL_SRC))
        return False
    src_i = defn.GetFieldIndex(VAL_SRC)
    dst_i = defn.GetFieldIndex(VAL_DST)
    if dst_i < 0:
        src_fd = defn.GetFieldDefn(src_i)
        new_fd = ogr.FieldDefn(VAL_DST, src_fd.GetType())
        new_fd.SetWidth(src_fd.GetWidth())
        new_fd.SetPrecision(src_fd.GetPrecision())
        if lyr.CreateField(new_fd) != 0:
            ds = None
            log("  WARNING: CreateField {} fallo en {}".format(
                VAL_DST, gpkg_path))
            return False
        dst_i = lyr.GetLayerDefn().GetFieldIndex(VAL_DST)
    else:
        # columna ya agregada (p.ej. corrida interrumpida): rellenar si esta vacia
        n_filled = 0
        for feat in lyr:
            if feat.GetField(dst_i) is not None:
                n_filled += 1
        lyr.ResetReading()
        if n_filled:
            ds = None
            return False
    ds.StartTransaction()
    n = 0
    for feat in lyr:
        v = feat.GetField(src_i)
        if v is not None:
            feat.SetField(dst_i, float(v))
            lyr.SetFeature(feat)
            n += 1
    ds.CommitTransaction()
    ds = None
    log("  GPKG +{}: {} filas copiadas de {}".format(VAL_DST, n, VAL_SRC))
    return True


def add_val_all():
    dists = sorted(f[:-5] for f in os.listdir(META_DIR) if f.endswith(".json"))
    n_shp = n_gpkg = skipped = 0
    for d in dists:
        gpkg = os.path.join(GPKG_DIR, "{}.gpkg".format(d))
        if os.path.exists(gpkg):
            if ensure_val_gpkg(gpkg):
                n_gpkg += 1
        shp = manzanas_shp(d)
        if shp and ensure_val_shp(shp):
            n_shp += 1
        if not os.path.exists(gpkg) and not shp:
            skipped += 1
    log("VAL_V2027: GPKG actualizados={}, SHP actualizados={}, sin datos={}".format(
        n_gpkg, n_shp, skipped))


# ---------------------------------------------------------------------------
# Lectura de datos (OGR)
# ---------------------------------------------------------------------------

def leer_frentes(gpkg_path):
    """[(fid, m_id, tipo, nombre, valor, qgs_geom)] + SRS del GPKG."""
    from osgeo import ogr
    from qgis.core import QgsGeometry
    ds = ogr.Open(gpkg_path)
    if ds is None:
        raise SystemExit("No se pudo abrir " + gpkg_path)
    lyr = ds.GetLayerByName("manzanas")
    if lyr is None:
        raise SystemExit("{} sin capa manzanas".format(gpkg_path))
    srs_wkt = lyr.GetSpatialRef().ExportToWkt() if lyr.GetSpatialRef() else None
    defn = lyr.GetLayerDefn()
    names = [defn.GetFieldDefn(i).GetName() for i in range(defn.GetFieldCount())]
    if VAL_DST not in names:
        raise SystemExit("manzanas sin {} (correr --add-val-2027)".format(VAL_DST))
    mfield = next((n for n in names if re.match(r"^M\d+_$", n)), None)
    frentes = []
    for feat in lyr:
        g = feat.GetGeometryRef()
        if g is None or g.IsEmpty():
            continue
        frentes.append({
            "fid": feat.GetFID(),
            "m": feat.GetField(mfield) if mfield else None,
            "tipo": feat.GetField("TIPO") if "TIPO" in names else None,
            "nombre": feat.GetField("NOMBRE") if "NOMBRE" in names else None,
            "valor": feat.GetField(VAL_DST),
            "marca": feat.GetField("MARCA") if "MARCA" in names else None,
            "marca_v": feat.GetField("MARCA_V") if "MARCA_V" in names else None,
            "geom": QgsGeometry.fromWkt(g.ExportToWkt()),
        })
    ds = None
    return frentes, mfield, srs_wkt


def leer_ejes(gdb_path, ubigeo, target_wkt=None):
    """[QgsGeometry] ejes viales del ubigeo, reproyectados al CRS destino."""
    from osgeo import ogr, osr
    from qgis.core import QgsGeometry
    if not os.path.isdir(gdb_path):
        raise SystemExit("GDB no encontrada: {}".format(gdb_path))
    ds = ogr.Open(gdb_path)
    if ds is None:
        raise SystemExit("No se pudo abrir " + gdb_path)
    lyr = ds.GetLayerByName("eje_vial")
    if lyr is None:
        raise SystemExit("GDB sin eje_vial: {}".format(gdb_path))
    lyr.SetAttributeFilter("ubigeo = '{}'".format(ubigeo))

    # la GDB esta en WGS84 y el GPKG en UTM: reproyectar si difieren
    ct = None
    src_srs = lyr.GetSpatialRef()
    if target_wkt and src_srs is not None:
        tgt = osr.SpatialReference()
        tgt.ImportFromWkt(target_wkt)
        src_srs = src_srs.Clone()
        # orden tradicional (lon,lat) para evitar el swap de ejes de EPSG:4326
        try:
            src_srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
            tgt.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
        except AttributeError:
            pass
        if not src_srs.IsSame(tgt):
            ct = osr.CoordinateTransformation(src_srs, tgt)

    geoms = []
    for feat in lyr:
        g = feat.GetGeometryRef()
        if g is None or g.IsEmpty():
            continue
        g = g.Clone()
        if ct is not None and g.Transform(ct) != 0:
            log("  WARNING: fallo transformacion de eje fid={}".format(
                feat.GetFID()))
            continue
        geoms.append(QgsGeometry.fromWkt(g.ExportToWkt()))
    lyr.SetAttributeFilter(None)
    ds = None
    if not geoms:
        raise SystemExit("eje_vial vacio para ubigeo {}".format(ubigeo))
    return geoms


# ---------------------------------------------------------------------------
# Emparejamiento (QgsGeometry: unaryUnion + lineMerge + spatial index)
# ---------------------------------------------------------------------------

def fusionar_ejes(egeoms):
    """Ejes fragmentados -> tramos de calle disueltos (unaryUnion).

    unaryUnion disuelve fragmentos que se tocan y corta en intersecciones,
    lo que deja tramos con longitud util para comparar rangos proyectados
    (sin esto, ejes troceados dan rangos degenerados y0 pares).
    """
    from qgis.core import QgsGeometry
    union = QgsGeometry.unaryUnion(egeoms)
    if union is None or union.isEmpty():
        return []
    if union.isMultipart():
        parts = [QgsGeometry.fromPolylineXY(p) for p in union.asMultiPolyline()]
    else:
        parts = [union]
    return [p for p in parts if not p.isEmpty() and p.length() > 0]


def emparejar(frentes, lineas):
    """Devuelve pred_MARCA {fid: v}, pred_MARCA_V {fid: v} y stats."""
    from qgis.core import (QgsSpatialIndex, QgsFeature, QgsPointXY,
                           QgsGeometry)

    # indice espacial de lineas fusionadas
    index = QgsSpatialIndex()
    for i, g in enumerate(lineas):
        f = QgsFeature(i)
        f.setGeometry(g)
        index.addFeature(f)

    def lado_y_rango(linea, frente):
        # ancla del frente: punto medio de su polilinea (mas estable que el
        # centroide en frentes curvos)
        if frente.isMultipart():
            pts = max(frente.asMultiPolyline(), key=len)
        else:
            pts = frente.asPolyline()
        if len(pts) < 2:
            return None
        mid = pts[len(pts) // 2]
        # lado: cross product (p1-p0) x (mid-p0)
        p0, p1 = pts[0], pts[-1]
        cross = (p1.x() - p0.x()) * (mid.y() - p0.y()) - \
                (p1.y() - p0.y()) * (mid.x() - p0.x())
        lado = "A" if cross > 0 else "B"
        # rango proyectado del frente sobre la linea
        # lineLocatePoint exige QgsGeometry (punto), no QgsPointXY
        pg0 = QgsGeometry.fromWkt("POINT({} {})".format(
            repr(pts[0].x()), repr(pts[0].y())))
        pg1 = QgsGeometry.fromWkt("POINT({} {})".format(
            repr(pts[-1].x()), repr(pts[-1].y())))
        l0 = linea.lineLocatePoint(pg0)
        l1 = linea.lineLocatePoint(pg1)
        if l0 < 0 or l1 < 0:
            return None
        return lado, (min(l0, l1), max(l0, l1))

    # frente -> linea mas cercana
    asign = []   # (idx_frente, idx_linea, lado, rango)
    sin_eje = 0
    for i, fr in enumerate(frentes):
        cen = fr["geom"].centroid().asPoint()
        ids = index.nearestNeighbor(QgsPointXY(cen), 1)
        if not ids:
            sin_eje += 1
            continue
        lid = ids[0]
        linea = lineas[lid]
        if linea.distance(fr["geom"]) > DIST_EJE_MAX:
            sin_eje += 1
            continue
        lr = lado_y_rango(linea, fr["geom"])
        if lr is None:
            sin_eje += 1
            continue
        asign.append((i, lid, lr[0], lr[1]))

    # pares AxB con solape de rango por linea
    por_linea = {}
    for i, lid, lado, rango in asign:
        por_linea.setdefault(lid, {"A": [], "B": []})[lado].append((i, rango))

    pred_m = {}
    pred_mv = {}
    pares = 0
    con_eje = set(i for i, _, _, _ in asign)

    def nombre_valido(fr):
        n = fr["nombre"]
        if n is None or str(n).strip() in ("", "S/N"):
            return None
        return (str(fr["tipo"] or "").strip(), str(n).strip())

    for lid, grupos in por_linea.items():
        for i, ra in grupos["A"]:
            for j, rb in grupos["B"]:
                if not (ra[0] < rb[1] and rb[0] < ra[1]):
                    continue
                pares += 1
                # MARCA (valor)
                va, vb = frentes[i]["valor"], frentes[j]["valor"]
                igual = (va is not None and va == vb and float(va) != 0)
                pred_m[i], pred_m[j] = (1, 2) if igual else (3, 3)
                # MARCA_V (nombre)
                na, nb = nombre_valido(frentes[i]), nombre_valido(frentes[j])
                if na is not None and nb is not None:
                    mismo = na == nb
                    pred_mv[i], pred_mv[j] = (1, 2) if mismo else (3, 3)
                elif na is not None or nb is not None:
                    # uno sin nombre: el que tiene se muestra -> 3
                    pred_mv[i] = pred_mv.get(i, 3)
                    pred_mv[j] = pred_mv.get(j, 3)

    for i in con_eje:
        pred_m.setdefault(i, 3)
        pred_mv.setdefault(i, 3)
    for i in range(len(frentes)):
        pred_m.setdefault(i, 3)
        pred_mv.setdefault(i, 3)
        # reglas de anulacion
        v = frentes[i]["valor"]
        if v is None or float(v) == 0:
            pred_m[i] = None
        if nombre_valido(frentes[i]) is None:
            pred_mv[i] = None

    # Colision nombre vs valor (reglas del QGS, LabelDistance data-defined):
    #   MARCA=1   -> valor  a -1.0 mm      MARCA_V=1  -> nombre a +0.5 mm
    #   MARCA=3   -> valor  a -2.6 mm      MARCA_V=3  -> nombre a -3.4 mm
    # Con MARCA_V=1 las anclas quedan a1.5 mm (< ~2 mm que ocupan juntas
    # las fuentes de8pt del valor y3.5pt del nombre) -> el nombre se
    # superpone al label de valor. Solucion: mover el nombre a MV=3
    # (otro lado del frente, -3.4 mm). MV=1 con MARCA=3 no choca
    # (anclas a3.1 mm) y se conserva; sin valor (MARCA NULL) tampoco.
    flips = 0
    for i in range(len(frentes)):
        if pred_mv.get(i) == 1 and pred_m.get(i) == 1:
            pred_mv[i] = 3
            flips += 1

    stats = {
        "pares": pares,
        "con_eje": len(con_eje),
        "sin_eje": sin_eje,
        "lineas": len(lineas),
        "mv1_a_3": flips,
    }
    return pred_m, pred_mv, stats


# ---------------------------------------------------------------------------
# Escritura
# ---------------------------------------------------------------------------

def escribir_gpkg(gpkg_path, frentes, pred_m, pred_mv):
    """UPDATE por FID de MARCA / MARCA_V en manzanas (GPKG via OGR).

    OGR en vez de sqlite3: los triggers rtree del GPKG llaman ST_IsEmpty
    (funcion del driver GDAL).
    """
    from osgeo import ogr
    ds = ogr.Open(gpkg_path, update=1)
    if ds is None:
        raise SystemExit("No se pudo abrir (update) " + gpkg_path)
    lyr = ds.GetLayerByName("manzanas")
    if lyr is None:
        ds = None
        raise SystemExit("{} sin capa manzanas".format(gpkg_path))
    defn = lyr.GetLayerDefn()
    names = [defn.GetFieldDefn(i).GetName() for i in range(defn.GetFieldCount())]
    for c in ("MARCA", "MARCA_V"):
        if c not in names:
            lyr.CreateField(ogr.FieldDefn(c, ogr.OFTInteger))
    i_m = lyr.GetLayerDefn().GetFieldIndex("MARCA")
    i_mv = lyr.GetLayerDefn().GetFieldIndex("MARCA_V")
    ds.StartTransaction()
    n = fail = 0
    for i, fr in enumerate(frentes):
        feat = lyr.GetFeature(fr["fid"])
        if feat is None:
            continue
        mv, mvv = pred_m[i], pred_mv[i]
        if mv is None:
            feat.SetFieldNull(i_m)
        else:
            feat.SetField(i_m, int(mv))
        if mvv is None:
            feat.SetFieldNull(i_mv)
        else:
            feat.SetField(i_mv, int(mvv))
        if lyr.SetFeature(feat) == 0:
            n += 1
        else:
            fail += 1
    ds.CommitTransaction()
    ds = None
    if fail:
        log("  WARNING: GPKG SetFeature fallo en {} filas".format(fail))
    return n


def escribir_shp(shp_path, frentes, pred_m, pred_mv):
    """UPDATE in-place de MARCA / MARCA_V en el DBF del SHP.

    Join GPKG->SHP por el campo M* (id original); si no existe, por orden
    con validacion de conteo.
    """
    from osgeo import ogr
    ds = ogr.Open(shp_path, update=1)
    if ds is None:
        log("  WARNING: no se pudo abrir (update) {}".format(shp_path))
        return 0
    lyr = ds.GetLayer(0)
    defn = lyr.GetLayerDefn()
    names = [defn.GetFieldDefn(i).GetName() for i in range(defn.GetFieldCount())]
    for c in ("MARCA", "MARCA_V"):
        if c not in names:
            lyr.CreateField(ogr.FieldDefn(c, ogr.OFTInteger))
            names.append(c)
    i_m = lyr.GetLayerDefn().GetFieldIndex("MARCA")
    i_mv = lyr.GetLayerDefn().GetFieldIndex("MARCA_V")

    # indice de filas del SHP: m_id -> fid (o posicion)
    mfield = next((n for n in names if re.match(r"^M\d+_$", n)), None)
    shp_rows = {}
    order = []
    for feat in lyr:
        key = feat.GetField(mfield) if mfield else feat.GetFID()
        shp_rows[key] = feat.GetFID()
        order.append(key)
    lyr.ResetReading()

    # mapeo idx de calculo -> key del SHP
    m_values = [fr["m"] for fr in frentes]
    if mfield and all(v is not None for v in m_values) and \
            len(set(m_values)) == len(m_values) and set(m_values) == set(order):
        keys = m_values
    elif len(order) == len(frentes):
        keys = order          # mismo conteo y orden de importacion
    else:
        log("  WARNING: SHP y GPKG no se pueden emparejar "
            "({} vs {} filas, mfield={})".format(len(order), len(frentes), mfield))
        ds = None
        return 0

    n = 0
    lyr.StartTransaction()
    for i, fr in enumerate(frentes):
        fid = shp_rows.get(keys[i])
        if fid is None:
            continue
        feat = lyr.GetFeature(fid)
        mv, mvv = pred_m[i], pred_mv[i]
        if mv is None:
            feat.SetFieldNull(i_m)
        else:
            feat.SetField(i_m, int(mv))
        if mvv is None:
            feat.SetFieldNull(i_mv)
        else:
            feat.SetField(i_mv, int(mvv))
        lyr.SetFeature(feat)
        n += 1
    lyr.CommitTransaction()
    ds = None
    return n


def distribucion(vals):
    out = {}
    for v in vals:
        k = "NULL" if v is None else str(int(v))
        out[k] = out.get(k, 0) + 1
    return dict(sorted(out.items()))


def marcar(distrito):
    meta = load_meta(distrito)
    ubigeo = meta["ubigeo"]
    gpkg = os.path.join(GPKG_DIR, "{}.gpkg".format(distrito))
    if not os.path.exists(gpkg):
        raise SystemExit("GPKG no encontrado: {}".format(gpkg))
    shp = manzanas_shp(distrito)
    gdb = os.path.join(GDB_ROOT, ubigeo,
                       "planos_arancelarios_{}.gdb".format(ubigeo))
    log("=== {} (ubigeo {}) ===".format(distrito, ubigeo))

    # VAL_V2027 asegurado en ambos
    ensure_val_gpkg(gpkg)
    if shp:
        ensure_val_shp(shp)
    else:
        log("  WARNING: sin SHP Manzanas para {}".format(distrito))

    # leer datos
    frentes, mfield, srs_wkt = leer_frentes(gpkg)
    log("Frentes (GPKG manzanas): {} | mfield={}".format(len(frentes), mfield))
    stored_m = distribucion([f["marca"] for f in frentes])
    stored_mv = distribucion([f["marca_v"] for f in frentes])
    log("MARCA  guardada: {}".format(stored_m))
    log("MARCA_V guardada: {}".format(stored_mv))

    egeoms = leer_ejes(gdb, ubigeo, srs_wkt)
    log("Ejes (GDB eje_vial): {}".format(len(egeoms)))
    lineas = fusionar_ejes(egeoms)
    log("Ejes fusionados (unaryUnion): {}".format(len(lineas)))

    pred_m, pred_mv, stats = emparejar(frentes, lineas)
    log("Emparejamiento: lineas={} con_eje={} sin_eje={} pares={}".format(
        stats["lineas"], stats["con_eje"], stats["sin_eje"], stats["pares"]))
    log("Colision nombre/valor: {} frente(s) con MARCA_V 1 -> 3".format(
        stats.get("mv1_a_3", 0)))
    log("MARCA  calculada: {}".format(distribucion(list(pred_m.values()))))
    log("MARCA_V calculada: {}".format(distribucion(list(pred_mv.values()))))

    # acuerdo con lo guardado (solo informativo; se sobrescribe)
    for campo, pred in (("MARCA", pred_m), ("MARCA_V", pred_mv)):
        key = "marca" if campo == "MARCA" else "marca_v"
        idx = [i for i, f in enumerate(frentes)
               if f[key] in (1, 2, 3)]
        if idx:
            ok = sum(1 for i in idx if pred[i] == frentes[i][key])
            log("  {} previo vs nuevo: {}/{} coinciden ({:.0f}%)".format(
                campo, ok, len(idx), 100.0 * ok / len(idx)))

    # escribir
    n_g = escribir_gpkg(gpkg, frentes, pred_m, pred_mv)
    log("GPKG actualizado: {} filas".format(n_g))
    if shp:
        n_s = escribir_shp(shp, frentes, pred_m, pred_mv)
        log("SHP actualizado: {} filas ({})".format(n_s, os.path.basename(shp)))
    log("Listo: {}".format(distrito))


def main():
    p = argparse.ArgumentParser(
        description="MARCA/MARCA_V en manzanas + VAL_V2027 si falta")
    p.add_argument("--distrito", help='Nombre exacto (ej: "RICARDO PALMA")')
    p.add_argument("--add-val-2027", action="store_true",
                   help="Solo agrega VAL_V2027 (copia de VAL_V2026)")
    p.add_argument("--all", action="store_true",
                   help="Con --add-val-2027: aplica a todos los distritos")
    args = p.parse_args()

    if args.add_val_2027:
        if args.all:
            add_val_all()
        elif args.distrito:
            gpkg = os.path.join(GPKG_DIR, "{}.gpkg".format(args.distrito))
            if os.path.exists(gpkg):
                ensure_val_gpkg(gpkg)
            shp = manzanas_shp(args.distrito)
            if shp:
                ensure_val_shp(shp)
        else:
            p.error("use --add-val-2027 con --all o --distrito")
        return 0

    if not args.distrito:
        p.error("use --distrito NOMBRE (o --add-val-2027 --all)")
    marcar(args.distrito)
    return 0


if __name__ == "__main__":
    sys.exit(main())
