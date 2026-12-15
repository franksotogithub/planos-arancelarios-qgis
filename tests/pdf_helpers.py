# -*- coding: utf-8 -*-
"""Helpers de validación de los PDFs exportados (PyMuPDF)."""
import os

import fitz
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SALIDA = os.path.join(ROOT, "salida")
EXPORTAR_CMD = os.path.join(ROOT, "scripts", "exportar.cmd")

# Láminas esperadas por distrito (metadata/ + GPKG por-distrito)
ESPERADOS = {
    "HUANCAYO": ["A1", "B1", "B2", "B3"],
    "LAGUNAS": ["A1", "C4", "D4", "E3"],
    "PUCYURA": ["A1"],
}

# Tamaño de página del template PLANO_ARANCELARIO.qpt (pt)
PAGE_W, PAGE_H = 3118.0, 2551.0

# Imágenes fijas del layout: (icono centro, firma izq, firma der)
# El mapa puede salir rasterizado o vectorial según el export; las imágenes
# del layout son las que validan _fix_picture_paths.
IMG_ESPERADAS = {(419, 414), (135, 131), (123, 128)}


def all_pdf_names():
    return ["{}_{}.pdf".format(d, lam)
            for d, laminas in ESPERADOS.items() for lam in laminas]


def pdf_path(nombre):
    return os.path.join(SALIDA, nombre)


def validate_pdf(nombre):
    """Asserts de estructura + contenido visual de un PDF exportado."""
    path = pdf_path(nombre)
    assert os.path.exists(path), "FALTA el PDF: {}".format(path)

    size = os.path.getsize(path)
    assert size >= 400_000, "{}: solo {} bytes (export incompleto)".format(
        nombre, size)

    with open(path, "rb") as f:
        assert f.read(5) == b"%PDF-", "{}: no es un PDF válido".format(nombre)

    doc = fitz.open(path)
    try:
        assert doc.page_count == 1, "{}: {} páginas (esperado 1)".format(
            nombre, doc.page_count)
        page = doc[0]
        rect = page.rect
        assert abs(rect.width - PAGE_W) < 1 and abs(rect.height - PAGE_H) < 1, \
            "{}: página {}x{} pt (esperado {}x{})".format(
                nombre, rect.width, rect.height, PAGE_W, PAGE_H)

        # Firmas + icono del layout (crítico: _fix_picture_paths)
        imgs = page.get_images(full=True)
        dims = {(i[2], i[3]) for i in imgs}
        faltantes = IMG_ESPERADAS - dims
        assert not faltantes, \
            "{}: faltan imágenes del layout (firmas/icono): {}".format(
                nombre, sorted(faltantes))

        # Render: contenido presente, sin morado (estilo por defecto),
        # con números de cuadrante (labels amarillos del QGS)
        pix = page.get_pixmap(dpi=60)
        arr = np.frombuffer(pix.samples, np.uint8).reshape(
            pix.height, pix.width, pix.n)[:, :, :3].astype(int)

        morado = int(((np.abs(arr[:, :, 0] - 140) < 25) &
                      (np.abs(arr[:, :, 1] - 90) < 25) &
                      (np.abs(arr[:, :, 2] - 153) < 25)).sum())
        assert morado < 200, \
            "{}: {} px morados (capa con estilo por defecto del QGIS)".format(
                nombre, morado)

        amarillo = int(((arr[:, :, 0] > 210) & (arr[:, :, 1] > 200) &
                        (arr[:, :, 2] > 90) & (arr[:, :, 2] < 180)).sum())
        assert amarillo > 1000, \
            "{}: solo {} px amarillos (¿faltan números de cuadrante?)".format(
                nombre, amarillo)

        ink = float((arr.min(axis=2) < 250).mean())
        assert ink > 0.025, \
            "{}: mapa casi vacío (ink={:.3f})".format(nombre, ink)
    finally:
        doc.close()
