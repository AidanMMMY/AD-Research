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


def render_notice(username: str, password: str, link: str) -> tuple[str, str]:
    fields = {"username": username, "password": password, "login_link": link}
    html = re.sub(
        r"{{(username|password|login_link)}}",
        lambda m: escape(fields[m[1]]),
        _TEMPLATE.read_text(encoding="utf-8"),
    )
    text = (
        "你的 AlloyResearch 账号已开通。\n\n"
        "很高兴你也来了。下次遇到一家有意思的公司，我们先各自写下判断，再聊聊彼此看到了什么。\n"
        "From your friend, Aidan\n\n"
        f"用户名：{username}\n临时密码：{password}\n"
        f"临时密码自签发起 24 小时内有效，重新发送后旧密码立即失效。\n登录并设置新密码：{link}\n新密码至少 8 位，同时包含英文字母和数字。"
        "请勿转发此邮件，改密后请删除。\n"
        "从自选和研究跟踪开始，核对公告变化、检验估值假设，复盘组合风险与投资判断。"
        "\n如未申请开通，请勿登录，并联系邀请人。"
    )
    return html, text


def prepare_notice(email: str, username: str, password: str) -> tuple[str, str, str]:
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
    return address, *render_notice(username, password, base + "/login")


def send_notice(address: str, username: str, password: str) -> Literal["sent", "failed"]:
    # Do not automatically send twice if the provider loses the final acknowledgement.
    try:
        address, html, text = prepare_notice(address, username, password)
        if send_email(
            address, "AlloyResearch · 你的研究工作台已开通", html, text, retry_once=False
        ):
            return "sent"
    except Exception as exc:
        log.warning("Account notice failed (%s)", type(exc).__name__)
    return "failed"
