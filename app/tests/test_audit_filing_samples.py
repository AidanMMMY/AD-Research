"""Offline fixtures for the bounded, read-only public filing audit."""

import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pymupdf
import pytest

from scripts import audit_filing_samples as audit


@pytest.mark.parametrize("ids", [[], [0], [-1], list(range(1, 14))])
def test_rejects_unbounded_input_before_db(ids):
    with pytest.raises(ValueError):
        audit.audit(ids)


def test_cap_is_not_automatically_a_cut_and_md_is_not_comparable():
    cap = "a" * 200_000
    assert audit.layer_check(cap, "text", [cap]) == {"text_check": "exact_layer"}
    assert audit.layer_check(cap, "text", [cap, "zzz"]) == {
        "text_check": "confirmed_prefix_cut",
        "missing_chars": 4,
    }
    assert audit.layer_check(cap, "text", ["x" + cap])["text_check"] == "different_review"
    assert audit.layer_check(cap, "md", [cap, "zzz"])["text_check"] == "not_comparable"
    assert audit.layer_check("  ", "text", ["a"])["text_check"] == "empty"


def test_compares_only_resolved_issuer_period_pairs_and_never_maps_shifted_pages():
    a = {"id": 1, "symbol": "000001.SZ", "period": "q1", "title_year": 2026, "sha256": "a"}
    rows = [
        a,
        dict(a, id=2),
        dict(a, id=3, sha256="b"),
        dict(a, id=4, period="semi"),
        dict(a, id=5, title_year=None),
        dict(a, id=6, symbol="000002.SZ"),
    ]
    pairs = audit.pairs(rows, [["hash"], ["hash"], ["hash", "new"], ["x"], ["x"], ["x"]])
    assert [p["ids"] for p in pairs] == [[1, 2], [1, 3], [2, 3]]
    assert pairs[0]["same_bytes"] and pairs[0]["different_text_at_common_positions"] == []
    assert not pairs[1]["same_bytes"] and pairs[1]["different_text_at_common_positions"] is None


def test_pdf_sample_stays_in_root_does_not_write_and_never_discloses_body(tmp_path):
    root = tmp_path / "archive"
    root.mkdir()
    path = root / "sample.pdf"
    with pymupdf.open() as doc:
        doc.new_page().insert_text((80, 40), "example statement body")
        pixel = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 8, 8), False)
        pixel.clear_with(32)
        doc.new_page().insert_image(pymupdf.Rect(12, 18, 80, 105), pixmap=pixel)
        doc.save(path)
    raw = path.read_bytes()
    row = SimpleNamespace(
        id=17,
        ts_code="000001.SZ",
        source="cninfo",
        announcement_id="17",
        announcement_time=datetime(2026, 4, 30, tzinfo=UTC),
        announcement_title="2026年一季度报告",
        adjunct_url="finalpage/2026-04-30/17.PDF",
        adjunct_type="q1",
        fiscal_year=2025,
        file_path=str(path),
        file_size=len(raw),
        extracted_text="example statement body",
        extraction_status="extracted",
        extracted_format="text",
    )
    assert audit.inspect_one(row, root, len(raw) - 1)[0]["inspection"] == "byte_budget"
    info, hashes = audit.inspect_one(row, root, len(raw))
    assert len(hashes) == 2 and info["inspection"] == "parsed"
    assert info["title_year"] == 2026 and info["stored_year"] == 2025
    assert info["image_only"] == [2] and info["text_check"] == "exact_layer"
    assert info["index_matches"] is None
    assert "example statement" not in json.dumps(info)
    assert str(root) not in json.dumps(info)
    assert path.read_bytes() == raw and list(root.iterdir()) == [path]
    row.file_path = str(tmp_path / "outside.pdf")
    assert audit.inspect_one(row, root, len(raw))[0]["pdf"] == "outside_root"
    row.file_path = str(root / "gone.pdf")
    assert audit.inspect_one(row, root, len(raw))[0]["pdf"] == "missing"
    row.file_path = None
    assert audit.inspect_one(row, root, len(raw))[0]["pdf"] == "unlinked"
