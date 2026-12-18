"""Exercise real renderers at the page and size limits without requiring any originals.

Use a sparse-file capable temporary directory. Pass --idml on hosts with Scribus.
The PDF contains a sparse padding stream, not a gigabyte of artwork.
"""
import argparse
import runpy
import sys
import tempfile
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.design_documents import MAX_PAGES, render_design_pdf, sanitize_idml
from app.services.design_search import PAGE_LIMIT, document_pdf, page_count, render_page
from app.services.document_preview import MAX_PDF_BYTES


def sparse_pdf(target, count, size):
    offsets = [0]
    with target.open("wb") as f:
        def obj(body):
            offsets.append(f.tell())
            f.write(f"{len(offsets)-1} 0 obj\n{body}\nendobj\n".encode())

        f.write(b"%PDF-1.5\n")
        obj("<< /Type /Catalog /Pages 2 0 R >>")
        kids = " ".join(f"{i + 5} 0 R" for i in range(count))
        obj(f"<< /Type /Pages /Count {count} /Kids [{kids}] >>")
        for color in ["1 0 0", "0 0 1"]:
            data = color + " rg 0 0 100 100 re f"
            obj(f"<< /Length {len(data)} >>\nstream\n{data}\nendstream")
        for number in range(1, count + 1):
            stream = 3 if number % 2 else 4
            obj("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] "
                f"/Resources << >> /Contents {stream} 0 R >>")
        offsets.append(f.tell())
        prefix = f"{len(offsets)-1} 0 obj\n<< /Length "
        suffix = " >>\nstream\n"
        tail = b"\nendstream\nendobj\n"
        xref = f"xref\n0 {len(offsets)}\n0000000000 65535 f \n"
        xref += "".join(f"{o:010d} 00000 n \n" for o in offsets[1:])
        xref += f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n"
        start = size - len(xref) - len(str(size)) - len("\n%%EOF\n")
        length = start - len(tail) - f.tell() - len(prefix) - 10 - len(suffix)
        f.write(f"{prefix}{length:010d}{suffix}".encode())
        f.seek(length, 1)
        f.write(tail)
        assert f.tell() == start
        f.write(f"{xref}{start}\n%%EOF\n".encode())
    assert target.stat().st_size == size


def check_pdf(root):
    pdf = root / "boundary.pdf"
    sparse_pdf(pdf, PAGE_LIMIT + 1, MAX_PDF_BYTES)
    assert document_pdf(None, pdf) == pdf and page_count(pdf) == PAGE_LIMIT + 1
    for n in (1, PAGE_LIMIT - 1, PAGE_LIMIT):
        path = root / f"page-{n}.jpg"
        render_page(pdf, n, path)
        with Image.open(path) as image:
            r, g, b = image.getpixel((100, 100))
            assert r > 245 and b < 10 if n % 2 else b > 245 and r < 10
    with pdf.open("ab") as f:
        f.write(b" ")
    for operation in (lambda: document_pdf(None, pdf), lambda: render_page(pdf, PAGE_LIMIT + 1, root / "extra.jpg")):
        try:
            operation()
        except ValueError:
            continue
        raise AssertionError("out-of-range request accepted")
    print("Sparse PDF size, page count, first and last supported renders and overflow OK", flush=True)


def check_idml(root):
    make_idml = runpy.run_path(str(Path(__file__).with_name("test-design-runtime.py")))["make_idml"]
    source = root / "long.idml"
    make_idml(source, MAX_PAGES)
    pdf = render_design_pdf(source, root / "long.pdf")
    assert page_count(pdf) == MAX_PAGES
    for number in (1, MAX_PAGES):
        frame = root / f"idml-{number}.jpg"
        render_page(pdf, number, frame)
        with Image.open(frame) as image:
            r, g, b = image.getpixel((300, 360))
            assert r > b + 100 if number % 2 else b > r + 100
    make_idml(source, MAX_PAGES + 1)
    try:
        sanitize_idml(source, root / "clean.idml")
    except ValueError as exc:
        assert "页" in str(exc)
    else:
        raise AssertionError("too many pages accepted")
    print("IDML page count, first and last rendered color and overflow OK", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--idml", action="store_true")
    with tempfile.TemporaryDirectory() as directory:
        check_pdf(Path(directory))
        if parser.parse_args().idml:
            check_idml(Path(directory))
