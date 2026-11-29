"""Draws one page of a PDF. Run as a separate short-lived process by docreader.render_pdf (with memory and CPU limits), so that a broken or hostile file can
only hurt this process. Usage: render_worker.py info|page PAGE WIDTH, the PDF on stdin; the answer on stdout. Exit code 3 = the engine (PyMuPDF) is not installed."""
import json
import sys


def main() -> int:
    real_out, sys.stdout = sys.stdout, sys.stderr          # a library may print notices while it loads: the answer on stdout must stay clean
    try:
        try:
            import pymupdf as fitz  # PyMuPDF
        except ImportError:
            import fitz
    except Exception:
        return 3
    finally:
        sys.stdout = real_out
    mode = sys.argv[1] if len(sys.argv) > 1 else "info"
    page_no = max(1, int(sys.argv[2])) if len(sys.argv) > 2 else 1
    width = max(300, min(1400, int(sys.argv[3]))) if len(sys.argv) > 3 else 800
    data = sys.stdin.buffer.read()
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception:
        return 4
    if doc.needs_pass:
        return 5
    n = doc.page_count
    if mode == "info":
        p = doc.load_page(0)
        r = p.rect
        sys.stdout.buffer.write(json.dumps({"pages": n, "w": round(r.width, 1), "h": round(r.height, 1)}).encode())
        return 0
    if page_no > n:
        return 6
    p = doc.load_page(page_no - 1)
    zoom = width / max(1.0, p.rect.width)
    pix = p.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
    sys.stdout.buffer.write(pix.tobytes("jpeg", jpg_quality=82))
    return 0


if __name__ == "__main__":
    sys.exit(main())
