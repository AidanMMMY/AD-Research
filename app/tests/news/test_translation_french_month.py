"""French month-only evidence in long articles. Never infer a missing day or year."""

import pytest

from app.services.news import batch_translation as bt
from app.services.news.translation_calendar import calendar_conflict, calendar_proof


@pytest.mark.parametrize(
    "source, result",
    [
        ("En septembre, le taux a atteint 36%.", "9月，比率达到36%。"),
        ("En septembre, le taux a atteint 36%.", "九月，比率达到36%。"),
        ("Inscrits en novembre, contre 4.762 en 2008.", "11月登记，对比4.762（2008）。"),
        ("Le total atteint 97.593 fin septembre.", "总数达到97.593，9月底。"),
        ("Fin mai, résultat de 4%.", "5月末，结果为4%。"),
        ("Le 1er février 2026 et en mars, le prix est €80.", "2026年2月1日和3月，价格为€80。"),
    ],
)
def test_month_only_preserves_evidence(source, result):
    assert not calendar_conflict(source, result, "fr", periods=True)
    assert calendar_proof(source, result, "fr", bt._rejection, periods=True) == (result, "calendar")


@pytest.mark.parametrize(
    "source, result",
    [
        ("En septembre, résultat de 9%.", "9月，结果公布。"),
        ("En septembre, résultat de €80.", "9月，结果为$80。"),
        ("En septembre, résultat de 36%.", "9月，结果为36。"),
        ("En septembre, ventes.", "2027年9月，销售。"),
        ("En septembre, ventes.", "9月1日，销售。"),
        ("En septembre, ventes.", "9月初，销售。"),
        ("En septembre, ventes.", "10月，销售。"),
        ("En septembre, ventes.", "19月，销售。"),
        ("En septembre, ventes.", "9月，销售额1。"),
        ("En septembre, ventes.", "去年9月，销售。"),
        ("En septembre, ventes.", "9月底，销售。"),
        ("Fin septembre, ventes.", "9月，销售。"),
        ("En septembre 2026, ventes.", "9月，销售2026。"),
        ("Le 31 septembre, ventes.", "9月31日，销售。"),
        ("Septembre, ventes.", "9月，销售。"),
        ("En avril, résultat de 4%.", "4%，4月销售。"),
    ],
)
def test_must_not_certify_guessed_figures(source, result):
    assert not calendar_proof(source, result, "fr", bt._rejection, periods=True)


@pytest.mark.parametrize("rank,month,allowed", [(3, 9, True), (3, 8, False), (4, 9, False)])
def test_segment_and_commit_both_check_month(
    db_session, monkeypatch, _isolated_test_redis, rank, month, allowed
):
    import json

    from app.services.news.acceptance import stamp
    from app.tests.news.test_translation_deferral import _queue
    from app.tests.news.test_translation_long import BODY, NOW, article, reply

    if _isolated_test_redis is None:
        pytest.skip("isolated redis required")
    provider = _queue(db_session, monkeypatch, _isolated_test_redis, NOW)
    monkeypatch.setenv("NEWS_TRANSLATION_LONG", "1")
    monkeypatch.setenv("NEWS_TRANSLATION_CALENDAR", "1")
    monkeypatch.setattr(bt.recovery, "active", lambda: True)
    monkeypatch.setattr(bt.recovery, "recover", lambda *a, **kw: pytest.fail("extra call"))
    row = article(importance=rank)
    row.language = "fr"
    row.full_content = "En septembre, " + BODY
    stamp(row, "fetch")
    db_session.add(row)
    db_session.commit()

    def dated(prompt, **kw):
        result = json.loads(reply(prompt, **kw))
        if "b1p0" in result:
            result["b1p0"] = f"{month}月，" + result["b1p0"]
        return json.dumps(result)

    provider.complete.side_effect = dated
    first = bt.run_batch()
    assert first["long_checkpoint"] == 1 and first["long_saved"] == 0
    if allowed:
        final = bt.run_batch()
        assert final["calendar_saved"] == final["long_saved"] == 1
        assert db_session.get(bt.N, 1).translated_zh.startswith("9月，")
    else:
        assert first["long_parts_rejected"] == first["body_number_errors"] == 1
        assert db_session.get(bt.N, 1).translated_zh is None
