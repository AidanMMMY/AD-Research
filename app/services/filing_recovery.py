"""Offline recovery drill. No external destinations or production removal path."""

import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from app.services.filing_evidence import describe_pdf, sha


def page_checks(path: Path, numbers: list[int]):
    import pymupdf

    with pymupdf.open(path) as doc:
        if not numbers or not all(1 <= n <= len(doc) for n in numbers):
            raise ValueError("invalid page selection")
        hashes = {}
        for n in sorted(set(numbers)):
            page = doc[n - 1]
            scale = min(1, 1100 / max(page.rect.width, page.rect.height))
            image = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
            hashes[n] = sha(image.samples)
        return hashes


def validate_copy(path, expected):
    if (
        path.is_symlink()
        or not path.is_file()
        or path.stat().st_size != expected["bytes"]
        or sha(path.read_bytes()) != expected["sha256"]
    ):
        raise ValueError("copy mismatch")


def drill(path: Path, numbers: list[int]):
    """Use only isolated copies. Same-host recovery never attests to a cold archive."""
    stats, _ = describe_pdf(path)
    if stats["repaired"] or stats["unreadable"]:
        raise ValueError("source needs review")
    expected = page_checks(path, numbers)
    with TemporaryDirectory(prefix="filing-restore-") as temp:
        blob = Path(temp) / "objects" / stats["sha256"][:2] / (stats["sha256"] + ".pdf")
        blob.parent.mkdir(parents=True)
        shutil.copyfile(path, blob)
        validate_copy(blob, stats)
        recovered = Path(temp) / "restored.pdf"
        shutil.copyfile(blob, recovered)
        validate_copy(recovered, stats)
        actual = page_checks(recovered, numbers)
        if expected != actual:
            raise ValueError("render mismatch")
    return {
        "sha256": stats["sha256"],
        "bytes": stats["bytes"],
        "pages": stats["pages"],
        "renders": actual,
        "restored_locally": True,
        "cold_verified": False,
        "release_allowed": False,
    }
