"""ORM models package.

Re-exports all model classes for convenient imports.
"""

from app.models.audit_log import AuditLog
from app.models.cninfo_report import CninfoReport
from app.models.data_api_access_log import DataApiAccessLog  # noqa: F401
from app.models.digest import DailyDigest, OpportunityEdition, ReportDelivery
from app.models.disclosure_route import CompanyDisclosureRoute
from app.models.email_verification import EmailVerification
from app.models.etf import (
    ETFIndicator,
    ETFInfo,
    FXRate,
    InstrumentDailyBar,
    StockBalanceSheet,
    StockFundamental,
    StockIncome,
)
from app.models.etl import BacktestResult, DataSourceConfig, ETLLog, Signal, StrategyConfig
from app.models.fund_flow import (
    EtfFundFlow,
    FlowSignal,
    IndividualFundFlow,
    SectorFundFlow,
)
from app.models.global_index_bar import GlobalIndexDailyBar
from app.models.listing import ListingEvent
from app.models.macro import MacroIndicator
from app.models.metal import MetalObservation
from app.models.microstructure import (
    HsgtFlow,
    LhbRecord,
    MarginBalance,
    RestrictedRelease,
)
from app.models.news import XueqiuFetchState, XueqiuUserCache
from app.models.news_source_meta import NewsSourceMeta
from app.models.pool import ETFPools, PoolMember, PoolSnapshot, PoolWeight
from app.models.research_desk import DeskPreference, ResearchCase, ResearchExchange, ResearchReview
from app.models.research_report import ResearchReport
from app.models.scoring import ETFScore, ReportMetadata, ScoreTemplate
from app.models.sw_industry_index import SWIndustryIndexReturn
from app.models.trading import (
    LiveTradeConfig,
    LiveTradeOrder,
    LiveTradePosition,
    PaperTradeAccount,
    PaperTradeOrder,
    PaperTradePosition,
    RiskRule,
)
from app.models.user import User
from app.models.user_activity import UserActivity
from app.models.web_vitals import WebVitalsLog

__all__ = [
    "EmailVerification",
    # ETF models
    "ETFInfo",
    "InstrumentDailyBar",
    "ETFIndicator",
    "FXRate",
    # A-Share stock models
    "StockFundamental",
    "StockIncome",
    "StockBalanceSheet",
    # Pool models
    "ETFPools",
    "PoolMember",
    "PoolWeight",
    "PoolSnapshot",
    # Scoring models
    "ScoreTemplate",
    "ETFScore",
    "ReportMetadata",
    # User model
    "User",
    # Audit log
    "AuditLog",
    "UserActivity",
    # 资讯源内容性质元数据（学习中心）
    "NewsSourceMeta",
    # Frontend performance telemetry (Core Web Vitals)
    "WebVitalsLog",
    # ETL / Strategy models
    "DataSourceConfig",
    "ETLLog",
    "StrategyConfig",
    "BacktestResult",
    "Signal",
    # Trading models
    "PaperTradeAccount",
    "PaperTradeOrder",
    "PaperTradePosition",
    "LiveTradeConfig",
    "LiveTradeOrder",
    "LiveTradePosition",
    "RiskRule",
    # News / Xueqiu
    "XueqiuUserCache",
    "XueqiuFetchState",
    # Listing / IPO events
    "ListingEvent",
    # Macro indicators
    "MacroIndicator",
    "MetalObservation",
    # 全球速览指数日线 OHLCV（详情页 K 线）
    "GlobalIndexDailyBar",
    # Micro-structure (LHB / HSGT / margin / restricted-release)
    "LhbRecord",
    "HsgtFlow",
    "MarginBalance",
    "RestrictedRelease",
    # Research reports (Eastmoney)
    "DeskPreference", "ResearchCase", "ResearchExchange", "ResearchReview",
    "ResearchReport",
    # Cninfo (巨潮资讯) periodic reports
    "CninfoReport",
    # 每日夜间 AI 综合研报（Daily Digest）
    "DailyDigest",
    "OpportunityEdition",
    "ReportDelivery",
    # Company disclosure route knowledge base
    "CompanyDisclosureRoute",
    # Fund-flow (免费资金流 - 方案 C)
    "IndividualFundFlow",
    "SectorFundFlow",
    "EtfFundFlow",
    "FlowSignal",
    # Phase 3 sector rotation: 申万一级行业指数回报
    "SWIndustryIndexReturn",
]
