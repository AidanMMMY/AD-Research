"""One-time delivery for administrator-created accounts. The caller verifies ownership at first change."""

import logging
import re
from html import escape
from pathlib import Path
from typing import Literal

from fastapi import HTTPException

from app.config import get_settings
from app.services.registration_service import validate_email_format
from app.services.transactional_email import send_email

_TEMPLATE = Path(__file__).resolve().parents[1] / "templates/email/account_opening.html"
log = logging.getLogger(__name__)


NOTICE_FIELDS = {
    "title": ("你的研究工作台已开通", "你的密码已重置"),
    "intro": (
        "欢迎加入 AlloyResearch。完成首次登录，开始记录你的第一条研究判断。",
        "请使用新的临时密码登录并设置新密码。",
    ),
    "badge": ("账号已开通", "账号安全"),
    "headline": ("欢迎来到你的研究工作台", "你的密码已重置"),
    "greeting": (
        "很高兴你也来了。下次遇到一家有意思的公司，我们先各自写下判断，再聊聊彼此看到了什么。",
        "管理员已为你重置登录密码，原密码和旧会话已失效。如果你未申请重置，请立即联系管理员。",
    ),
    "next_login": ("首次登录", "下次登录"),
    "footer": ("如果你不认识邀请人，请勿登录或转发。", "请不要向任何人提供你的临时密码。"),
}


def notice_subject(reset: bool) -> str:
    return "AlloyResearch · " + NOTICE_FIELDS["title"][int(reset)]


def render_notice(
    username: str, password: str, link: str, *, reset: bool = False
) -> tuple[str, str]:
    fields = {key: values[int(reset)] for key, values in NOTICE_FIELDS.items()}
    fields.update(username=username, password=password, login_link=link)
    html = re.sub(
        r"{{([a-z_]+)}}",
        lambda m: escape(fields[m[1]]),
        _TEMPLATE.read_text(encoding="utf-8"),
    )
    text = (
        f"AlloyResearch · {fields['title']}\n\n{fields['greeting']}\nFrom your friend, Aidan\n\n"
        f"用户名：{username}\n临时密码（请选择并复制密码，不含空格）\n{password}\n\n"
        f"临时密码自签发起 24 小时内有效，重新发送后旧密码立即失效。\n登录并设置新密码：{link}\n新密码至少 8 位，同时包含英文字母和数字。"
        "请勿转发此邮件，改密后请删除。\n"
        "从自选和研究跟踪开始，核对公告变化、检验估值假设，复盘组合风险与投资判断。"
        f"\n{fields['footer']}"
    )
    return html, text


def prepare_notice(
    email: str, username: str, password: str, *, reset: bool = False
) -> tuple[str, str, str]:
    address = email.strip()
    if (
        validate_email_format(address)
        or any(ord(c) < 32 for c in email + username)
        or username.strip() != username
        or not username
    ):
        raise HTTPException(422, "请核对通知邮箱和用户名")
    settings = get_settings()
    base = settings.frontend_base_url.rstrip("/")
    if not (
        settings.smtp_host
        and settings.smtp_user
        and settings.smtp_password
        and (settings.smtp_port == 465 or settings.smtp_use_tls)
        and base == "https://www.alloyresearch.net"
    ):
        raise HTTPException(503, "请检查安全邮件通道及正式站点地址")
    return address, *render_notice(username, password, base + "/login", reset=reset)


def send_notice(
    address: str, username: str, password: str, *, reset: bool = False
) -> Literal["sent", "failed"]:
    # Do not automatically send twice if the provider loses the final acknowledgement.
    try:
        address, html, text = prepare_notice(address, username, password, reset=reset)
        if send_email(address, notice_subject(reset), html, text, retry_once=False):
            return "sent"
    except Exception as exc:
        log.warning("Account notice failed (%s)", type(exc).__name__)
    return "failed"
