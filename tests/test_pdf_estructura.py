# -*- coding: utf-8 -*-
"""Validación de estructura/contenido de los PDFs ya exportados en salida/.

No re-exporta: corre en segundos. El re-export está en test_integracion.py.
"""
import pytest

from pdf_helpers import all_pdf_names, validate_pdf


@pytest.mark.parametrize("nombre", all_pdf_names())
def test_pdf_exportado(nombre):
    validate_pdf(nombre)
