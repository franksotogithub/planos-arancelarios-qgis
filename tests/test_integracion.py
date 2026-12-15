# -*- coding: utf-8 -*-
"""Integración: re-exporta las láminas con QGIS (exportar.cmd) y valida.

Lento (~3 min para los 3 distritos). Correr con:

    scripts\\test.cmd --full
    python -m pytest -m integration

NUNCA correr dos exports en paralelo (se pisan los PDFs en salida/);
pytest corre los tests secuencialmente.
"""
import subprocess

import pytest

from pdf_helpers import EXPORTAR_CMD, ESPERADOS, ROOT, validate_pdf


@pytest.mark.integration
@pytest.mark.parametrize("distrito", sorted(ESPERADOS))
def test_reexportar_y_validar(distrito):
    result = subprocess.run(
        ["cmd", "/c", EXPORTAR_CMD, "--distrito", distrito, "--todas"],
        cwd=ROOT,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=900,
    )
    assert result.returncode == 0, "exportar.cmd falló para {}:\n{}\n{}".format(
        distrito, result.stdout[-3000:], result.stderr[-3000:])

    for lamina in ESPERADOS[distrito]:
        validate_pdf("{}_{}.pdf".format(distrito, lamina))
