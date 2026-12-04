# -*- coding: utf-8 -*-
"""Migra SHP/{distrito} (+ vecinos) a data/{distrito}/planos_{distrito}.gpkg.

- Formato: GeoPackage (ganó benchmark vs FileGDB: ~2x más rápido en open,
  sin pérdida de features, sin promoción de geometría a Multi*)
- Cada capa recibe campos `ubigeo` y `lamina` (parseados del nombre de archivo)
- Si una carpeta mezcla familias de geometría (point/line/poly), se separa
  en FCs con sufijo (_pt/_line/_poly)
- Los SHP de `vecinos` (metadata) también se importan al mismo GPKG

Uso (vía migrar.cmd o python-qgis-ltr.bat):
  migrar_a_gpkg.py --distrito HUANCAYO
  migrar_a_gpkg.py --todos
"""
from __future__ import print_function

import argparse
import glob
import json
import os
import re
import shutil
import sys

from osgeo import ogr

ogr.UseExceptions()

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SCRIPT_DIR)
SHP_DIR = os.path.join(ROOT, "SHP")
META_DIR = os.path.join(ROOT, "metadata")
DATA_DIR = os.path.join(ROOT, "data")

# Carpeta SHP -> nombre de FC destino
FOLDER_FC = {
    "Area_cuadrante": "area_cuadrante",
    "Area_empalme": "area_empalme",
    "Pto_cuadrante": "pto_cuadrante",
    "Coord_xy": "coord_xy",
    "Manzanas": "manzanas",
    "Equipamiento": "equipamiento",
    "Area_verde": "area_verde",
    "Asentamiento": "asentamiento",
    "Capa_auxiliar": "capa_auxiliar",
    "Capa_rural": "capa_rural",
    "Capa_zonifica": "capa_zonifica",
    "Limite_distri": "limite_distri",
}


def log(msg):
    print(msg)
    sys.stdout.flush()


def load_meta(distrito):
    path = os.path.join(META_DIR, distrito + ".json")
    if not os.path.exists(path):
        raise SystemExit("Metadata no encontrada: " + path)
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def lamina_from_name(basename):
    """c120_a1 -> A1 ; m1201010 -> None (capa distrito)."""
    m = re.search(r"_([A-Za-z]+\d+)$", basename)
    return m.group(1).upper() if m else None


def geom_family(geom_type):
    flat = ogr.GT_Flatten(geom_type)
    if flat in (ogr.wkbLineString, ogr.wkbMultiLineString,
                ogr.wkbCircularString, ogr.wkbCompoundCurve, ogr.wkbMultiCurve):
        return "line"
    if flat in (ogr.wkbPoint, ogr.wkbMultiPoint):
        return "point"
    if flat in (ogr.wkbPolygon, ogr.wkbMultiPolygon, ogr.wkbCurvePolygon):
        return "poly"
    return "other"


def add_field_safe(layer, name, ftype):
    defn = layer.GetLayerDefn()
    for i in range(defn.GetFieldCount()):
        if defn.GetFieldDefn(i).GetName().lower() == name.lower():
            return
    layer.CreateField(ogr.FieldDefn(name, ftype))


def ensure_layer(ds, fc_name, geom_type, srs, src_defn):
    """Get or create FC; si mezcla familias, separa con sufijo."""
    lyr = ds.GetLayerByName(fc_name)
    if lyr is not None:
        if geom_family(lyr.GetGeomType()) != geom_family(geom_type):
            suf = {"line": "_line", "point": "_pt", "poly": "_poly"}.get(
                geom_family(geom_type), "_x"
            )
            fc_name = fc_name + suf
            lyr = ds.GetLayerByName(fc_name)
    if lyr is None:
        lyr = ds.CreateLayer(fc_name, srs=srs, geom_type=geom_type)
        for i in range(src_defn.GetFieldCount()):
            lyr.CreateField(src_defn.GetFieldDefn(i))
        add_field_safe(lyr, "ubigeo", ogr.OFTString)
        add_field_safe(lyr, "lamina", ogr.OFTString)
    return lyr


def import_shp(ds, shp_path, fc_name, ubigeo, lamina):
    src = ogr.Open(shp_path)
    if src is None:
        log("  WARNING: no se pudo abrir " + shp_path)
        return 0, 0
    sl = src.GetLayer(0)
    srs = sl.GetSpatialRef()
    defn = sl.GetLayerDefn()
    lyr = ensure_layer(ds, fc_name, sl.GetGeomType(), srs, defn)

    n = skipped = 0
    lyr.StartTransaction()
    for feat in sl:
        new = ogr.Feature(lyr.GetLayerDefn())
        for i in range(defn.GetFieldCount()):
            fname = defn.GetFieldDefn(i).GetName()
            if fname.lower() in ("fid", "objectid", "oid"):
                continue
            idx = lyr.GetLayerDefn().GetFieldIndex(fname)
            if idx >= 0 and feat.IsFieldSet(i):
                try:
                    new.SetField(idx, feat.GetField(i))
                except Exception:
                    pass
        uidx = lyr.GetLayerDefn().GetFieldIndex("ubigeo")
        lidx = lyr.GetLayerDefn().GetFieldIndex("lamina")
        if uidx >= 0:
            new.SetField(uidx, ubigeo)
        if lidx >= 0:
            new.SetField(lidx, lamina or "")
        g = feat.GetGeometryRef()
        if g is not None:
            new.SetGeometry(g.Clone())
        try:
            lyr.CreateFeature(new)
            n += 1
        except Exception:
            skipped += 1
        new = None
    lyr.CommitTransaction()
    src = None
    return n, skipped


def import_district_folder(ds, distrito):
    """Importa SHP/{distrito} completo. Devuelve (features, skipped)."""
    base = os.path.join(SHP_DIR, distrito)
    if not os.path.isdir(base):
        log("  WARNING: no existe " + base)
        return 0, 0
    meta = load_meta(distrito)
    ubigeo = meta["ubigeo"]
    total = skip = 0
    for folder in sorted(os.listdir(base)):
        fdir = os.path.join(base, folder)
        if not os.path.isdir(fdir):
            continue
        fc = FOLDER_FC.get(folder)
        if fc is None:
            # carpeta no mapeada (Cov_tmp etc.) -> ignora
            continue
        for shp in sorted(glob.glob(os.path.join(fdir, "*.shp"))):
            bn = os.path.splitext(os.path.basename(shp))[0]
            lam = lamina_from_name(bn)
            n, s = import_shp(ds, shp, fc, ubigeo, lam)
            total += n
            skip += s
    return total, skip


def gpkg_path(distrito):
    return os.path.join(DATA_DIR, distrito, "planos_" + distrito + ".gpkg")


def migrate(distrito, force=False):
    out = gpkg_path(distrito)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    if os.path.exists(out):
        if not force:
            log("  Ya existe (usa --force para regenerar): " + out)
            return False
        os.remove(out)

    drv = ogr.GetDriverByName("GPKG")
    ds = drv.CreateDataSource(out)
    if ds is None:
        raise SystemExit("No se pudo crear " + out)

    log("  Importando {} ...".format(distrito))
    n1, s1 = import_district_folder(ds, distrito)

    # Vecinos: mismos campos ubigeo/lamina con SU ubigeo
    meta = load_meta(distrito)
    vecinos = meta.get("vecinos") or []
    n2 = s2 = 0
    for vec in vecinos:
        log("  Importando vecino {} ...".format(vec))
        n2v, s2v = import_district_folder(ds, vec)
        n2 += n2v
        s2 += s2v

    ds = None
    log(
        "  OK {} -> {} (distrito={} feats, vecinos={} feats, skip={})".format(
            distrito, out, n1, n2, s1 + s2
        )
    )
    return True


def main():
    parser = argparse.ArgumentParser(description="Migra SHP -> GeoPackage por distrito")
    parser.add_argument("--distrito", help="Nombre del distrito (carpeta en SHP/)")
    parser.add_argument("--todos", action="store_true", help="Migra todos los de metadata/")
    parser.add_argument("--force", action="store_true", help="Regenera si ya existe")
    args = parser.parse_args()

    if args.todos:
        dists = sorted(
            f[:-5]
            for f in os.listdir(META_DIR)
            if f.endswith(".json")
        )
    elif args.distrito:
        dists = [args.distrito.upper()]
    else:
        raise SystemExit("Use --distrito X o --todos")

    for d in dists:
        log("\n=== {} ===".format(d))
        migrate(d, force=args.force)

    log("\nListo.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
