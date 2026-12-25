"""Administrator-only samples. No real notification, credential or report is read."""

from base64 import b64encode
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Literal

from fastapi import HTTPException

from app.config import get_settings
from app.core.redis_client import get_redis_client
from app.services import account_opening, registration_service
from app.services.desk_mail import render_desk_verification
from app.services.notification_service import NotificationService
from app.services.research_desk import render_desk_reminder
from app.services.transactional_email import send_email

SampleKind = Literal[
    "opening", "reset", "verify", "recover", "registered", "desk_verify", "reminder", "digest"
]


def sample(kind: SampleKind) -> tuple[str, str, str]:
    link = "https://www.alloyresearch.net/login"
    if kind in ("opening", "reset"):
        reset = kind == "reset"
        return account_opening.notice_subject(reset), *account_opening.render_notice(
            "SampleReader", "DEMO-ONLY", link, reset=reset
        )
    if kind == "verify":
        return registration_service.render_verification_email("DEMO", link)
    if kind == "recover":
        return registration_service.render_password_reset_email("DEMO", link)
    if kind == "registered":
        return registration_service.render_already_registered_notice()
    if kind == "desk_verify":
        return render_desk_verification("DEMO")
    if kind == "reminder":
        return render_desk_reminder()
    subject, text, html = NotificationService.render_digest_email(
        date(2026, 1, 1),
        SimpleNamespace(
            title="研究工作台 · 排版示例",
            summary_md="这是一封样信，不含真实市场数据。",
            content_md="## 今日观察\n\n- 核对公告日期\n- 更新研究记录",
        ),
    )
    return subject, html, text


def preview(kind: SampleKind):
    subject, html, text = sample(kind)
    if "cid:alloy-horizon" in html:
        image = Path(__file__).resolve().parents[1] / "templates/email/horizon.png"
        html = html.replace(
            "cid:alloy-horizon", "data:image/png;base64," + b64encode(image.read_bytes()).decode()
        )
    return {"subject": subject, "html": html, "text": text}


def deliver(kind: SampleKind, address: str, actor: int) -> bool:
    settings = get_settings()
    if not (
        settings.smtp_host
        and settings.smtp_user
        and settings.smtp_password
        and (settings.smtp_port == 465 or settings.smtp_use_tls)
        and settings.frontend_base_url.rstrip("/") == "https://www.alloyresearch.net"
    ):
        raise HTTPException(503, "请检查安全邮件通道及正式站点地址")
    try:
        granted = get_redis_client().set(f"mail:sample:admin:{actor}", "1", nx=True, ex=60)
    except Exception as exc:
        raise HTTPException(503, "发送保护暂不可用") from exc
    if not granted:
        raise HTTPException(429, "每分钟最多发送一封样信，请稍后重试")
    subject, html, text = sample(kind)
    return send_email(address, "【样信 · 无需操作】" + subject, html, text, retry_once=False)
