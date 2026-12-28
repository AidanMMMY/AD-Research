"""Run as python -m scripts.import_sellside_copy permit.json report.pdf [--apply]."""

import argparse
from pathlib import Path

from app.core.database import SessionLocal
from app.services.sellside_archive import MAX_BYTES, Permit, import_copy, revoke


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("pdf", type=Path, nargs="?")
    parser.add_argument("--revoke", action="store_true")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        if args.revoke == bool(args.pdf):
            raise ValueError("choose exactly one action")
        if any(p.is_symlink() or not p.is_file() for p in (args.pdf, args.manifest) if p):
            raise ValueError("file")
        if args.manifest.stat().st_size > 4096:
            raise ValueError("manifest size")
        permit = Permit.model_validate_json(args.manifest.read_bytes())
        if args.revoke:
            with SessionLocal() as db:
                print(revoke(db, permit, apply=args.apply))
            return
        with args.pdf.open("rb") as stream, SessionLocal() as db:
            print(import_copy(db, permit, stream.read(MAX_BYTES + 1), apply=args.apply))
    except Exception as exc:
        raise SystemExit("Private import rejected: " + type(exc).__name__) from None


if __name__ == "__main__":
    main()
