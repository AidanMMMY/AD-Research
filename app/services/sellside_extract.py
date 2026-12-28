"""Short-lived PDF worker. No application imports, file paths, network clients or credentials."""

import json
import resource
import sys


def main():
    resource.setrlimit(resource.RLIMIT_CPU, (15, 15))
    if sys.platform.startswith("linux"):
        resource.setrlimit(resource.RLIMIT_AS, (768 * 1024**2, 768 * 1024**2))
    import pymupdf

    raw = sys.stdin.buffer.read(8 * 1024**2 + 1)
    if (
        len(raw) > 8 * 1024**2
        or not raw.startswith(b"%PDF-")
        or not raw.rstrip().endswith(b"%%EOF")
    ):
        raise ValueError("invalid envelope")
    with pymupdf.open(stream=raw, filetype="pdf") as pdf:
        if (
            pdf.needs_pass
            or pdf.is_repaired
            or pdf.embfile_count()
            or pdf.is_form_pdf
            or not 1 <= pdf.page_count <= 100
        ):
            raise ValueError("unsupported document")
        pages = []
        total = 0
        for page in pdf:
            text = page.get_text("text", sort=True).strip()
            total += len(text)
            if total > 500_000 or len(text) > 40_000 or "\x00" in text:
                raise ValueError("text limit")
            pages.append(text)
        if not total:
            raise ValueError("no text")
        print(json.dumps({"pages": pages, "extractor": "PyMuPDF " + pymupdf.__version__}))


if __name__ == "__main__":
    main()
