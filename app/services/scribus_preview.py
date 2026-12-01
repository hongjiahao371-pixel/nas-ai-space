"""Executed only by Scribus, with a sanitized IDML and private output path."""
import os
import sys

import scribus

try:
    scribus.openDoc(sys.argv[1])
    if not 0 < scribus.pageCount() <= 200:
        raise ValueError("Invalid page count")
    pdf = scribus.PDFfile()
    pdf.file = sys.argv[2]
    pdf.pages = list(range(1, scribus.pageCount() + 1))
    pdf.version = 15
    pdf.compress = True
    pdf.resolution = 150
    pdf.save()
    scribus.closeDoc()
except Exception:
    os._exit(1)
os._exit(0)
