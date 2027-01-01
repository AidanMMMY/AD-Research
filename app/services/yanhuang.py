"""Personal periodical reader. The read-only shelf is separate from public news."""

import re
import sqlite3
import subprocess
import sys
import threading
import unicodedata
from contextlib import closing
from pathlib import Path

ROOT = Path("/srv/periodicals/yanhuang")
PAGE_SIZE = 12
_RENDER = threading.BoundedSemaphore(1)


def normalize(text: str) -> str:
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


class Unavailable(Exception):
    """The local reader cannot serve the requested version."""


def shelf(user_id: int) -> Path | None:
    try:
        setting = (ROOT / "active").read_text().split()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise Unavailable from exc
    if (
        len(setting) != 2
        or setting[0] != str(user_id)
        or not re.fullmatch(r"[0-9]{8}-[0-9]+", setting[1])
    ):
        return None
    return ROOT / setting[1]


def _connect(folder: Path):
    db = sqlite3.connect((folder / "pages.sqlite").as_uri() + "?mode=ro&immutable=1", uri=True)
    db.row_factory = sqlite3.Row
    return closing(db)


def _has_reprints(db):
    return db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='reprint'"
    ).fetchone()


def reprint(folder: Path, key: str):
    with _connect(folder) as db:
        if not _has_reprints(db):
            raise LookupError
        row = db.execute(
            "SELECT id, title, posted, source, body FROM reprint WHERE id=?", (key,)
        ).fetchone()
        if not row:
            raise LookupError
        return dict(row)


def catalog(folder: Path):
    with _connect(folder) as db:
        rows = [dict(r) for r in db.execute("SELECT * FROM issue ORDER BY id DESC")]
        reprints = (
            [dict(r) for r in db.execute("SELECT id,title,posted,source FROM reprint ORDER BY id")]
            if _has_reprints(db)
            else []
        )
    return {"revision": folder.name, "issues": rows, "reprints": reprints}


def search(folder: Path, query: str, year: int | None, offset: int):
    term = normalize(query)
    where = "instr(flat, ?) > 0"
    args = [term]
    if year is not None:
        where = "issue BETWEEN ? AND ? AND " + where
        args = [f"{year}-01", f"{year}-12", term]
    with _connect(folder) as db:
        # Search literal strings, including '%' and '_'. Limit snippet extraction to one page.
        results = db.execute(
            "SELECT issue,n,instr(flat,?) pos FROM search WHERE "
            + where
            + " ORDER BY issue DESC,n ASC",
            [term, *args],
        ).fetchall()
        items = []
        for hit in results[offset : offset + PAGE_SIZE]:
            key = (hit["issue"], hit["n"])
            flat = db.execute("SELECT flat FROM search WHERE issue=? AND n=?", key).fetchone()[0]
            heading = db.execute("SELECT heading FROM page WHERE issue=? AND n=?", key).fetchone()[
                0
            ]
            pos = hit["pos"] - 1
            end = pos + len(term)
            items.append(
                {
                    "issue": key[0],
                    "n": key[1],
                    "heading": heading,
                    "before": ("…" if pos > 38 else "") + flat[max(0, pos - 38) : pos],
                    "match": term,
                    "after": flat[end : end + 62] + ("…" if len(flat) > end + 62 else ""),
                }
            )
        extra = []
        if not offset and _has_reprints(db):
            for key, body in db.execute("SELECT id, flat FROM reprint ORDER BY id"):
                pos = body.find(term)
                if pos < 0 or (year and not key.startswith(f"{year}-")):
                    continue
                end = pos + len(term)
                extra.append(
                    {
                        "id": key,
                        "before": body[max(0, pos - 38) : pos],
                        "match": term,
                        "after": body[end : end + 62],
                    }
                )
    return {"total": len(results), "items": items, "limit": PAGE_SIZE, "reprints": extra}


def page(folder: Path, issue: str, n: int):
    with _connect(folder) as db:
        row = db.execute(
            "SELECT body,heading FROM page WHERE issue=? AND n=?", (issue, n)
        ).fetchone()
    return dict(row) if row else None


def render(folder: Path, issue: str, n: int) -> bytes:
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}", issue) or not page(folder, issue, n):
        raise LookupError
    # Isolate PyMuPDF from parallel web and scheduled parsing threads.
    if not _RENDER.acquire(timeout=3):
        raise Unavailable
    try:
        return subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                str(Path(__file__).with_name("yanhuang_render.py")),
                str(folder / (issue + ".pdf")),
                str(n),
            ],
            check=True,
            timeout=12,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={"LANG": "C.UTF-8", "PATH": "/usr/local/bin:/usr/bin:/bin"},
        ).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise Unavailable from exc
    finally:
        _RENDER.release()
