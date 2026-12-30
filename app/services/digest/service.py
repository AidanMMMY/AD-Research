"""Daily Digest 门面服务（2026-08-03，B3）。

``DailyDigestService.generate()`` 串起全链路：

    聚合（DigestDataCollector）→ 生成（DigestGenerator）→
    upsert daily_digest（report_date unique，同日重生成覆盖）→
    report_metadata 伴随行（report_type="daily_digest", pool_id=NULL,
    format="markdown", file_path=NULL）→ 通知 hook

通知说明：``notify()`` 是 B7 的接线点——遍历所有 is_active 的
NotificationConfig，复用 NotificationService.send_notification
（config_id, report_id=伴随行 id）。这里只 import 不修改
NotificationService；邮件全文/Telegram 通道由 B7 在
NotificationService 内部按 report_type=="daily_digest" 分流。
通知失败只记日志，绝不影响出报主链路。
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.digest import DailyDigest
from app.models.notification import NotificationConfig
from app.models.scoring import ReportMetadata
from app.services.digest import delivery, review
from app.services.digest.collector import DigestDataCollector
from app.services.digest.context import PUBLIC_SCOPE, DigestContext
from app.services.digest.generator import DigestGenerator, DigestResult
from app.services.digest.prompts import SECTIONS
from app.services.digest.public_brief import EDITION, build_brief
from app.services.llm import trial

logger = logging.getLogger(__name__)

REPORT_TYPE = "daily_digest"


def public_digest_filter():
    """Legacy reports may contain private portfolio details in any section."""
    return DailyDigest.data_snapshot_json["scope"].as_string() == PUBLIC_SCOPE


def trial_replay_blocked(db: Session, target: date) -> bool:
    """A personal trial cannot regenerate a shared report.

    Even a failed run has diagnostic value. Never replace it with a second
    placeholder or repeat notification fanout while this restriction applies.
    """
    if not trial.enabled():
        return False
    return db.scalar(select(DailyDigest.id).where(DailyDigest.report_date == target)) is not None


class DailyDigestService:
    """聚合→生成→落库→伴随行→通知 的门面。"""

    def __init__(
        self,
        db: Session,
        collector: DigestDataCollector | None = None,
        generator: DigestGenerator | None = None,
    ) -> None:
        self.db = db
        self.collector = collector
        self.generator = generator

    # ------------------------------------------------------------------
    # 主流程
    # ------------------------------------------------------------------

    def generate(self, target_date: date | None = None, *, repair_failed: bool = False) -> DailyDigest:
        """生成指定日期（窗口结束日）的日报；同日重生成走 upsert 覆盖。

        整体异常（聚合/生成之外的 DB 错误等）→ status=failed 落库后
        re-raise，让调度层 ETLLog 记录失败。
        """
        collector = self.collector or DigestDataCollector(self.db)
        data_only = trial.enabled()

        from app.services.digest.collector import SHANGHAI

        today = datetime.now(SHANGHAI).date()
        target_date = target_date or today
        # Live feeds cannot reconstruct point-in-time evidence. Reject before upsert.
        if isinstance(collector, DigestDataCollector) and target_date != today:
            raise ValueError("Live digest collection only supports today's date")

        if trial.workflows():
            if target_date != today:
                raise ValueError("Subscription digest only supports today")
            return self._subscription_digest(collector, target_date, repair_failed)
        if repair_failed:
            raise ValueError("Subscription workflow unavailable")
        if data_only and trial_replay_blocked(self.db, target_date):
            raise ValueError("Existing public digest protected")
        digest = self._get_or_create(target_date)
        now = datetime.now(UTC)
        digest.status = "running"
        digest.started_at = now
        digest.error_msg = None
        self.db.commit()

        try:
            ctx = collector.collect(target_date)
            if data_only:
                result = build_brief(ctx)
            else:
                result = (self.generator or DigestGenerator()).generate(ctx)
            if not any(s.get("status") == "success" and s.get("chars", 0) > 0 for s in result.sections):
                raise ValueError("No usable digest sections")
            self._apply_result(digest, ctx, result)
            if review.enabled() and not data_only:
                # Never deliver a non-subscription replacement via the legacy notifier.
                digest.data_snapshot_json = {**digest.data_snapshot_json, "review": {"status":"pending"}}
                digest.status = "partial"
            if data_only:
                digest.data_snapshot_json = {
                    **digest.data_snapshot_json,
                    "edition": EDITION,
                    "snapshot_at": datetime.now(UTC).isoformat(),
                }

            metadata = self._upsert_report_metadata(digest)
            digest.report_metadata_id = metadata.id
            self.db.commit()
            self.db.refresh(digest)
        except Exception as exc:
            digest.status = "failed"
            digest.error_msg = str(exc)
            digest.finished_at = datetime.now(UTC)
            self.db.commit()
            raise

        # Never broadcast a data-only replacement for an authored report.
        if data_only or review.enabled():
            return digest

        # 通知是旁路：失败不影响已落库的报告
        try:
            self.notify(digest, metadata.id)
        except Exception as exc:  # noqa: BLE001 - 通知绝不阻塞主链路
            logger.warning("digest notify failed: %s", exc)

        return digest

    # ------------------------------------------------------------------
    # 通知 hook（B7 接线点）
    # ------------------------------------------------------------------

    def notify(self, digest: DailyDigest, report_metadata_id: int) -> list[dict[str, Any]]:
        """遍历 is_active 通知配置逐渠道推送。

        复用 ``NotificationService.send_notification(config_id,
        report_id=...)``；report_id 传 report_metadata 伴随行 id，
        B7 在 NotificationService 内部按 report_type=="daily_digest"
        分流到邮件全文 / Telegram 通道。failed 状态不推送。
        """
        if (digest.data_snapshot_json or {}).get("edition") in (EDITION, "m3_daily"):
            return []
        if digest.status not in ("success", "partial"):
            logger.info("digest %s status=%s, skip notify", digest.report_date, digest.status)
            return []

        from app.services.notification_service import NotificationService

        configs = (
            self.db.execute(
                select(NotificationConfig).where(
                    NotificationConfig.is_active.is_(True),
                    # system_alert 是 watchdog 内部 sink（auto_created），
                    # 不是真实外发渠道，推送只会记一条 failed 噪音日志。
                    NotificationConfig.channel_type != "system_alert",
                )
            )
            .scalars()
            .all()
        )
        results: list[dict[str, Any]] = []
        svc = NotificationService(self.db)
        for cfg in configs:
            try:
                res = svc.send_notification(
                    config_id=cfg.id, report_id=report_metadata_id
                )
            except Exception as exc:  # noqa: BLE001 - 单渠道失败不影响其他渠道
                logger.warning("digest notify config %s failed: %s", cfg.id, exc)
                res = {"success": False, "error": str(exc)}
            results.append({"config_id": cfg.id, **res})
        return results

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------

    def _subscription_digest(self, collector, target, repair_failed):
        """Called under the scheduler's daily lock. Publish only after seven valid outputs."""
        query = select(DailyDigest).where(DailyDigest.report_date == target)
        old = self.db.scalar(query)
        prior = None
        if old is not None:
            sections = old.sections_json or []
            if not (
                repair_failed
                and old.status in ("partial", "failed")
                and (old.data_snapshot_json or {}).get("scope") == PUBLIC_SCOPE
                and len(sections) == len(SECTIONS)
                and all(row.get("status") == "failed" for row in sections)
                and not old.llm_model
            ):
                raise ValueError("Existing public digest protected")
            prior = {
                "id": old.id, "status": old.status, "sections": sections,
                "started": old.started_at.isoformat() if old.started_at else None,
                "finished": old.finished_at.isoformat() if old.finished_at else None,
                "snapshot": old.data_snapshot_json, "title": old.title,
                "summary": old.summary_md, "content": old.content_md,
            }
        elif repair_failed:
            raise ValueError("No failed digest to repair")
        self.db.rollback()
        started = datetime.now(UTC)
        from app.services.llm.minimax_provider import subscription_model

        with trial.workflow("digest"):
            expected_model = subscription_model()
            if trial.preflight_blocked():
                raise trial.TrialPaused("MiniMax cooldown")
            ctx = collector.collect(target)
            snapshot = datetime.now(UTC)
            meta = ctx.snapshot_meta()
            counts = meta["package_rows"]
            if not any(counts.values()):
                raise ValueError("No public observations")
            gaps = [key for key, count in counts.items() if not count or key in ctx.degraded]
            self.db.rollback()  # Release the connection over the seven sequential HTTP calls.
            result = (self.generator or DigestGenerator()).generate(ctx)
        if not (
            result.llm_model == expected_model
            and result.summary_md.strip()
            and result.content_md.strip()
            and [s["key"] for s in result.sections] == [spec.key for spec in SECTIONS]
            and all(s["status"] == "success" and s["chars"] > 0 for s in result.sections)
        ):
            raise ValueError("Incomplete subscription digest")
        if review.enabled():
            with trial.workflow("digest"):
                from app.services.digest.correction import revise_daily

                meta["review"] = review.review_daily(ctx, result)
                result = revise_daily(ctx, result, meta)
        # Re-read instead of overwriting an intervening edition.
        current = self.db.scalar(query.with_for_update().execution_options(populate_existing=True))
        if prior:
            if (current is None or current.id != prior["id"] or current.status != prior["status"]
                    or current.sections_json != prior["sections"] or current.data_snapshot_json != prior["snapshot"]
                    or current.content_md != prior["content"] or current.summary_md != prior["summary"]
                    or current.title != prior["title"] or current.llm_model):
                raise ValueError("Digest changed during generation")
            digest = current
            meta["prior_failed_run"] = prior
        elif current is not None:
            raise ValueError("Existing public digest protected")
        else:
            digest = DailyDigest(report_date=target)
            self.db.add(digest)
        verdict = meta.get("review", {})
        approved = not gaps and review.kimi_review.approved(verdict) and result.status == "success"
        if gaps or (verdict and not approved):
            result.status = "partial"
        digest.started_at = started
        self._apply_result(digest, ctx, result)
        digest.data_snapshot_json = {
            **meta, "edition": "m3_daily", "snapshot_at": snapshot.isoformat(),
            "repaired": bool(prior), "coverage_gaps": gaps,
            "delivery_gate": ("blocked" if not approved else
                              "eligible" if delivery.enabled() else "disabled"),
        }
        digest.report_metadata_id = self._upsert_report_metadata(digest).id
        if approved:
            delivery.enqueue(self.db, "day", target)
        self.db.commit()
        self.db.refresh(digest)
        return digest

    def _get_or_create(self, report_date: date) -> DailyDigest:
        digest = (
            self.db.execute(
                select(DailyDigest).where(DailyDigest.report_date == report_date)
            )
            .scalars()
            .first()
        )
        if digest is None:
            digest = DailyDigest(report_date=report_date, status="pending")
            self.db.add(digest)
            self.db.flush()
        return digest

    def _apply_result(
        self, digest: DailyDigest, ctx: DigestContext, result: DigestResult
    ) -> None:
        digest.title = result.title
        digest.summary_md = result.summary_md
        digest.content_md = result.content_md
        digest.sections_json = result.sections
        digest.data_snapshot_json = ctx.snapshot_meta()
        digest.llm_model = result.llm_model
        digest.status = result.status
        digest.error_msg = None
        digest.finished_at = datetime.now(UTC)

    def _upsert_report_metadata(self, digest: DailyDigest) -> ReportMetadata:
        """report_metadata 伴随行：通知通道沿用 report_id 语义。

        同日重生成复用已有伴随行（report_type+report_date+pool_id NULL
        定位），避免通知日志关联到已废弃的旧行。
        """
        metadata = (
            self.db.execute(
                select(ReportMetadata).where(
                    ReportMetadata.report_type == REPORT_TYPE,
                    ReportMetadata.report_date == digest.report_date,
                    ReportMetadata.pool_id.is_(None),
                )
            )
            .scalars()
            .first()
        )
        if metadata is None:
            metadata = ReportMetadata(
                report_type=REPORT_TYPE,
                report_date=digest.report_date,
                pool_id=None,
                template_id=None,
                status="running",  # NOT NULL 占位，下方随即覆盖为终态
                format="markdown",
                file_path=None,
            )
            self.db.add(metadata)

        metadata.status = (
            "success" if digest.status in ("success", "partial") else "failed"
        )
        metadata.started_at = digest.started_at
        metadata.finished_at = digest.finished_at
        metadata.error_msg = digest.error_msg
        self.db.flush()
        return metadata
