"""Application configuration using Pydantic Settings.

Loads configuration from environment variables and .env files.
Use `get_settings()` to retrieve a cached Settings instance.
"""

import logging
import os
from functools import lru_cache
from typing import Annotated

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

# Keep plain str access for SDKs, but omit credentials from tracebacks and repr.
_SensitiveStr = Annotated[str, Field(repr=False)]

# P0-7 (2026-07-16): ``SECRET_KEY`` must not ship with the well-known
# placeholder that was previously hard-coded as the default in this
# file. The set of "known-bad" values covers both the original
# placeholder and a few variants seen in commits / tutorials so a
# stray ``AUTH_SECRET_KEY=secret`` / ``change-me`` no longer reaches a
# production process silently. The validation runs once at module
# import time (``auth_settings = AuthSettings()`` below) so a bad
# value prevents the process from starting.
#
# In development (``APP_ENV=development``) we log a warning instead of
# refusing to start — local Docker compose + pytest setups historically
# rely on the placeholder to keep ``.env`` files out of git.
_KNOWN_BAD_SECRET_KEYS: frozenset[str] = frozenset(
    {
        "your-secret-key-change-in-production",
        "your-secret-key",
        "change-me",
        "changeme",
        "secret",
        "secret-key",
        "default-secret-key",
        "",
    }
)
_DEV_PLACEHOLDER_SECRET_KEY = "your-secret-key-change-in-production"


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Database
    database_url: _SensitiveStr = "postgresql+psycopg2://etf:etf_research_password@localhost:5432/ad_research"

    # Redis
    redis_url: _SensitiveStr = "redis://localhost:6379/0"
    # Empty keeps the shared Redis deployment. Use a separate server for eviction.
    cache_redis_url: _SensitiveStr = ""

    # Data provider
    tushare_token: _SensitiveStr = ""

    # US market data providers (free tiers sufficient for hobby use)
    finnhub_api_key: _SensitiveStr = ""  # https://finnhub.io/register (60 req/min free)
    tiingo_api_key: _SensitiveStr = ""  # https://www.tiingo.com/account/token (1k/day free)
    fmp_api_key: _SensitiveStr = ""  # https://site.financialmodelingprep.com (250/day free)

    # Macro data (free with registration, takes ~2 minutes)
    fred_api_key: _SensitiveStr = (
        ""  # https://fred.stlouisfed.org/docs/api/api_key.html (US macro: GDP/CPI/unemployment/yields)
    )
    bls_api_key: _SensitiveStr = (
        ""  # https://data.bls.gov/registrationEngine/ (optional — public API works w/o key but rate-limited)
    )
    bea_api_key: _SensitiveStr = ""  # https://apps.bea.gov/API/signup/ (optional — same as BLS)

    # Binance / Crypto (public REST endpoints do not require API key)
    binance_api_key: _SensitiveStr = ""  # https://www.binance.com/en/my/settings/api-management
    binance_api_secret: _SensitiveStr = ""  # Needed only for account/trading endpoints (Phase 3)

    # Binance trading (Phase 3 – live trading)
    # Testnet: https://testnet.binance.vision/
    # Production: https://www.binance.com/
    binance_testnet_key: _SensitiveStr = ""  # Testnet API key
    binance_testnet_secret: _SensitiveStr = ""  # Testnet API secret
    binance_trading_enabled: bool = False  # Master switch — must be True for live orders
    binance_max_order_value_usdt: float = 100.0  # Max USDT per single order
    binance_max_daily_loss_usdt: float = 500.0  # Max daily realised loss before circuit-breaker
    binance_max_daily_orders: int = 20  # Max orders per calendar day
    binance_market_order_slippage: float = (
        0.001  # Slippage buffer for MARKET order risk checks (0.1%)
    )

    # AI / LLM — 主链路是 MiniMax（provider 直接读 MINIMAX_API_KEY /
    # MINIMAX_CN_API_KEY env）；DeepSeek 仅作 legacy 回滚路径保留。
    deepseek_api_key: _SensitiveStr = ""  # legacy rollback: https://platform.deepseek.com/

    # Per-user daily cap on the research-reports "生成摘要" on-demand
    # endpoint. Counted in Redis with a 24h TTL keyed by user + date.
    research_report_summarize_daily_limit: int = 100

    # Per-user daily cap on the news "/translate" on-demand endpoint.
    # Counted in Redis with a 24h TTL keyed by user + date. Same shape
    # as research_report_summarize_daily_limit so the two endpoints
    # can't surprise each other in the future.
    news_translate_daily_limit: int = 50
    # 情绪管线 LLM 并发（2026-11-08：20→3，429 风暴治理；env 可调）
    sentiment_llm_concurrency: int = 3

    # M22-3 (2026-07-05) — ``/api/v1/news/health`` returns an
    # ``ai_cleanup_24h`` block with the share of fetched articles
    # whose LLM (MiniMax default) cleanup actually ran
    # (``ai_cleanup_status = 'cleaned'``). When ``cleaned_pct`` drops
    # below this threshold the dashboard flips the alert card on.
    # Skipped (LLM unconfigured) rows are excluded from the denominator
    # so an entirely-off environment does not page anyone.
    news_ai_cleanup_alert_pct: float = 70.0

    # News full-content pipeline (2026-07-21). Articles get their body
    # fetched at ingestion time (local trafilatura extraction → Jina
    # Reader → LLM-from-HTML fallback) so the detail page can render the
    # cleaned body immediately instead of waiting for the lazy fetch.
    # ``news_content_fetch_on_ingest`` toggles the inline fetch right
    # after a crawler persists new rows; ``news_content_ingest_time_budget_sec``
    # bounds how long a single crawl tick may spend on it (the 10-minute
    # scheduler job drains whatever is left). ``news_content_llm_fallback``
    # enables the LLM extraction tier used when both deterministic
    # extractors fail to find a real body.
    news_content_fetch_on_ingest: bool = True
    news_content_ingest_time_budget_sec: int = 120
    news_content_llm_fallback: bool = True
    # 2026-10-12 token 治理：LLM 正文抽取层（tier-3）加重要性门。
    # tier-1（trafilatura）与 tier-2（Jina Reader）不受门控——只有两者
    # 都失败时的 LLM 兜底被门。单篇 LLM 抽取可达 ~8k tok，Jina 欠费
    # 窗口期它是唯一全文来源，曾对全部入库文章无差别开火。现在只对
    # importance >= 门的文章启用（与正文翻译/摘要同一道门槛：不值得
    # 翻译的文章也不值得花 8k tok 救正文）。NULL（分类管线尚未落章）
    # 一律不烧——入库即抓的新文先走确定性层，等分类落章后由
    # ``news_full_content_10m`` drain 自动捡回，不丢正文。
    news_content_llm_min_importance: int = 3

    # Jina Reader API key (2026-07-29). Optional. Jina blocks anonymous
    # access to abuse-heavy domains (e.g. investing.com answers HTTP 403
    # "AbuseAlleviationError" without a key); a key lifts the block and
    # raises the rate limit. Empty = free anonymous tier. Env:
    # ``JINA_API_KEY``.
    jina_api_key: _SensitiveStr = ""

    # News auto-translation pipeline (2026-07-26). Non-Chinese articles
    # get their title + body translated to Chinese at ingestion time so
    # the list/detail pages can render Chinese-first without waiting for
    # the on-demand ``/translate`` button. The ingest-time pass runs
    # inline in the crawl tick, bounded by
    # ``news_translation_ingest_time_budget_sec``; whatever is left
    # (plus backfill of older rows) is drained by the 10-minute
    # scheduler job, ``news_translation_batch_size`` articles per tick.
    news_translation_on_ingest: bool = True
    news_translation_ingest_time_budget_sec: int = 90
    # 2026-07-29: 50 -> 200 per tick + 4 worker threads. The serial
    # drain managed ~285 articles/hour (12.6s/article for title+body)
    # against a ~240/hour non-Chinese inflow, so the backlog never
    # shrank — ~20k all-time rows untranslated and unlucky rows pushed
    # out of the newest-first window starved for days (the 2026-07-30
    # Korean-article incident). With 4x concurrency a 200-row batch
    # fits the 600s drain budget at idle-latency; under MiniMax
    # server-side queueing (measured 30-160s/call when several drain
    # jobs run concurrently) the budget simply caps the batch early —
    # either way throughput is a multiple of the old serial loop.
    # Cost: the body call is the expensive one (~2-4k tokens in/out per
    # article on MiniMax); the ~20k-row backfill is a one-off ~80M-token
    # spend, steady-state is just the daily inflow.
    news_translation_batch_size: int = 200
    # Worker threads for the translation batch loop (ingest + drain).
    # LLM calls are pure I/O wait; each worker uses its own DB session.
    # Keep modest so we don't trip MiniMax rate limits alongside the
    # summary/sentiment jobs sharing the same provider.
    news_translation_concurrency: int = 4
    # 2026-08-25 token plan 治理：正文翻译加重要性门。正文调用是全站
    # 最大 LLM 开销（实测 ~6-7k 篇/天 × 2-4k tok ≈ 20M tok/天）；
    # 标题翻译不受门控（单篇 ~80 tok，保住中文信息流体验）。
    # importance 由分类管线落值——NULL（未分类）的行先只翻标题，
    # 分类落值 >= 门后由 drain 自动捡回正文；WHERE 层排除不占窗口，
    # 不会重演 2026-07-31 毒丸堵窗。生产 7 日数据：已分类行 >=3 占
    # ~69%，预计正文翻译量砍 ~90%。
    news_translation_body_min_importance: int = 3

    # News AI one-sentence summary pipeline (方向 D, 2026-07-29). The
    # 10-minute ``news_summarize_10m`` drain job generates a ≤80-char
    # Chinese digest for articles with ``importance >= 3`` that still
    # lack ``summary_zh``. 20/tick = ~2,880/day capacity; each call is
    # ~1.5-2k input tokens (title + ≤4k chars of body) + <100 output
    # tokens, so a full day at capacity costs roughly 4-6M input tokens
    # on MiniMax — kept deliberately below the translation batch (50)
    # because only ≥3-importance rows qualify and the gate already
    # filters most of the ~1k/day inflow down to a few hundred.
    news_summary_batch_size: int = 20
    # 摘要重要性门（原硬编码 3，2026-08-25 参数化）——想再省 token 时
    # 提到 4 即可，无需改代码。
    news_summary_min_importance: int = 3

    # Xueqiu (雪球) cookie — raw "Cookie:" header value from a logged-in
    # browser session. Must include xq_a_token=...; u=...; device_id=...
    # The crawler is read-only and never attempts to log in.
    xueqiu_cookie: _SensitiveStr = ""

    # SEC EDGAR — data.sec.gov requires a descriptive User-Agent per
    # https://www.sec.gov/os/accessing-edgar-data. Set this to a real
    # contact (name + email) so SEC can reach us if we misbehave;
    # their firewall rejects generic placeholders like
    # "admin@example.com". The default below is for local development
    # only — please override ``SEC_USER_AGENT`` in production / staging.
    sec_user_agent: str = "AlloyResearch research@alloy-research.local"

    # News crawler tuning
    xueqiu_per_minute: int = 30  # Per-instance rate limit
    xueqiu_batch_size: int = 50  # Symbols per scheduler tick
    xueqiu_posts_per_symbol: int = 20  # Posts per timeline page
    xueqiu_user_cache_ttl_days: int = 7  # How long to keep user profiles

    # WeChat RSS via wewe-rss (self-hosted). When ``wechat_rss_base_url``
    # is unset / unreachable the WeChat crawler is a silent no-op so the
    # rest of the news pipeline keeps running. ``wechat_rss_feed_id`` is
    # the comma-separated list of feed ids to subscribe to (one per
    # WeChat public account); see docs/dev-notes/20260704-wechat-rss-integration.md.
    wechat_rss_base_url: _SensitiveStr = "http://localhost:4000"
    wechat_rss_feed_id: str = ""  # e.g. "MP_WXS_1234567890" (泽平宏观)
    # Optional per-feed identity map so posts from different WeChat
    # accounts get distinct ``source`` names instead of the shared
    # "wechat_zeping". Format: "feed_id:slug:display_name,..." — the
    # display name may contain Chinese but no ':' or ','. Feeds listed
    # here are crawled in addition to ``wechat_rss_feed_id``; mapped
    # feeds emit source "wechat_{slug}" with the display name as author
    # fallback and extra["account_name"].
    # Example: "MP_WXS_111:zeping:泽平宏观,MP_WXS_222:macrowatch:宏观瞭望"
    wechat_rss_feed_map: str = ""
    wechat_rss_timeout_seconds: float = 10.0
    # AI marketing filter — set to False to disable the LLM re-classify
    # pass (the heuristic blocklist is always applied).
    wechat_marketing_filter_llm_enabled: bool = True

    # Application
    app_env: str = "development"
    log_level: str = "INFO"

    # SMTP / Email
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: _SensitiveStr = ""
    smtp_from: str = ""
    smtp_use_tls: bool = True

    # Notification encryption (used by NotificationService to encrypt
    # sensitive webhook/email credentials at rest). Kept here rather than
    # AuthSettings because it is not an authentication concern.
    notification_encryption_key: _SensitiveStr = ""

    # 每日夜间 AI 综合研报（Daily Digest, 2026-08-03）。全局一份报告，
    # 自选/持仓透视取"主用户"的 UserFavorite ∪ PaperTradePosition。
    digest_primary_username: str = "aidan"

    # Deployment dashboard (Vercel-like admin page)
    github_token: _SensitiveStr = ""  # GitHub personal access token for Actions API
    github_repo: str = ""  # e.g. "owner/repo-name"
    deploy_docker_socket: str = "/var/run/docker.sock"

    # CORS: comma-separated list of allowed origins. Empty falls back to a
    # localhost-only dev default (Vite + Next.js). For production set
    # CORS_ORIGINS to the exact frontend origin(s) — never use "*" with
    # credentials.
    cors_origins: str = ""

    # Frontend base URL (self-registration, 2026-10-25): the magic-link
    # email button and the /auth/verify-link 302 both target this origin
    # (/register/verify route). Override in production with FRONTEND_BASE_URL.
    frontend_base_url: str = "http://localhost:5173"

    # Constants
    api_v1_prefix: str = "/api/v1"
    project_name: str = "AlloyResearch"

    @property
    def cors_origins_list(self) -> list[str]:
        """Return parsed CORS origin list.

        Resolution order:
          1. CORS_ORIGINS env var (comma-separated, e.g.
             "https://app.example.com,https://admin.example.com").
             A bare "*" is accepted ONLY when APP_ENV=development, for
             local/test convenience. In production the wildcard is dropped
             silently.
          2. Development fallback — localhost Vite (5173) + Next.js (3000).
          3. Non-dev fallback — empty list (no cross-origin allowed).
        """
        if self.cors_origins.strip():
            origins = [o.strip() for o in self.cors_origins.split(",") if o.strip()]
        elif self.is_development:
            origins = ["http://localhost:5173", "http://localhost:3000"]
        else:
            origins = []

        # Wildcard is only legal in development.
        if "*" in origins and not self.is_development:
            origins = [o for o in origins if o != "*"]

        return origins

    @property
    def is_development(self) -> bool:
        """Return True if running in development mode."""
        return self.app_env.lower() == "development"


class AuthSettings(BaseSettings):
    """Authentication settings loaded from environment variables.

    Never commit plaintext passwords to source control. Set these via
    environment variables or a secrets manager in production.

    P0-7: the ``SECRET_KEY`` field has no safe hard-coded default. A
    bare ``your-secret-key-change-in-production`` placeholder would let
    a misconfigured deployment mint tokens with a publicly-known key,
    so we ship ``SECRET_KEY=""`` and refuse to construct the settings
    object if the resolved value is one of the well-known placeholders.
    """

    SECRET_KEY: _SensitiveStr = ""
    SESSION_IDLE_MINUTES: int = Field(default=120, ge=5, le=1440)
    SESSION_MAX_HOURS: int = Field(default=168, ge=1, le=720)
    ADMIN_IDLE_MINUTES: int = Field(default=30, ge=5, le=1440)
    ADMIN_MAX_HOURS: int = Field(default=12, ge=1, le=720)
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24  # 1 day
    ADMIN_USERNAME: str = "admin"
    ADMIN_PASSWORD: _SensitiveStr = ""
    # Self-registration master switch (2026-10-25). Default off: flip it
    # only after walking the full email → verify → login flow once. When
    # off, POST /auth/register 404s and the unverified-email login gate is
    # inactive, so existing deployments behave exactly as before.
    REGISTRATION_ENABLED: bool = False

    # ── 静态数据 API Key（2026-11-04，外部只读数据消费方专用）──
    # X-API-Key 请求头直接放行（无需 JWT 登录/续期），映射到专用服务账号
    # （普通 user 角色：admin/交易域天然不可达）。撤销=换 key；置空=关闭通道。
    DATA_API_KEY: _SensitiveStr = ""
    DATA_API_USERNAME: str = "external_data_1"
    # Password-reset master switch (2026-10-25). Independent of registration
    # because most existing accounts have no email on file — enable only for
    # a small verified cohort first. When off, the forgot/reset endpoints
    # 404 exactly like /register does.
    PASSWORD_RESET_ENABLED: bool = False

    model_config = SettingsConfigDict(
        env_prefix="AUTH_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @classmethod
    def _enforce_secret_key(cls, value: str) -> str:
        # Default to "development" when APP_ENV is unset so local
        # ``python -c "from app.main import app"`` smoke tests keep
        # working with the historical dev placeholder.
        app_env = os.environ.get("APP_ENV", "development")
        is_dev = app_env.lower() == "development"
        # In development we allow the empty default + the historical
        # dev placeholder so the project still boots locally without a
        # pre-configured ``.env``. In production (or any other env) the
        # placeholder is rejected outright.
        if value == _DEV_PLACEHOLDER_SECRET_KEY and is_dev:
            logger.warning(
                "[config] AUTH_SECRET_KEY is the development placeholder. "
                "This is allowed only because APP_ENV=development; production "
                "deployments MUST override AUTH_SECRET_KEY."
            )
            return value
        if value == _DEV_PLACEHOLDER_SECRET_KEY and not is_dev:
            raise RuntimeError(
                "AUTH_SECRET_KEY is the development placeholder but "
                f"APP_ENV={app_env!r}. Refusing to start. Set AUTH_SECRET_KEY "
                "to a high-entropy random string (>= 32 bytes)."
            )
        if not value:
            if is_dev:
                # Default ``""`` when AUTH_SECRET_KEY is unset + dev mode.
                # We synthesize the dev placeholder so JWT signing keeps
                # working through the rest of the app without manual env
                # tweaks. The warning still fires because the property
                # *value* is unsafe.
                logger.warning(
                    "[config] AUTH_SECRET_KEY is unset; using the development "
                    "placeholder. Set AUTH_SECRET_KEY to a high-entropy random "
                    "string before going to production."
                )
                return _DEV_PLACEHOLDER_SECRET_KEY
            raise RuntimeError(
                "AUTH_SECRET_KEY is unset. Refusing to start. Set "
                "AUTH_SECRET_KEY to a high-entropy random string (>= 32 bytes)."
            )
        # Any other known-bad value (e.g. "secret", "changeme") is
        # rejected in every environment.
        if value in (_KNOWN_BAD_SECRET_KEYS - {_DEV_PLACEHOLDER_SECRET_KEY}):
            raise RuntimeError(
                "AUTH_SECRET_KEY matches a well-known placeholder "
                f"({sorted(_KNOWN_BAD_SECRET_KEYS)!r}). Refusing to start "
                "with an insecure JWT signing key. Set AUTH_SECRET_KEY to a "
                "high-entropy random string (>= 32 bytes)."
            )
        if len(value) < 32:
            raise RuntimeError(
                "AUTH_SECRET_KEY is too short (< 32 chars). Use a high-entropy "
                'random string such as `python -c "import secrets; print(secrets.token_urlsafe(48))"`.'
            )
        return value


# Pydantic v2 calls ``model_validator`` / ``field_validator`` AFTER the
# value has been sourced from env / .env. We use ``model_post_init__``
# on the constructed instance so the safety check runs after env merge
# but before any caller can read ``auth_settings.SECRET_KEY``.
_orig_init = AuthSettings.__init__


def _auth_settings_init(self, **data):  # type: ignore[no-untyped-def]
    _orig_init(self, **data)
    self.__dict__["SECRET_KEY"] = AuthSettings._enforce_secret_key(self.SECRET_KEY)


AuthSettings.__init__ = _auth_settings_init  # type: ignore[assignment]


auth_settings = AuthSettings()


class PushSettings(BaseSettings):
    """APNs & push notification configuration."""

    apns_key_path: str = ""  # Path to .p8 private key
    apns_key_id: str = ""  # Key ID from Apple Developer
    apns_team_id: str = ""  # Apple Developer Team ID
    apns_topic: str = ""  # App Bundle ID
    apns_use_sandbox: bool = True  # Use sandbox for dev, production for release

    model_config = SettingsConfigDict(
        env_prefix="APNS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


push_settings = PushSettings()


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance.

    The instance is cached to avoid re-reading environment variables
    on every call.
    """
    return Settings()
