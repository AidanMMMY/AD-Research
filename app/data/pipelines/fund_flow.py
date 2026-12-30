"""A 股免费资金流 ETL Pipeline (方案 C)。

日频调度入口 ``run_daily()`` 拉 4 类资金流数据并 UPSERT：

1. 个股主力/超大/大/中/小单 (ak.fund_etf_spot_em + 个股历史) → ``individual_fund_flow``
2. 行业 / 概念 / 地域 板块资金流 (ak.stock_sector_fund_flow_rank)     → ``sector_fund_flow``
3. ETF 现价 + 份额差分 (ak.fund_etf_spot_em + fund_etf_fund_daily_em)  → ``etf_fund_flow``
4. 综合资金信号 (主力 + 融资 + 龙虎榜 + 股东户数 + AH + 大宗)         → ``flow_signal``

调度时间：A 股收盘后 17:30 Asia/Shanghai (避免与 18:30 microstructure 冲突)。

每类数据独立 try/except 保护，单源失败不阻塞其他数据源。
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
from sqlalchemy import and_, bindparam, case, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.calendar import is_trading_day, previous_trading_day
from app.data.pipelines.base import ETLPipeline, ETLResult
from app.data.providers.dated_fund_flow import etf_shares
from app.data.providers.eastmoney_fund_flow_provider import (
    EastMoneyFundFlowProvider,
)
from app.data.providers.etf_flow_provider import EtfFlowProvider
from app.data.providers.flow_signals_provider import FlowSignalsProvider
from app.data.providers.fund_flow_provider import FundFlowProvider, _coerce_date
from app.models.etf import ETFCorporateAction
from app.models.fund_flow import (
    EtfFundFlow,
    FlowSignal,
    IndividualFundFlow,
    SectorFundFlow,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 综合评分权重 — composite_score = sum(score_i * weight_i)  ∈ [-100, +100]
# ---------------------------------------------------------------------------
#
# 每个分量先归一化到 [-1, +1] 区间 (按绝对阈值 / 资金量级)，
# 再乘以权重 (权重之和 = 1.0)，最后 ×100 输出。
#
# 设计思路：主力资金是直接信号，权重最高 (40%)；融资 + 龙虎榜是
# 强机构信号 (各 20%)；股东户数 + AH + 大宗是弱信号 (各 5-10%)。

WEIGHTS: dict[str, float] = {
    "main": 0.40,           # 主力净流入
    "margin": 0.20,         # 融资净变化
    "lhb": 0.20,            # 龙虎榜机构净买
    "shareholder": 0.05,    # 股东户数变化 (反向)
    "ah": 0.05,             # AH 溢价
    "block": 0.10,          # 大宗交易
}
assert abs(sum(WEIGHTS.values()) - 1.0) < 1e-9, "weights must sum to 1.0"

# 归一化阈值 (单位：元) — 当日量级超过此值 → score = 1.0；低于负值 → score = -1.0
NORM_THRESHOLDS: dict[str, float] = {
    "main": 1e8,            # 1 亿
    "margin": 5e7,          # 5 千万
    "lhb": 5e7,             # 5 千万
    "shareholder": 1e4,     # 1 万户
    "ah": 50.0,             # 50 个百分点
    "block": 5e7,           # 5 千万
}


def _norm(x: float | None, threshold: float) -> float:
    """sigmoid 风格的归一化到 [-1, +1]。"""
    if x is None or threshold <= 0:
        return 0.0
    # 简单线性 + clip — 避免 0 附近过于敏感
    ratio = x / threshold
    return max(-1.0, min(1.0, ratio))


def _compute_composite(parts: dict[str, float | None]) -> tuple[float, dict[str, float]]:
    """计算 composite_score + 各分量贡献 (raw, 0-100 范围)。

    缺失分量 (None) 按中性 0 贡献计入，**不**按有效权重重归一。
    2026-10-25 语义修复：旧版 ``score ÷ Σ有效权重`` 会把少量饱和分量
    放大到满量程——生产 10-21~23 每天约 400 只标的恰好 ±100 并列，
    资金信号榜 Top 20 全是 100 分、失去区分度。新语义：证据越少分数
    越保守；``breakdown["coverage"]`` 仍记录有效权重占比供前端展示。
    """
    breakdown: dict[str, float] = {}
    score = 0.0
    effective_weight = 0.0
    for name, weight in WEIGHTS.items():
        x = parts.get(name)
        if x is None:
            breakdown[name] = 0.0
            continue
        norm = _norm(x, NORM_THRESHOLDS[name])
        contrib = norm * weight * 100.0
        breakdown[name] = round(contrib, 4)
        score += contrib
        effective_weight += weight
    breakdown["coverage"] = round(effective_weight, 4)
    return round(score, 4), breakdown


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _df_to_records(df: pd.DataFrame | None) -> list[dict[str, Any]]:
    if df is None or df.empty:
        return []
    df = df.replace({pd.NA: None, float("nan"): None})
    return df.to_dict("records")


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------


def _shanghai_today() -> date:
    return datetime.now(ZoneInfo("Asia/Shanghai")).date()


class FundFlowPipeline(ETLPipeline):
    """资金流日终 ETL Pipeline (4 个 sub-task 独立容错)。"""

    job_name = "fund_flow_daily"

    def __init__(self, db: Session, target_date: date | None = None) -> None:
        # base class requires a provider; we don't use it for OHLCV flow.
        from app.data.providers.akshare_provider import AkshareProvider

        super().__init__(provider=AkshareProvider(), db=db)
        self.target_date = target_date or _shanghai_today()
        self._ff_provider = FundFlowProvider()
        self._etf_provider = EtfFlowProvider()
        self.etf_coverage: dict[str, int] = {}
        self.dated_inputs: dict[str, int] = {}
        self.signal_coverage: dict[str, int] = {}
        self._signals_provider = FlowSignalsProvider()
        # Per-sub-task counts (populated during run())
        self.sub_task_counts: dict[str, int] = {
            "individual": 0, "sector": 0, "etf": 0, "signals": 0,
        }
        # Non-fatal degradation notes (e.g. fallback source used)
        self.sub_task_warnings: list[str] = []

    def run(self) -> ETLResult:
        """Run 4 sub-tasks independently with try/except guards."""
        result = ETLResult()
        self.sub_task_warnings.clear()
        self.etf_coverage.clear()
        self.dated_inputs.clear()
        self.signal_coverage.clear()
        self._create_log()
        try:
            if self.target_date > _shanghai_today():
                result.quality = "future_date"
                raise ValueError(f"Future fund flow date: {self.target_date}")
            trading_day = is_trading_day(self.target_date)
        except ValueError as exc:
            result.error = str(exc)
            result.quality = result.quality or "calendar_unavailable"
            self._log.extra_data = {"date": self.target_date.isoformat(), "quality": result.quality}
            self._update_log(status="failed", error=result.error)
            return result

        if not trading_day:
            result.quality = "market_closed"
            self._log.extra_data = {"date": self.target_date.isoformat(), "quality": result.quality}
            msg = f"{self.target_date} is not an A-share trading day; skipped"
            result.warnings.append(msg)
            result.success = True
            self._update_log(status="skipped", records=0, error=msg)
            return result

        results: dict[str, int] = {}
        sub_tasks = (
            ("individual", self._run_individual),
            ("sector", self._run_sector),
            ("etf", self._run_etf),
            ("signals", self._run_signals),
        )

        try:
            for name, fn in sub_tasks:
                try:
                    written = fn()
                    results[name] = written
                    self.sub_task_counts[name] = written
                    logger.info(
                        "FundFlowPipeline[%s]: upserted %d rows", name, written
                    )
                except Exception as exc:
                    logger.exception("FundFlowPipeline[%s] failed: %s", name, exc)
                    result.warnings.append(f"{name}: {exc}")
                    results[name] = 0
                    self.sub_task_counts[name] = 0
                    # Rollback any in-flight transaction from the failed
                    # sub-task so the next sub-task starts on a clean session.
                    try:
                        self.db.rollback()
                    except Exception:  # noqa: BLE001
                        pass

            if self.signal_coverage:
                for factor in ("main", "margin"):
                    if not self.signal_coverage[factor]:
                        result.warnings.append(f"signals: no verified {factor} observations")
            result.records = sum(results.values())
            result.warnings.extend(self.sub_task_warnings)
            empty_tasks = [name for name, count in results.items() if count == 0]
            result.success = result.records > 0
            # 关键子任务为空/失败时记 partial 而非 success，warnings 写入
            # error_msg，避免 etl_log 把 degraded run 伪装成成功。
            status = "partial" if empty_tasks or result.warnings else "success"
            if not result.records:
                status = "failed"
            result.quality = status
            self._log.extra_data = {
                "date": self.target_date.isoformat(),
                "quality": status,
                "source": "tushare" if self.target_date != _shanghai_today() else "multi_source",
                "expected": len(sub_tasks),
                "actual": len(sub_tasks) - len(empty_tasks),
                "counts": results,
                "etf_coverage": self.etf_coverage,
                "dated_inputs": self.dated_inputs,
                "signal_inputs": self.signal_coverage,
            }
            error_msg = "; ".join(result.warnings) or None
            if empty_tasks:
                note = f"empty sub-tasks: {', '.join(empty_tasks)}"
                error_msg = f"{error_msg}; {note}" if error_msg else note
            if not result.success:
                result.error = error_msg
            try:
                self._update_log(
                    status=status,
                    records=result.records,
                    error=error_msg if status != "success" else None,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("etl_log update failed: %s", exc)
                try:
                    self.db.rollback()
                except Exception:  # noqa: BLE001
                    pass
        except Exception as exc:
            error_msg = str(exc)
            result.success = False
            result.error = error_msg
            try:
                self._update_log(status="failed", error=error_msg)
            except Exception:  # noqa: BLE001
                logger.warning("etl_log update failed: %s", exc)
                try:
                    self.db.rollback()
                except Exception:  # noqa: BLE001
                    pass
            logger.exception("FundFlowPipeline crashed: %s", exc)

        return result

    # base class declares extract() and load() as abstract — stub them
    def extract(self) -> pd.DataFrame:  # pragma: no cover - unused
        raise NotImplementedError("FundFlowPipeline uses run() override")

    def load(self, data: pd.DataFrame) -> int:  # pragma: no cover - unused
        raise NotImplementedError("FundFlowPipeline uses run() override")

    # -----------------------------------------------------------------
    # Sub-tasks
    # -----------------------------------------------------------------

    def _allow_snapshot(self, task: str) -> bool:
        if self.target_date == _shanghai_today():
            return True
        self.sub_task_warnings.append(f"{task}: snapshot unavailable for {self.target_date}")
        return False

    def _matching_date(self, rows: list[dict], source: str) -> list[dict]:
        valid = [
            {**row, "trade_date": self.target_date}
            for row in rows if _coerce_date(row.get("trade_date")) == self.target_date
        ]
        if len(valid) != len(rows):
            self.sub_task_warnings.append(
                f"{source}: excluded {len(rows) - len(valid)} missing/mismatched dates"
            )
        return valid

    def _run_individual(self) -> int:
        """Prefer the single dated bulk feed over undated real-time rankings."""
        if not self._allow_snapshot("individual"):
            return 0
        try:
            rows = self._matching_date(
                self._ff_provider.fetch_individual_session(self.target_date), "moneyflow_dc"
            )
        except Exception as exc:
            self.sub_task_warnings.append(f"moneyflow_dc: {type(exc).__name__}")
            rows = []
        self.dated_inputs["moneyflow_dc"] = len(rows)
        if not rows:
            rows = self._matching_date(
                self._ff_provider.fetch_individual_rank(indicator="今日"), "individual"
            )
        if not rows:
            # Only a dated, validated fallback can contribute to the daily series.
            rows = self._matching_date(self._fetch_individual_fallback(), "eastmoney")
        if not rows:
            return 0
        return self._upsert_individual(rows)

    _FALLBACK_CANDIDATE_LIMIT = 200

    def _fetch_individual_fallback(self) -> list[dict[str, Any]]:
        """individual 子任务的降级路径 (EastMoney push2 直连)。

        逐股拉全市场不现实，候选集限制为最近一个交易日
        |main_net_inflow| 最高的 N 只；行标记 ``source="eastmoney"``
        并在 sub_task_warnings 里记录降级事实。
        """
        if not EastMoneyFundFlowProvider.supports_dated_realtime_flow:
            self.sub_task_warnings.append(
                "individual: real-time backup lacks verified trade date and flow fields"
            )
            return []
        candidates = self._fetch_fallback_candidates(self._FALLBACK_CANDIDATE_LIMIT)
        if not candidates:
            return []
        provider = EastMoneyFundFlowProvider()
        out: list[dict[str, Any]] = []
        for ts_code in candidates:
            quote = provider.fetch_realtime_quote(ts_code)
            if not quote:
                continue
            # stock/get does not provide a verifiable trade date in this adapter.
            # Never assign today's date to that snapshot or fan out the same bad feed.
            if _coerce_date(quote.get("trade_date")) is None:
                self.sub_task_warnings.append("individual: undated quote rejected; batch stopped")
                break
            if quote.get("main_net_inflow") is None:
                continue
            out.append({
                "ts_code": ts_code,
                "main_net_inflow": quote.get("main_net_inflow"),
                "main_net_pct": quote.get("main_net_pct"),
                "super_large_net": quote.get("super_large_net"),
                "large_net": quote.get("large_net"),
                "medium_net": quote.get("medium_net"),
                "small_net": quote.get("small_net"),
                "source": "eastmoney",
                "trade_date": quote["trade_date"],
            })
        if out:
            self.sub_task_warnings.append(
                "individual: akshare rank failed; degraded to eastmoney "
                f"realtime for {len(out)}/{len(candidates)} candidate codes"
            )
        return out

    def _fetch_fallback_candidates(self, limit: int) -> list[str]:
        """最近一个交易日 |main_net_inflow| 最高的 ts_code 列表。"""
        latest = self.db.execute(
            select(func.max(IndividualFundFlow.trade_date))
        ).scalar()
        if latest is None:
            return []
        stmt = (
            select(IndividualFundFlow.ts_code)
            .where(IndividualFundFlow.trade_date == latest)
            .order_by(func.abs(IndividualFundFlow.main_net_inflow).desc())
            .limit(limit)
        )
        return [row[0] for row in self.db.execute(stmt).all() if row[0]]

    def _run_sector(self) -> int:
        """行业 + 概念 + 地域 板块资金流。"""
        try:
            rows = self._matching_date(self._ff_provider.fetch_sector_history(self.target_date), "sector")
        except Exception as exc:
            logger.warning("Dated sector feed failed: %s", type(exc).__name__)
            rows = []
        present = {row["sector_type"] for row in rows}
        for kind in ("行业", "概念", "地域"):
            if kind in present:
                continue
            # A live snapshot must never be relabelled as historical data.
            sub = []
            if self.target_date == _shanghai_today():
                sub = self._ff_provider.fetch_sector_rank(
                    sector_type=f"{kind}资金流", indicator="今日"
                )
            if not sub:
                self.sub_task_warnings.append(f"sector: missing {kind} for {self.target_date}")
            rows.extend(self._matching_date(sub, "sector_rank"))
        return self._upsert_sector(rows)

    def _dated_shares(self, day: date) -> list[dict]:
        try:
            return etf_shares(day)
        except Exception as exc:
            self.sub_task_warnings.append(f"fund_share {day}: {type(exc).__name__}")
            return []

    def complete_previous_shares(self) -> dict:
        if self.target_date != _shanghai_today() or not is_trading_day(self.target_date):
            return {"skipped": True, "skip_reason": "not_current_session"}
        prior = previous_trading_day(self.target_date)
        if prior is None:
            return {"skipped": True, "skip_reason": "missing_calendar"}
        table = EtfFundFlow
        missing = select(func.count()).select_from(table).where(
            table.trade_date == prior, table.shares_outstanding.is_(None)
        )
        needed = self.db.scalar(missing)
        if not needed:
            return {"skipped": True, "skip_reason": "no_missing_shares"}
        self._complete_previous_etf()
        remaining = self.db.scalar(missing)
        result = {
            "written": self.dated_inputs.get("fund_share_previous", 0),
            "per_source": {"fund_share": {
                "date": prior.isoformat(), "missing_before": needed, "missing_after": remaining,
            }},
        }
        if remaining:
            result["partial_reason"] = "missing_shares"
        return result

    def _complete_previous_etf(self) -> None:
        """T+1 repair only null fields on existing rows. Never reuse today's price."""
        day = previous_trading_day(self.target_date)
        if day is None:
            return
        table = EtfFundFlow.__table__
        c = table.c
        conn = self.db.connection()
        missing_shares, missing_nav = set(), set()
        for code, shares, nav in conn.execute(
            select(c.ts_code, c.shares_outstanding, c.net_value).where(c.trade_date == day)
        ):
            if shares is None:
                missing_shares.add(code)
            if nav is None:
                missing_nav.add(code)
        if not (missing_shares or missing_nav):
            return
        # Finish the remote read before acquiring any row locks.
        share_rows = self._dated_shares(day) if missing_shares else []
        # Reuse the previous NAV column from the same daily response, if supplied.
        navs = self._etf_provider.dated_navs.get(day, {})
        nav_rows = [{"code": code, "nav": navs[code]} for code in missing_nav if code in navs]
        if nav_rows:
            nav = bindparam("nav", type_=c.net_value.type)
            stmt = (
                update(table)
                .where(c.trade_date == day, c.ts_code == bindparam("code"), c.net_value.is_(None))
                .values(
                    net_value=nav,
                    premium_rate=func.coalesce(
                        c.premium_rate, case((c.price > 0, (c.price - nav) * 100 / nav))
                    ),
                )
            )
            self.dated_inputs["nav_previous"] = conn.execute(stmt, nav_rows).rowcount
        if missing_shares:
            prior = self._fetch_prev_shares_map(day)
            rows = []
            for row in share_rows:
                code, shares = row["ts_code"], row["shares_outstanding"]
                if row["trade_date"] == day and code in missing_shares:
                    delta = shares - prior[code] if code in prior else None
                    rows.append({"code": code, "shares": shares, "delta": delta})
            if rows:
                delta_param = bindparam("delta", type_=c.shares_change.type)
                stmt = (
                    update(table)
                    .where(
                        c.trade_date == day,
                        c.ts_code == bindparam("code"),
                        c.shares_outstanding.is_(None),
                    )
                    .values(
                        shares_outstanding=bindparam("shares"),
                        shares_change=func.coalesce(c.shares_change, delta_param),
                        inferred_net_inflow=func.coalesce(
                            c.inferred_net_inflow,
                            case((c.price > 0, func.coalesce(c.shares_change, delta_param) * c.price)),
                        ),
                    )
                )
                self.dated_inputs["fund_share_previous"] = conn.execute(stmt, rows).rowcount
            else:
                self.sub_task_warnings.append(f"fund_share: missing prior-session shares for {day}")
        self.db.commit()

    def _run_etf(self) -> int:
        """ETF 现价 + 折溢价 + 份额差分 → etf_fund_flow。"""
        if not self._allow_snapshot("etf"):
            return 0
        spot_rows = self._matching_date(self._etf_provider.fetch_etf_spot(), "etf_spot")
        fund_daily_rows = self._matching_date(self._etf_provider.fetch_etf_fund_daily(), "etf_daily")

        self._complete_previous_etf()

        # merge: spot 提供 shares_outstanding + turnover; fund_daily 提供更准的 net_value
        price_map: dict[str, dict[str, Any]] = {
            r["ts_code"]: r for r in spot_rows if r.get("ts_code")
        }
        for r in fund_daily_rows:
            ts = r.get("ts_code")
            if not ts:
                continue
            if ts in price_map:
                # 用 fund_daily 的 net_value / premium_rate 覆盖 (更准)
                if r.get("net_value") is not None:
                    price_map[ts]["net_value"] = r["net_value"]
                if r.get("premium_rate") is not None:
                    price_map[ts]["premium_rate"] = r["premium_rate"]
                # 用 fund_daily 的 price 覆盖 (收盘价)
                if r.get("price") is not None:
                    price_map[ts]["price"] = r["price"]
            else:
                price_map[ts] = r

        missing = {
            code for code, item in price_map.items()
            if item.get("shares_outstanding") is None and code.endswith((".SH", ".SZ"))
        }
        if missing:
            count = 0
            for row in self._dated_shares(self.target_date):
                if row["trade_date"] == self.target_date and row["ts_code"] in missing:
                    price_map[row["ts_code"]]["shares_outstanding"] = row["shares_outstanding"]
                    count += 1
            self.dated_inputs["fund_share_current"] = count
        merged = list(price_map.values())
        if not merged:
            return 0

        for row in merged:
            price, nav = row.get("price"), row.get("net_value")
            row["premium_rate"] = (price / nav - 1) * 100 if price and nav else None
        prev_shares_map = self._fetch_prev_shares_map(self.target_date)
        merged = self._etf_provider.compute_shares_change_and_inflow(
            merged, [{"ts_code": k, "shares_outstanding": v} for k, v in prev_shares_map.items()]
        )

        shares = sum(r.get("shares_outstanding") is not None for r in merged)
        estimates = sum(r.get("inferred_net_inflow") is not None for r in merged)
        self.etf_coverage = {"rows": len(merged), "shares": shares, "estimates": estimates}
        if not shares:
            self.sub_task_warnings.append("etf: missing dated shares for all rows")
        elif not estimates:
            self.sub_task_warnings.append("etf: no adjacent share pairs with valid price")
        return self._upsert_etf(merged)

    def _run_signals(self) -> int:
        """综合资金信号 (聚合多源)。"""
        # Shareholder and AH feeds are latest-only. A partial historical
        # recomputation would overwrite complete stored signals on conflict.
        if not self._allow_snapshot("signals"):
            return 0
        # 1) 主力 — 从 individual_fund_flow 读 (今天写入的)
        main_map = self._fetch_main_map(self.target_date)

        # 2) 融资
        margin_rows = self._matching_date(
            self._signals_provider.fetch_margin_change(self.target_date), "margin"
        )
        margin_map = {r["ts_code"]: r["margin_net_change"] for r in margin_rows}

        # 3) 龙虎榜
        lhb_rows = self._matching_date(
            self._signals_provider.fetch_lhb_net(self.target_date), "lhb"
        )
        # Multiple reasons may describe the same disclosure. Never sum them.
        amounts: dict[str, set[float]] = defaultdict(set)
        for r in lhb_rows:
            if r.get("lhb_net_buy") is not None:
                amounts[r["ts_code"]].add(float(r["lhb_net_buy"]))
        lhb_map = {ts: next(iter(vals)) for ts, vals in amounts.items() if len(vals) == 1}
        conflicts = len(amounts) - len(lhb_map)
        if conflicts:
            self.sub_task_warnings.append(f"lhb: excluded {conflicts} conflicting daily amounts")

        # 4) 股东户数
        sh_rows = self._signals_provider.fetch_shareholder_count(self.target_date)
        sh_map = {r["ts_code"]: r["shareholder_count_change"] for r in sh_rows}
        notices = {r["ts_code"]: r["notice_date"].isoformat() for r in sh_rows if r.get("notice_date")}

        # 5) AH 溢价
        ah_rows = self._signals_provider.fetch_ah_premium(self.target_date)
        ah_map = {r["ts_code"]: r["ah_premium"] for r in ah_rows}

        # 6) 大宗
        bt_rows = self._matching_date(
            self._signals_provider.fetch_block_trade(self.target_date), "block_trade"
        )
        bt_map: dict[str, float] = {}
        for r in bt_rows:
            if r.get("block_trade_net") is not None:
                ts = r["ts_code"]
                bt_map[ts] = bt_map.get(ts, 0.0) + float(r["block_trade_net"])

        # 7) 合并：union of all ts_codes that have any signal
        all_codes = set(main_map) | set(margin_map) | set(lhb_map) | set(sh_map) | set(ah_map) | set(bt_map)
        if not all_codes:
            return 0

        out: list[dict[str, Any]] = []
        for ts_code in all_codes:
            main = main_map.get(ts_code)
            margin = margin_map.get(ts_code)
            lhb = lhb_map.get(ts_code)
            sh = sh_map.get(ts_code)
            ah = ah_map.get(ts_code)
            bt = bt_map.get(ts_code)
            # 股东户数反向 (负=集中) → 乘 -1 后归一化
            sh_for_score = -float(sh) if sh is not None else None
            # AH 溢价反向 (高溢价 = A 相对 H 贵 = 负面信号) → 乘 -1 后归一化
            ah_for_score = -float(ah) if ah is not None else None
            score, breakdown = _compute_composite({
                "main": main,
                "margin": margin,
                "lhb": lhb,
                "shareholder": sh_for_score,
                "ah": ah_for_score,
                "block": bt,
            })
            out.append({
                "ts_code": ts_code,
                "trade_date": self.target_date,
                "main_net_inflow": main,
                "margin_net_change": margin,
                "lhb_net_buy": lhb,
                "shareholder_count_change": sh,
                "ah_premium": ah,
                "block_trade_net": bt,
                "composite_score": score,
                "score_breakdown": {
                    **breakdown,
                    "method_version": 2,
                    "shareholder_notice_date": notices.get(ts_code),
                },
            })

        self.signal_coverage = {
            "rows": len(out), "main": len(main_map),
            "margin": sum(v is not None for v in margin_map.values()),
            "below_half": sum(r["score_breakdown"]["coverage"] < 0.5 for r in out),
        }
        return self._upsert_signal(out)

    # -----------------------------------------------------------------
    # Reads (cross-sub-task)
    # -----------------------------------------------------------------

    def _fetch_main_map(self, target_date: date) -> dict[str, float]:
        """从 individual_fund_flow 读当日的 main_net_inflow 字典。"""
        stmt = select(
            IndividualFundFlow.ts_code, IndividualFundFlow.main_net_inflow
        ).where(
            IndividualFundFlow.trade_date == target_date,
            ~IndividualFundFlow.unverified_snapshot(),
        )
        out: dict[str, float] = {}
        for row in self.db.execute(stmt).all():
            ts, main = row
            if ts and main is not None:
                out[ts] = float(main)
        return out

    def _fetch_prev_shares_map(self, target_date: date) -> dict[str, float]:
        """读 ETF 上一交易日的 shares_outstanding。"""
        previous = previous_trading_day(target_date)
        if previous is None:
            return {}
        # The unit changes at the effective date. Keep reported shares, but
        # never infer subscriptions from incompatible pre/post-split units.
        action = ETFCorporateAction
        changed_units = select(action.id).where(
            action.etf_code == EtfFundFlow.ts_code,
            action.action_date > previous,
            action.action_date <= target_date,
            action.action_type.in_(("split", "reverse_split")),
        ).exists()
        rows = self.db.execute(
            select(EtfFundFlow.ts_code, EtfFundFlow.shares_outstanding).where(
                EtfFundFlow.trade_date == previous,
                EtfFundFlow.shares_outstanding > 0,
                ~changed_units,
            )
        )
        return {code: float(shares) for code, shares in rows}

    # -----------------------------------------------------------------
    # Upsert helpers
    # -----------------------------------------------------------------

    def _upsert_individual(self, records: list[dict[str, Any]]) -> int:
        if not records:
            return 0
        stmt = insert(IndividualFundFlow).values(records)
        excluded = insert(IndividualFundFlow).excluded
        stmt = stmt.on_conflict_do_update(
            index_elements=["ts_code", "trade_date"],
            set_={
                "main_net_inflow": excluded.main_net_inflow,
                "main_net_pct": excluded.main_net_pct,
                "super_large_net": excluded.super_large_net,
                "super_large_pct": excluded.super_large_pct,
                "large_net": excluded.large_net,
                "large_pct": excluded.large_pct,
                "medium_net": excluded.medium_net,
                "medium_pct": excluded.medium_pct,
                "small_net": excluded.small_net,
                "small_pct": excluded.small_pct,
                "source": excluded.source,
            },
        )
        self.db.execute(stmt)
        self.db.commit()
        return len(records)

    def _upsert_sector(self, records: list[dict[str, Any]]) -> int:
        if not records:
            return 0
        stmt = insert(SectorFundFlow).values(records)
        excluded = insert(SectorFundFlow).excluded
        stmt = stmt.on_conflict_do_update(
            index_elements=["sector_name", "sector_type", "trade_date"],
            set_={
                "main_net_inflow": excluded.main_net_inflow,
                "main_net_pct": excluded.main_net_pct,
                "super_large_net": excluded.super_large_net,
                "large_net": excluded.large_net,
                "leading_stock": excluded.leading_stock,
            },
        )
        self.db.execute(stmt)
        self.db.commit()
        return len(records)

    def _upsert_etf(self, records: list[dict[str, Any]]) -> int:
        if not records:
            return 0
        # Dedupe on (ts_code, trade_date) before insert (defensive)
        seen: set[tuple[str, date]] = set()
        deduped: list[dict[str, Any]] = []
        for r in records:
            key = (r.get("ts_code"), r.get("trade_date"))
            if key in seen:
                continue
            seen.add(key)
            deduped.append(r)

        # ETF 子任务合并了两个数据源：spot 提供 shares_outstanding/turnover，
        # fund_daily 只提供 price/net_value/premium_rate。SQLAlchemy 的多行
        # insert().values([...]) 要求每个字典拥有相同的键，尤其是在 ON CONFLICT
        # 的 set_ 中引用 excluded.<col> 时；否则会出现 CompileError：
        # "INSERT value for column shares_outstanding is explicitly rendered as a
        # boundparameter..." 这里统一补缺失键为 None。
        columns = {
            "ts_code",
            "trade_date",
            "price",
            "net_value",
            "premium_rate",
            "shares_outstanding",
            "shares_change",
            "turnover",
            "inferred_net_inflow",
        }
        normalized = [{col: r.get(col) for col in columns} for r in deduped]

        stmt = insert(EtfFundFlow).values(normalized)
        excluded = stmt.excluded
        # A sparse rerun must not erase same-session observations or keep stale ratios.
        price = func.coalesce(excluded.price, EtfFundFlow.price)
        nav = func.coalesce(excluded.net_value, EtfFundFlow.net_value)
        delta = case(
            (excluded.shares_outstanding.is_(None), EtfFundFlow.shares_change),
            else_=excluded.shares_change,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["ts_code", "trade_date"],
            set_={
                "price": price,
                "net_value": nav,
                "premium_rate": case(((price > 0) & (nav > 0), (price - nav) * 100 / nav)),
                "shares_outstanding": func.coalesce(
                    excluded.shares_outstanding, EtfFundFlow.shares_outstanding
                ),
                "shares_change": delta,
                "turnover": func.coalesce(excluded.turnover, EtfFundFlow.turnover),
                "inferred_net_inflow": delta * price,
            },
        )
        self.db.execute(stmt)
        self.db.commit()
        return len(deduped)

    def _upsert_signal(self, records: list[dict[str, Any]]) -> int:
        if not records:
            return 0
        # Pydantic JSON-serializable — score_breakdown is a dict
        stmt = insert(FlowSignal).values(records)
        excluded = stmt.excluded
        # Preserve the whole same-day observation on a feed-wide outage. Never
        # coalesce individual inputs into a score calculated from different inputs.
        guard = []
        for field in ("main_net_inflow", "margin_net_change"):
            if not any(row.get(field) is not None for row in records):
                guard.append(getattr(FlowSignal, field).is_(None))
        stmt = stmt.on_conflict_do_update(
            index_elements=["ts_code", "trade_date"],
            where=and_(*guard) if guard else None,
            set_={
                "main_net_inflow": excluded.main_net_inflow,
                "margin_net_change": excluded.margin_net_change,
                "lhb_net_buy": excluded.lhb_net_buy,
                "shareholder_count_change": excluded.shareholder_count_change,
                "ah_premium": excluded.ah_premium,
                "block_trade_net": excluded.block_trade_net,
                "composite_score": excluded.composite_score,
                "score_breakdown": excluded.score_breakdown,
            },
        )
        written = len(self.db.execute(stmt.returning(FlowSignal.id)).all())
        self.db.commit()
        if written < len(records):
            self.sub_task_warnings.append(
                f"signals: preserved {len(records) - written} prior rows during source outage"
            )
        return written


# ---------------------------------------------------------------------------
# Top-level entry (used by scheduler + ad-hoc trigger)
# ---------------------------------------------------------------------------


def run_daily(trade_date: date | None = None) -> dict[str, Any]:
    """日终调度入口：拉所有资金流数据并 UPSERT。

    Args:
        trade_date: 目标交易日；为 None 时取 ``date.today()``。

    Returns:
        ``{"individual": N, "sector": N, "etf": N, "signals": N, "success": bool, "warnings": [...]}``
    """
    from app.core.database import SessionLocal

    target = trade_date or date.today()
    db = SessionLocal()
    try:
        pipeline = FundFlowPipeline(db, target_date=target)
        result = pipeline.run()
        return {
            **pipeline.sub_task_counts,
            "success": result.success,
            "warnings": result.warnings,
        }
    finally:
        db.close()
