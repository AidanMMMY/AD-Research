import sqlite3
from pathlib import Path

import fitz
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user
from app.api.v1.yanhuang import router
from app.schemas.auth import UserResponse
from app.services import yanhuang as service

REV = "20270102-1"
ISSUE = "2016-07"


@pytest.fixture
def shelf(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(service, "ROOT", tmp_path)
    (tmp_path / "active").write_text("31 " + REV)
    folder = tmp_path / REV
    folder.mkdir()
    with fitz.open() as doc:
        doc.new_page().insert_text((10, 20), "Example")
        doc.new_page()
        doc.save(folder / (ISSUE + ".pdf"))
    with sqlite3.connect(folder / "pages.sqlite") as db:
        db.execute("create table issue(id,pages,readable,ocr)")
        db.execute("insert into issue values(?,2,1,1)", (ISSUE,))
        db.execute("create table page(issue,n,body,heading)")
        db.execute("create table search(issue,n,flat)")
        db.execute("insert into page values(?,1,'原页ABC 1024','例文')", (ISSUE,))
        db.execute("insert into page values(?,2,'','')", (ISSUE,))
        db.execute("insert into search values(?,1,'原页abc1024')", (ISSUE,))
    app = FastAPI()
    app.include_router(router)
    principal = UserResponse(id=31, username="private", role="user")
    app.dependency_overrides[get_current_user] = lambda: principal
    with TestClient(app) as client:
        yield client, principal, folder


def test_private_search_and_render(shelf):
    client, _, folder = shelf
    assert client.get("/catalog").json()["revision"] == REV
    url = f"/{REV}/search"
    result = client.post(url, json={"text": "ＡＢＣ 10"})
    assert result.json()["items"][0]["match"] == "abc10"
    assert client.post(url, json={"text": "ABC", "year": 2013}).json()["total"] == 0
    assert client.post(url, json={"text": "%_"}).json()["total"] == 0
    assert client.post(url, json={"text": "  "}).status_code == 422
    assert client.post(url, json={"text": "ABC", "offset": 12}).json()["items"] == []
    page = f"/{REV}/{ISSUE}/1"
    assert client.get(page).json()["heading"] == "例文"
    image = client.get(page + "/image")
    assert image.headers["Cache-Control"] == "private, no-store"
    assert image.content.startswith(b"\xff\xd8")
    assert client.get(f"/{REV}/{ISSUE}/2").json()["body"] == ""
    assert client.get(f"/{REV}/{ISSUE}/3/image").status_code == 404
    assert client.get(f"/{REV}/bad/1/image").status_code == 422
    assert client.get(f"/old/{ISSUE}/1").status_code == 409
    (folder / "pages.sqlite").unlink()
    assert client.get(page).status_code == 503


def test_no_leak_to_other_member_or_admin(shelf):
    client, principal, folder = shelf
    principal.id = 8
    for role in ("user", "admin"):
        principal.role = role
        assert client.get("/catalog").json()["issues"] == []
        assert client.post(f"/{REV}/search", json={"text": "ABC"}).status_code == 403
        assert client.get(f"/{REV}/{ISSUE}/1").status_code == 403
        assert client.get(f"/{REV}/{ISSUE}/1/image").status_code == 403
    principal.id = 31
    (folder.parent / "active").unlink()
    assert client.get("/catalog").json()["issues"] == []
    assert client.get(f"/{REV}/{ISSUE}/1").status_code == 403
    client.app.dependency_overrides.clear()
    assert client.get("/catalog").status_code in (401, 403)


def test_reprint_is_not_a_pdf_and_stays_private(shelf):
    client, principal, folder = shelf
    endpoint = f"/{REV}/reprint/2016-10"
    assert client.get(endpoint).status_code == 404
    with sqlite3.connect(folder / "pages.sqlite") as db:
        db.execute("create table reprint(id,title,posted,source,digest,body,flat)")
        db.execute(
            "insert into reprint values('2016-10','题名','2017-02-15','https://example.org','digest','文 本','文本')"
        )
    shelf_data = client.get("/catalog").json()
    assert len(shelf_data["issues"]) == 1
    assert set(shelf_data["reprints"][0]) == {"id", "title", "posted", "source"}
    result = client.post(f"/{REV}/search", json={"text": "文本", "year": 2016}).json()
    assert result["total"] == 0 and result["reprints"][0]["id"] == "2016-10"
    assert not client.post(f"/{REV}/search", json={"text": "文本", "year": 2015}).json()["reprints"]
    response = client.get(endpoint)
    assert response.json()["body"] == "文 本"
    assert response.headers["Cache-Control"] == "private, no-store"
    assert client.get(f"/{REV}/2016-10/1").status_code == 404
    principal.id = 8
    principal.role = "admin"
    assert client.get(endpoint).status_code == 403
    assert "reprints" not in client.get("/catalog").json()
