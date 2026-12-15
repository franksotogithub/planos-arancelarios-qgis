# -*- coding: utf-8 -*-
"""Build per-district GPKGs for benchmark comparison."""
import argparse, os, sys, time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(SCRIPT_DIR)
SHP_DIR = os.path.join(ROOT, "SHP")
META_DIR = os.path.join(ROOT, "metadata")
OUT_DIR = os.path.join(ROOT, "data", "por_distrito")

os.makedirs(OUT_DIR, exist_ok=True)

# Import migration functions
sys.path.insert(0, SCRIPT_DIR)
from migrar_a_gpkg import import_district_folder, load_meta
from osgeo import ogr

ogr.UseExceptions()

def build_per_district(dists=None, force=False):
    if dists is None:
        dists = sorted(f[:-5] for f in os.listdir(META_DIR) if f.endswith(".json"))
    print("Building {} per-district GPKGs...".format(len(dists)))
    
    total_start = time.time()
    results = []
    
    for i, d in enumerate(dists, 1):
        out_path = os.path.join(OUT_DIR, "{}.gpkg".format(d))
        
        # Skip if already exists (salvo --force)
        if os.path.exists(out_path) and not force:
            sz = os.path.getsize(out_path)
            results.append((d, 0, 0, sz))
            print("[{}/{}] {} (exists, {:.1f} MB)".format(i, len(dists), d, sz/1e6))
            continue
        
        if os.path.exists(out_path):
            os.remove(out_path)
            print("[{}/{}] {} (force: eliminado GPKG previo)".format(i, len(dists), d))
        
        start = time.time()
        drv = ogr.GetDriverByName("GPKG")
        ds = drv.CreateDataSource(out_path)
        if ds is None:
            print("[{}/{}] ERROR creating {}".format(i, len(dists), d))
            continue
        
        n, s = import_district_folder(ds, d)
        ds = None
        
        elapsed = time.time() - start
        sz = os.path.getsize(out_path)
        results.append((d, n, s, sz))
        print("[{}/{}] {} -> {} feats, {:.1f} MB, {:.1f}s".format(
            i, len(dists), d, n, sz/1e6, elapsed))
    
    total_elapsed = time.time() - total_start
    total_feats = sum(r[1] for r in results)
    total_size = sum(r[3] for r in results)
    
    print("\n=== PER-DISTRICT SUMMARY ===")
    print("Districts: {}".format(len(results)))
    print("Total features: {}".format(total_feats))
    print("Total size: {:.1f} MB".format(total_size/1e6))
    print("Build time: {:.1f}s".format(total_elapsed))
    print("Avg per district: {:.1f}s".format(total_elapsed/len(results)))

def main():
    parser = argparse.ArgumentParser(
        description="Build GPKGs por-distrito desde SHP/{DIST}/")
    parser.add_argument("--distrito", default=None,
                        help="Distritos a (re)construir, separados por coma "
                             "(ej: HUANCAYO,LAGUNAS,PUCYURA). Default: todos")
    parser.add_argument("--force", action="store_true",
                        help="Elimina el GPKG existente antes de reconstruirlo")
    args = parser.parse_args()
    
    dists = None
    if args.distrito:
        dists = [d.strip().upper() for d in args.distrito.split(",") if d.strip()]
        for d in dists:
            if not os.path.exists(os.path.join(META_DIR, "{}.json".format(d))):
                print("ERROR: metadata no encontrada para {}".format(d))
                return 1
    
    build_per_district(dists=dists, force=args.force)
    return 0

if __name__ == "__main__":
    sys.exit(main())
