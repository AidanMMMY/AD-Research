"""FastAPI dependency injection utilities.

Provides database session, service instance, and auth dependencies for all API routes.
"""

from collections.abc import Generator
from datetime import UTC, datetime

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from sqlalchemy.orm import Session

from app.config import auth_settings, get_settings
from app.core.database import SessionLocal
from app.core.redis_client import is_token_blacklisted
from app.models.refresh_token import RefreshToken
from app.models.user import User
from app.schemas.auth import UserResponse
from app.services.analysis_service import AnalysisService
from app.services.attribution_service import AttributionService
from app.services.backtest_service import BacktestService
from app.services.cninfo_report_service import CninfoReportService
from app.services.etf_scanner_service import ETFScannerService
from app.services.etf_service import ETFService
from app.services.favorite_service import FavoriteService
from app.services.indicator_service import IndicatorService
from app.services.listing_event_service import ListingEventService
from app.services.market_data_service import MarketDataService
from app.services.notification_service import NotificationService
from app.services.paper_trading_service import PaperTradingService
from app.services.pool_enhancement_service import PoolEnhancementService
from app.services.pool_service import PoolService
from app.services.report_service import ReportService
from app.services.research_report_service import ResearchReportService
from app.services.risk_analysis_service import RiskAnalysisService
from app.services.scoring_service import ScoringService
from app.services.screening_service import ScreeningService
from app.services.sector_rotation_service import SectorRotationService
from app.services.session_policy import deadline
from app.services.signal_service import SignalService
from app.services.stock_fundamental_service import StockFundamentalService
from app.services.strategy_comparison_service import StrategyComparisonService
from app.services.strategy_service import StrategyService

__all__ = [
    "ACCESS_AUDIENCE",
    "get_current_user",
    "get_current_user_allow_password_change",
    "get_db",
    "require_admin",
    "get_etf_service",
    "get_pool_service",
    "get_market_data_service",
    "get_indicator_service",
    "get_analysis_service",
    "get_scoring_service",
    "get_screening_service",
    "get_pool_enhancement_service",
    "get_report_service",
    "get_risk_analysis_service",
    "get_sector_rotation_service",
    "get_etf_scanner_service",
    "get_notification_service",
    "get_strategy_service",
    "get_backtest_service",
    "get_cninfo_report_service",
    "get_signal_service",
    "get_attribution_service",
    "get_strategy_comparison_service",
    "get_favorite_service",
    "get_paper_trading_service",
    "get_stock_fundamental_service",
    "get_listing_event_service",
    "get_research_report_service",
]


ACCESS_AUDIENCE = "alloyresearch-api"
security = HTTPBearer(auto_error=False)


# FastAPI route templates, relative to api_v1_prefix. New routes are closed
# until explicitly reviewed against the external data handover contract.
DATA_API_GET_ROUTES = frozenset(
    {
        "/analysis/correlation",
        "/analysis/ranking",
        "/analysis/screen",
        "/analysis/sector-rotation",
        "/analysis/sector-rotation/sectors",
        "/analysis/sector-rotation/sectors/{sector}/constituents",
        "/cninfo-reports",
        "/cninfo-reports/coverage",
        "/cninfo-reports/{report_id}",
        "/cninfo-reports/{report_id}/download",
        "/crypto",
        "/crypto/markets/list",
        "/crypto/{code}",
        "/crypto/{code}/history",
        "/crypto/{code}/indicators",
        "/crypto/{code}/indicators/history",
        "/crypto/{code}/score",
        "/crypto/{code}/signals",
        "/digest",
        "/digest/by-date/{date_str}",
        "/digest/latest",
        "/digest/latest/summary",
        "/digest/{digest_id}",
        "/etf-holdings/coverage/latest",
        "/etf-holdings/coverage/{snapshot_date}",
        "/etf-holdings/refresh/status",
        "/etf-holdings/stats",
        "/etf-holdings/unavailable",
        "/etfs",
        "/etfs/boards/list",
        "/etfs/categories/list",
        "/etfs/countries/list",
        "/etfs/currencies/list",
        "/etfs/industries/list",
        "/etfs/listing-markets/list",
        "/etfs/managers/list",
        "/etfs/markets/list",
        "/etfs/options",
        "/etfs/sectors/list",
        "/etfs/sub-categories/list",
        "/etfs/underlying-indices/list",
        "/etfs/{code}",
        "/etfs/{code}/holdings",
        "/etfs/{code}/holdings/diff",
        "/etfs/{code}/holdings/snapshots",
        "/etfs/{code}/sparkline",
        "/etl/status",
        "/fund-flow/etf",
        "/fund-flow/individual",
        "/fund-flow/individual/{ts_code}",
        "/fund-flow/market",
        "/fund-flow/sector",
        "/fund-flow/sector/{sector_name:path}",
        "/fund-flow/signals",
        "/fund-flow/signals/{ts_code}",
        "/futures/contracts",
        "/futures/daily",
        "/futures/dashboard",
        "/futures/leaderboard",
        "/futures/stats",
        "/indicators/batch/latest",
        "/indicators/{code}",
        "/indicators/{code}/history",
        "/learning/bookmarks",
        "/learning/feed",
        "/learning/topics",
        "/listing-events",
        "/listing-events/facets",
        "/listing-events/{event_id}",
        "/macro/codes",
        "/macro/indicators",
        "/macro/indicators-list",
        "/macro/indicators/{code}",
        "/macro/indicators/{code}/detail",
        "/macro/indices/global",
        "/macro/latest",
        "/market-data/snapshot",
        "/market-data/{code}/history",
        "/microstructure/facets",
        "/microstructure/hsgt",
        "/microstructure/lhb",
        "/microstructure/margin",
        "/microstructure/restricted-releases",
        "/microstructure/summary",
        "/news",
        "/news/event-signals",
        "/news/health",
        "/news/retail-sentiment/{symbol}",
        "/news/stats/sources",
        "/news/watchlist",
        "/news/{article_id}",
        "/reports",
        "/research-reports",
        "/research-reports/facets",
        "/research-reports/{report_id}",
        "/scores",
        "/scores/templates",
        "/scores/{etf_code}",
        "/screen",
        "/screen/categories",
        "/screen/presets",
        "/search-trends",
        "/search-trends/compare",
        "/search-trends/dashboard",
        "/sec-filings",
        "/sec-filings/by-accession/{accession_number}",
        "/sec-filings/coverage",
        "/sec-filings/{filing_id}",
        "/sector-rotation",
        "/sector-rotation/sectors",
        "/sector-rotation/sectors/{sector}/constituents",
        "/signals",
        "/signals/latest",
        "/stock-fundamentals/{code}",
        "/stocks",
        "/stocks/{code}",
        "/stocks/{code}/financials",
    }
)


def _require_data_read(request: Request) -> None:
    route = getattr(request.scope.get("route"), "path", "")
    prefix = get_settings().api_v1_prefix
    if (
        request.method != "GET"
        or not route.startswith(prefix)
        or route.removeprefix(prefix) not in DATA_API_GET_ROUTES
    ):
        raise HTTPException(status_code=403, detail="External account is restricted to data reads")


def _authenticate_data_api_key(api_key: str, request: Request) -> UserResponse:
    """Accept only reviewed GET endpoints under the dedicated, non-admin identity."""
    import hmac

    expected = auth_settings.DATA_API_KEY
    if not expected or not hmac.compare_digest(api_key.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="Invalid API key")
    _require_data_read(request)
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.username == auth_settings.DATA_API_USERNAME).first()
        if not user or user.role != "user" or not user.is_active or user.must_change_password:
            # Same 401 for all cases: no information about the service user.
            raise HTTPException(status_code=401, detail="Invalid API key")
        return UserResponse(
            id=user.id,
            username=user.username,
            nickname=user.nickname,
            role=user.role,
            must_change_password=False,
        )
    finally:
        db.close()


def _authenticate_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None,
    *,
    allow_password_change: bool,
) -> UserResponse:
    """All JWT entry points, including SSE, require a live login session."""
    if credentials is None:
        raise HTTPException(status_code=401, detail="Invalid token")
    try:
        payload = jwt.decode(
            credentials.credentials,
            auth_settings.SECRET_KEY,
            algorithms=["HS256"],
            audience=ACCESS_AUDIENCE,
            options={"require_exp": True, "require_aud": True, "require_jti": True},
        )
        if payload.get("purpose") != "access" or not payload["jti"]:
            raise ValueError("Invalid access token")
        user_id = int(payload["sub"])
        session_id = int(payload["sid"])
    except (JWTError, KeyError, ValueError, TypeError) as err:
        raise HTTPException(status_code=401, detail="Invalid token") from err

    if is_token_blacklisted(payload["jti"]):
        raise HTTPException(status_code=401, detail="Token has been revoked")

    with SessionLocal() as db:
        row = (
            db.query(User, RefreshToken)
            .join(RefreshToken, RefreshToken.user_id == User.id)
            .filter(
                User.id == user_id,
                User.is_active.is_(True),
                RefreshToken.id == session_id,
                RefreshToken.revoked.is_(False),
                RefreshToken.expires_at > datetime.now(UTC),
            )
            .first()
        )
        if not row or deadline(row[1], row[0].role) <= datetime.now(UTC):
            raise HTTPException(status_code=401, detail="Invalid or inactive session")
        user = row[0]
        if not user.opening_allowed:
            raise HTTPException(status_code=401, detail="Invalid or inactive session")
        # The handover also permits this dedicated account to log in via
        # JWT when the key is unavailable. Apply the same data contract.
        if user.username == auth_settings.DATA_API_USERNAME:
            if user.role != "user":
                raise HTTPException(status_code=403, detail="Invalid service account role")
            if not allow_password_change:
                _require_data_read(request)
        if user.must_change_password and not allow_password_change:
            raise HTTPException(status_code=403, detail="请先修改密码后再访问")
        # Sync dependencies run in separate worker contexts. Request.state
        # follows the request across the handoff to the logout handler.
        request.state.session_id = session_id
        request.state.access_jti = payload["jti"]
        request.state.access_exp = payload["exp"]
        return UserResponse(
            id=user.id,
            username=user.username,
            nickname=user.nickname,
            role=user.role,
            must_change_password=user.must_change_password,
        )


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
) -> UserResponse:
    """Authenticate for normal APIs, rejecting pending password changes."""
    api_key = request.headers.get("X-API-Key")
    if api_key:
        return _authenticate_data_api_key(api_key, request)
    return _authenticate_current_user(request, credentials, allow_password_change=False)


def get_current_user_allow_password_change(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(security),
) -> UserResponse:
    """Authenticate only the endpoints needed to recover/leave a session."""
    return _authenticate_current_user(request, credentials, allow_password_change=True)


def require_admin(
    current_user: UserResponse = Depends(get_current_user),
) -> UserResponse:
    """Dependency that enforces admin role."""
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return current_user


def count_active_admins(db: Session) -> int:
    """Return the number of active admin users in the system.

    Used by ``admin_users`` write paths to enforce "at least one active
    admin must remain" (last-admin protection).
    """
    # An unredeemed invitation cannot serve as the last functioning administrator.
    return db.query(User).filter(
        User.role == "admin",
        User.is_active.is_(True),
        User.opening_status.is_(None) | (User.opening_status == "completed"),
    ).count()


def assert_would_keep_at_least_one_admin(
    db: Session,
    *,
    target_user_id: int,
    new_role: str | None = None,
    new_is_active: bool | None = None,
) -> None:
    """Block an admin write that would orphan the system of admins.

    Raises 409 if the proposed change would leave zero active admins.
    ``new_role`` / ``new_is_active`` describe the *intended* state of
    the target row BEFORE the write is committed — pass ``None`` to
    leave that field unchanged.
    """
    target = db.query(User).filter(User.id == target_user_id).first()
    if not target:
        return  # not-found will be surfaced by the caller

    effective_role = new_role if new_role is not None else target.role
    effective_active = new_is_active if new_is_active is not None else target.is_active

    # Demoting/deactivating an admin only matters when the target is
    # currently an active admin.
    currently_admin = target.role == "admin" and target.is_active and not target.opening_pending
    will_still_be_admin = effective_role == "admin" and effective_active
    if currently_admin and not will_still_be_admin:
        active_admin_count = count_active_admins(db)
        if active_admin_count <= 1:
            raise HTTPException(
                status_code=409,
                detail="At least one active admin must remain",
            )


def get_current_user_optional(request) -> UserResponse | None:
    """Optionally authenticate the user — returns None if no/invalid token.

    Used by SSE streams and public endpoints that optionally scope data.
    """
    auth_header = request.headers.get("Authorization", "")
    if not auth_header.startswith("Bearer "):
        return None

    credentials = HTTPAuthorizationCredentials(
        scheme="Bearer", credentials=auth_header.removeprefix("Bearer ")
    )
    try:
        return _authenticate_current_user(request, credentials, allow_password_change=False)
    except HTTPException:
        return None


def get_db() -> Generator[Session, None, None]:
    """Yield a database session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_etf_service(db: Session = Depends(get_db)) -> ETFService:
    """Provide an ETFService instance with a DB session."""
    return ETFService(db)


def get_pool_service(db: Session = Depends(get_db)) -> PoolService:
    """Provide a PoolService instance with a DB session."""
    return PoolService(db)


def get_market_data_service(db: Session = Depends(get_db)) -> MarketDataService:
    """Provide a MarketDataService instance with a DB session."""
    return MarketDataService(db)


def get_indicator_service(db: Session = Depends(get_db)) -> IndicatorService:
    """Provide an IndicatorService instance with a DB session."""
    return IndicatorService(db)


def get_analysis_service(db: Session = Depends(get_db)) -> AnalysisService:
    """Provide an AnalysisService instance with a DB session."""
    return AnalysisService(db)


def get_scoring_service(db: Session = Depends(get_db)) -> ScoringService:
    """Provide a ScoringService instance with a DB session."""
    return ScoringService(db)


def get_screening_service(db: Session = Depends(get_db)) -> ScreeningService:
    """Provide a ScreeningService instance with a DB session."""
    return ScreeningService(db)


def get_pool_enhancement_service(db: Session = Depends(get_db)) -> PoolEnhancementService:
    """Provide a PoolEnhancementService instance with a DB session."""
    return PoolEnhancementService(db)


def get_report_service(db: Session = Depends(get_db)) -> ReportService:
    """Provide a ReportService instance with a DB session."""
    return ReportService(db)


def get_sector_rotation_service(db: Session = Depends(get_db)) -> SectorRotationService:
    """Provide a SectorRotationService instance with a DB session."""
    return SectorRotationService(db)


def get_etf_scanner_service(db: Session = Depends(get_db)) -> ETFScannerService:
    """Provide an ETFScannerService instance with a DB session."""
    return ETFScannerService(db)


def get_notification_service(db: Session = Depends(get_db)) -> NotificationService:
    """Provide a NotificationService instance with a DB session."""
    return NotificationService(db)


def get_strategy_service(db: Session = Depends(get_db)) -> StrategyService:
    """Provide a StrategyService instance with a DB session."""
    return StrategyService(db)


def get_backtest_service(db: Session = Depends(get_db)) -> BacktestService:
    """Provide a BacktestService instance with a DB session."""
    return BacktestService(db)


def get_cninfo_report_service(db: Session = Depends(get_db)) -> CninfoReportService:
    """Provide a CninfoReportService instance with a DB session."""
    return CninfoReportService(db)


def get_signal_service(db: Session = Depends(get_db)) -> SignalService:
    """Provide a SignalService instance with a DB session."""
    return SignalService(db)


def get_attribution_service(db: Session = Depends(get_db)) -> AttributionService:
    """Provide an AttributionService instance with a DB session."""
    return AttributionService(db)


def get_strategy_comparison_service(db: Session = Depends(get_db)) -> StrategyComparisonService:
    """Provide a StrategyComparisonService instance with a DB session."""
    return StrategyComparisonService(db)


def get_favorite_service(db: Session = Depends(get_db)) -> FavoriteService:
    """Provide a FavoriteService instance with a DB session."""
    return FavoriteService(db)


def get_paper_trading_service(db: Session = Depends(get_db)) -> PaperTradingService:
    """Provide a PaperTradingService instance with a DB session."""
    return PaperTradingService(db)


def get_stock_fundamental_service(db: Session = Depends(get_db)) -> StockFundamentalService:
    """Provide a StockFundamentalService instance with a DB session."""
    return StockFundamentalService(db)


def get_risk_analysis_service(db: Session = Depends(get_db)) -> RiskAnalysisService:
    """Provide a RiskAnalysisService instance with a DB session."""
    return RiskAnalysisService(db)


def get_listing_event_service(db: Session = Depends(get_db)) -> ListingEventService:
    """Provide a ListingEventService instance with a DB session."""
    return ListingEventService(db)


def get_research_report_service(db: Session = Depends(get_db)) -> ResearchReportService:
    """Provide a ResearchReportService instance with a DB session."""
    return ResearchReportService(db)
