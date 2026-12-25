import re
import threading
import time
import warnings
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date

import akshare as ak
import pandas as pd
from requests import exceptions as request_errors

from app.core.exceptions import DataProviderError
from app.data.providers.base import DataProvider, ETFInfo, MarketHours

warnings.filterwarnings("ignore")


def _coerce_date(value) -> str | None:
    """Coerce a value to a YYYY-MM-DD string, returning None on failure.

    Accepts pandas Timestamp, datetime.date, datetime.datetime, and
    ISO-format strings.
    """
    if value is None:
        return None
    if isinstance(value, str):
        try:
            return pd.to_datetime(value).strftime("%Y-%m-%d")
        except Exception:
            return None
    try:
        return pd.to_datetime(value).strftime("%Y-%m-%d")
    except Exception:
        return None


def _coerce_float(value) -> float | None:
    """Coerce a value to float, returning None on failure or NaN."""
    if value is None:
        return None
    try:
        result = float(value)
        import math
        if math.isnan(result):
            return None
        return result
    except (TypeError, ValueError):
        return None


def _coerce_ppi_month(value) -> str | None:
    """Parse PPI 'YYYY年MM月份' strings to YYYY-MM-01."""
    if value is None:
        return None
    if not isinstance(value, str):
        return _coerce_date(value)
    import re
    match = re.match(r"(\d{4})年(\d{1,2})月份", value.strip())
    if not match:
        return _coerce_date(value)
    year, month = match.group(1), match.group(2).zfill(2)
    return f"{year}-{month}-01"


def _coerce_chinese_date(value) -> str | None:
    """Parse 'YYYY年MM月DD日' strings to YYYY-MM-DD."""
    if value is None or not isinstance(value, str):
        return _coerce_date(value)
    import re
    match = re.match(r"(\d{4})年(\d{1,2})月(\d{1,2})日", value.strip())
    if not match:
        return _coerce_date(value)
    y, m, d = match.groups()
    return f"{y}-{int(m):02d}-{int(d):02d}"

# Rate limiting: minimum interval between API calls (seconds)
_API_DELAY = 0.3
# Delay between batches (seconds)
_BATCH_DELAY = 2.0
# Max retries per request
_MAX_RETRIES = 3
# Retry backoff base (seconds)
_RETRY_BACKOFF = 1.0
# Number of concurrent workers for historical bar fetching
_MAX_WORKERS = 5


class _RateLimiter:
    """Thread-safe rate limiter enforcing a minimum interval between acquires."""

    def __init__(self, min_interval: float):
        self.min_interval = min_interval
        self._last_acquire = 0.0
        self._lock = threading.Lock()

    def acquire(self) -> None:
        """Block until at least ``min_interval`` seconds have passed since last acquire."""
        with self._lock:
            now = time.monotonic()
            elapsed = now - self._last_acquire
            if elapsed < self.min_interval:
                time.sleep(self.min_interval - elapsed)
                now = time.monotonic()
            self._last_acquire = now


def _bar_failure(exc: Exception) -> str:
    # Do not record exception text, URLs or request parameters.
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if isinstance(status, int) and 400 <= status < 600:
        return f"http_{status}"
    if isinstance(exc, (TimeoutError, request_errors.Timeout)):
        return "timeout"
    if isinstance(exc, (ConnectionError, request_errors.ConnectionError)):
        return "connection"
    if isinstance(exc, (KeyError, TypeError, ValueError)):
        return "invalid_response"
    return "other_error"


class _BarBatch:
    """Counters and circuit state are local to a single parallel fetch."""

    def __init__(self):
        self.lock = threading.Lock()
        self.stats: dict[str, Counter] = {}
        self.blocked: set[str] = set()
        self.em_failures = 0

    def skip(self, source: str) -> bool:
        with self.lock:
            if source not in self.blocked:
                return False
            self.stats[source]["skipped"] += 1
            return True

    def record(self, source: str, outcome: str, *, failed: bool = False) -> None:
        with self.lock:
            self.stats.setdefault(source, Counter())[outcome] += 1
            if source == "eastmoney":
                self.em_failures = self.em_failures + 1 if failed else 0
                if self.em_failures >= 2:
                    self.blocked.add(source)
            if outcome in {"http_401", "http_403", "http_429"}:
                self.blocked.add(source)


class AkshareProvider(DataProvider):
    def __init__(self, prefer_sina: bool = False):
        self._prefer_sina = prefer_sina
        self._limiter = _RateLimiter(_API_DELAY)

    @property
    def name(self) -> str:
        return "akshare"

    def fetch_etf_list(self) -> list[ETFInfo]:
        """获取 A股场内 ETF 列表

        使用 ak.fund_etf_spot_em() 获取全部 ETF
        代码规则：5/51 开头 = 沪市(SH)，其他 = 深市(SZ)
        """
        try:
            df = ak.fund_etf_spot_em()
        except Exception as exc:
            raise DataProviderError(f"获取 ETF 列表失败: {exc}") from exc

        etf_list: list[ETFInfo] = []
        for _, row in df.iterrows():
            raw_code = str(row.get("代码", "")).strip()
            name = str(row.get("名称", "")).strip()

            if not raw_code or not name:
                continue

            if raw_code.startswith("5"):
                exchange = "SH"
            elif raw_code.startswith("1"):
                exchange = "SZ"
            else:
                continue

            full_code = f"{raw_code}.{exchange}"
            etf_list.append(
                ETFInfo(
                    code=full_code,
                    name=name,
                    exchange=exchange,
                    market="A股" if exchange in ("SH", "SZ") else "",
                )
            )

        return etf_list

    def _fetch_daily_bars_em(
        self, code: str, pure_code: str, start_date: date, end_date: date
    ) -> pd.DataFrame:
        """使用东方财富接口获取 ETF 日线数据（原始价）.

        只拉取未复权行情（adjust=""），返回原始 OHLCV（真实交易价）。
        ``adj_factor`` 统一置空：窗口内 qfq/raw 推导的因子在窗口末日恒
        约等于 1.0，会在 daily 增量写入时与已入库的 Tushare 真实累计因子
        形成接缝（生产事故：237 只 ETF 收益失真）。真实复权因子由回填脚本
        （scripts/backfill_etf_adj_factor.py）/周期任务供给，pipeline
        upsert 的 CASE 逻辑会保留已有因子不被 NULL 覆盖。
        """
        start_str = start_date.strftime("%Y%m%d")
        end_str = end_date.strftime("%Y%m%d")

        # 1) 未复权行情：真实交易价
        df_raw = ak.fund_etf_hist_em(
            symbol=pure_code,
            period="daily",
            start_date=start_str,
            end_date=end_str,
            adjust="",
        )
        if df_raw.empty:
            return df_raw

        # 中文列名 -> 英文列名
        rename_map = {
            "日期": "trade_date",
            "开盘": "open",
            "收盘": "close",
            "最高": "high",
            "最低": "low",
            "成交量": "volume",
            "成交额": "amount",
            "振幅": "amplitude",
            "涨跌幅": "change_pct",
            "涨跌额": "change_amount",
            "换手率": "turnover_rate",
        }
        df_raw = df_raw.rename(columns=rename_map)
        df_raw["etf_code"] = code
        if "trade_date" in df_raw.columns:
            df_raw["trade_date"] = pd.to_datetime(df_raw["trade_date"]).dt.date

        numeric_cols = [
            "open", "high", "low", "close", "volume", "amount",
            "change_pct", "turnover_rate",
        ]
        for col in numeric_cols:
            if col in df_raw.columns:
                df_raw[col] = pd.to_numeric(df_raw[col], errors="coerce")

        # adj_factor is intentionally left empty here — see the docstring.
        # The pipeline upsert preserves any existing factor on conflict.
        df_raw["adj_factor"] = pd.NA

        return df_raw

    def _fetch_daily_bars_sina(
        self, code: str, pure_code: str, start_date: date, end_date: date
    ) -> pd.DataFrame:
        """使用新浪接口获取日线数据 (fallback)."""
        exchange = code.split(".")[1].lower()
        sina_symbol = f"{exchange}{pure_code}"
        df = ak.fund_etf_hist_sina(symbol=sina_symbol)
        if df.empty:
            return df

        df = df.rename(columns={"date": "trade_date"})
        df["etf_code"] = code
        # Sina 接口没有 turnover_rate，保留为 NaN；change_pct 从收盘价推导
        for col in ["open", "high", "low", "close", "volume", "amount"]:
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce")
        df = df.sort_values("trade_date").reset_index(drop=True)
        # Compute change_pct on the FULL sorted DataFrame BEFORE filtering by date range
        if "close" in df.columns and len(df) > 1:
            df["change_pct"] = df["close"].pct_change() * 100.0
        else:
            df["change_pct"] = pd.NA
        df["turnover_rate"] = pd.NA
        # Sina has no adjustment factor — leave it NULL so the pipeline
        # upsert preserves the existing factor instead of writing a 1.0
        # baseline seam (production incident: 237 ETFs with broken returns).
        df["adj_factor"] = pd.NA

        # 过滤日期范围
        df = df[(df["trade_date"] >= start_date) & (df["trade_date"] <= end_date)].copy()
        return df

    def _fetch_single_etf(
        self, code: str, start_date: date, end_date: date, batch: _BarBatch
    ) -> pd.DataFrame:
        """Try each eligible source once per symbol. Keep successful fallbacks."""
        feeds = [
            ("eastmoney", self._fetch_daily_bars_em),
            ("sina", self._fetch_daily_bars_sina),
        ]
        if self._prefer_sina:
            feeds.reverse()
        for source, fetch in feeds:
            if batch.skip(source):
                continue
            self._limiter.acquire()
            # Another worker may have received an explicit denial while we waited.
            if batch.skip(source):
                continue
            try:
                df = fetch(code, code.split(".")[0], start_date, end_date)
                if df.empty:
                    batch.record(source, "empty")
                    continue
                batch.record(source, "target" if df["trade_date"].eq(end_date).any() else "older")
                return df
            except Exception as exc:
                batch.record(source, _bar_failure(exc), failed=True)
        return pd.DataFrame()

    def fetch_daily_bars(
        self, codes: list[str], start_date: date, end_date: date
    ) -> pd.DataFrame:
        """获取 A股ETF 日线数据

        优先使用 ak.fund_etf_hist_em (东方财富)，失败时回退到
        ak.fund_etf_hist_sina (新浪).

        使用线程池并发请求，并通过全局限速器控制对数据源的总调用频率，
        在提升性能的同时避免触发平台限流.

        返回 DataFrame 列：etf_code, trade_date, open, high, low, close,
                          volume, amount, change_pct, turnover_rate, adj_factor
        """
        batch = _BarBatch()
        all_frames: list[pd.DataFrame] = []

        with ThreadPoolExecutor(max_workers=_MAX_WORKERS) as executor:
            futures = [
                executor.submit(self._fetch_single_etf, code, start_date, end_date, batch)
                for code in codes
            ]
            for future in as_completed(futures):
                try:
                    df = future.result()
                    if not df.empty:
                        all_frames.append(df)
                except Exception as exc:
                    batch.record("worker", _bar_failure(exc), failed=True)

        result = pd.concat(all_frames, ignore_index=True) if all_frames else pd.DataFrame()

        # 统一列顺序
        ordered_cols = [
            "etf_code", "trade_date", "open", "high", "low", "close",
            "volume", "amount", "change_pct", "turnover_rate", "adj_factor",
        ]
        existing_cols = [c for c in ordered_cols if c in result.columns]
        result = result[existing_cols]
        result.attrs["source_stats"] = {k: dict(v) for k, v in batch.stats.items()}
        return result

    def fetch_realtime_quotes(self, codes: list[str]) -> pd.DataFrame:
        """获取实时行情（ak.fund_etf_spot_em）并把中文列名标准化为英文，
        以匹配 ``PaperTradingService`` 等下游消费者期望的字段：
        ``etf_code``、``price``、``change_pct``。
        """
        try:
            df = ak.fund_etf_spot_em()
        except Exception as exc:
            raise DataProviderError(f"获取实时行情失败: {exc}") from exc

        if df.empty:
            return pd.DataFrame()

        # 拼接完整代码（例如 "510300" -> "510300.SH"）
        df["etf_code"] = df["代码"].astype(str).apply(
            lambda c: f"{c}.SH" if c.startswith("5") else f"{c}.SZ"
        )
        # 中文列名 → 英文
        rename_map = {"现价": "price", "涨跌幅": "change_pct", "最新价": "price"}
        df = df.rename(columns={k: v for k, v in rename_map.items() if k in df.columns})
        if "price" not in df.columns:
            # akshare 部分版本用"最新价"或"单位净值"，尝试更多别名
            for alt in ("最新价", "单位净值"):
                if alt in df.columns:
                    df = df.rename(columns={alt: "price"})
                    break
        mask = df["etf_code"].isin(codes)
        out = df[mask].copy()
        # 仅返回下游需要的标准字段，缺失补空
        for col in ("etf_code", "price", "change_pct"):
            if col not in out.columns:
                out[col] = None
        return out[["etf_code", "price", "change_pct"]]

    def fetch_etf_holdings(self, code: str) -> pd.DataFrame:
        """Fetch top-10 ETF holdings for the latest quarter from Akshare.

        Uses ``ak.fund_portfolio_hold_em(symbol, date="YYYY")`` for the
        current and previous year, selects the most recent report quarter,
        and returns the top 10 holdings by market value.

        Returns DataFrame columns:
          etf_code, holding_code, holding_name, weight, shares,
          market_value, holdings_as_of_date
        """
        pure_symbol = code.split(".")[0]
        current_year = date.today().year
        all_frames: list[pd.DataFrame] = []

        for year in (current_year, current_year - 1):
            try:
                self._limiter.acquire()
                df = ak.fund_portfolio_hold_em(symbol=pure_symbol, date=str(year))
            except Exception as exc:
                print(f"[AkshareProvider] fetch_etf_holdings({code}, {year}) failed: {exc}")
                continue

            if df is None or df.empty:
                continue

            all_frames.append(df)

        if not all_frames:
            return pd.DataFrame()

        combined = pd.concat(all_frames, ignore_index=True)

        quarter_re = re.compile(r"(\d{4})年(\d)季度")
        quarter_end_map = {1: "03-31", 2: "06-30", 3: "09-30", 4: "12-31"}

        def _parse_report_date(value) -> date | None:
            if value is None:
                return None
            match = quarter_re.search(str(value))
            if not match:
                return None
            year_str, quarter_str = match.groups()
            quarter = int(quarter_str)
            end_str = quarter_end_map.get(quarter)
            if end_str is None:
                return None
            try:
                return date.fromisoformat(f"{year_str}-{end_str}")
            except ValueError:
                return None

        if "季度" not in combined.columns:
            return pd.DataFrame()

        combined["_report_date"] = combined["季度"].apply(_parse_report_date)
        combined = combined.dropna(subset=["_report_date"])
        if combined.empty:
            return pd.DataFrame()

        max_report_date = combined["_report_date"].max()
        latest = combined[combined["_report_date"] == max_report_date].copy()

        rename_map = {
            "股票代码": "holding_code",
            "股票名称": "holding_name",
            "占净值比例": "weight_pct",
            "持股数": "shares",
            "持仓市值": "market_value",
        }
        latest = latest.rename(columns=rename_map)

        for col in ("weight_pct", "shares", "market_value"):
            if col in latest.columns:
                latest[col] = pd.to_numeric(latest[col], errors="coerce")

        # fund_portfolio_hold_em reports 持股数 in 万股 and 持仓市值 in 万元;
        # normalize to raw shares / yuan to match the Tushare source unit.
        for col in ("shares", "market_value"):
            if col in latest.columns:
                latest[col] = latest[col] * 1e4

        if "weight_pct" in latest.columns:
            latest["weight"] = latest["weight_pct"] / 100.0

        latest = latest.dropna(subset=["market_value"])
        latest = latest.sort_values("market_value", ascending=False).head(10)

        latest["etf_code"] = code
        latest["holdings_as_of_date"] = max_report_date

        out_cols = [
            "etf_code",
            "holding_code",
            "holding_name",
            "weight",
            "shares",
            "market_value",
            "holdings_as_of_date",
        ]
        return latest[[c for c in out_cols if c in latest.columns]].copy()

    def get_market_hours(self, code: str | None = None) -> MarketHours:
        return MarketHours(
            open_time="09:30", close_time="15:00", timezone="Asia/Shanghai"
        )

    # ------------------------------------------------------------------
    # China macro indicators (akshare ``macro_china_*`` family).
    #
    # Each method returns ``list[dict]`` shaped as:
    #     [{"code", "period": YYYY-MM-DD, "value", "name_zh", "unit"}, ...]
    # The fetch is best-effort: if the upstream endpoint changes shape,
    # is rate-limited, or returns no data, the method logs and returns
    # an empty list so the scheduler job can keep running.
    # ------------------------------------------------------------------

    def fetch_china_macro_gdp(self) -> list[dict]:
        """GDP 年率报告 (%). akshare: macro_china_gdp_yearly."""
        try:
            df = ak.macro_china_gdp_yearly()
        except Exception as exc:
            print(f"[AkshareProvider] fetch_china_macro_gdp failed: {exc}")
            return []

        if df is None or df.empty:
            return []

        out: list[dict] = []
        for _, row in df.iterrows():
            period = _coerce_date(row.get("日期"))
            value = _coerce_float(row.get("今值"))
            if period is None or value is None:
                continue
            out.append({
                "code": "gdp_yoy",
                "period": period,
                "value": value,
                "name_zh": "GDP 年率",
                "unit": "%",
            })
        return out

    def fetch_china_macro_cpi(self) -> list[dict]:
        """CPI 月率报告 (%). akshare: macro_china_cpi_monthly."""
        try:
            df = ak.macro_china_cpi_monthly()
        except Exception as exc:
            print(f"[AkshareProvider] fetch_china_macro_cpi failed: {exc}")
            return []

        if df is None or df.empty:
            return []

        out: list[dict] = []
        for _, row in df.iterrows():
            period = _coerce_date(row.get("日期"))
            value = _coerce_float(row.get("今值"))
            if period is None or value is None:
                continue
            out.append({
                "code": "cpi_yoy",
                "period": period,
                "value": value,
                "name_zh": "CPI 月率",
                "unit": "%",
            })
        return out

    def fetch_china_macro_ppi(self) -> list[dict]:
        """PPI 月度同比增长 (%). akshare: macro_china_ppi (当月同比增长)."""
        try:
            df = ak.macro_china_ppi()
        except Exception as exc:
            print(f"[AkshareProvider] fetch_china_macro_ppi failed: {exc}")
            return []

        if df is None or df.empty:
            return []

        out: list[dict] = []
        for _, row in df.iterrows():
            period = _coerce_ppi_month(row.get("月份"))
            value = _coerce_float(row.get("当月同比增长"))
            if period is None or value is None:
                continue
            out.append({
                "code": "ppi_yoy",
                "period": period,
                "value": value,
                "name_zh": "PPI 同比增长",
                "unit": "%",
            })
        return out

    def fetch_china_macro_m2(self) -> list[dict]:
        """M2 货币供应年率 (%). akshare: macro_china_m2_yearly."""
        try:
            df = ak.macro_china_m2_yearly()
        except Exception as exc:
            print(f"[AkshareProvider] fetch_china_macro_m2 failed: {exc}")
            return []

        if df is None or df.empty:
            return []

        out: list[dict] = []
        for _, row in df.iterrows():
            period = _coerce_date(row.get("日期"))
            value = _coerce_float(row.get("今值"))
            if period is None or value is None:
                continue
            out.append({
                "code": "m2_yoy",
                "period": period,
                "value": value,
                "name_zh": "M2 货币供应年率",
                "unit": "%",
            })
        return out

    def fetch_china_macro_pmi(self) -> list[dict]:
        """官方制造业 PMI. akshare: macro_china_pmi_yearly."""
        try:
            df = ak.macro_china_pmi_yearly()
        except Exception as exc:
            print(f"[AkshareProvider] fetch_china_macro_pmi failed: {exc}")
            return []

        if df is None or df.empty:
            return []

        out: list[dict] = []
        for _, row in df.iterrows():
            period = _coerce_date(row.get("日期"))
            value = _coerce_float(row.get("今值"))
            if period is None or value is None:
                continue
            out.append({
                "code": "pmi_manufacturing",
                "period": period,
                "value": value,
                "name_zh": "官方制造业 PMI",
                "unit": "",
            })
        return out

    def fetch_china_macro_shibor(self) -> list[dict]:
        """SHIBOR 各期限 (%). akshare: macro_china_shibor_all.

        Each tenor (O/N, 1W, 2W, 1M, 3M, 6M, 9M, 1Y) becomes its own
        indicator code so the frontend can plot them independently.
        """
        try:
            df = ak.macro_china_shibor_all()
        except Exception as exc:
            print(f"[AkshareProvider] fetch_china_macro_shibor failed: {exc}")
            return []

        if df is None or df.empty:
            return []

        tenors = [
            ("O/N", "shibor_on", "SHIBOR 隔夜"),
            ("1W", "shibor_1w", "SHIBOR 1周"),
            ("2W", "shibor_2w", "SHIBOR 2周"),
            ("1M", "shibor_1m", "SHIBOR 1月"),
            ("3M", "shibor_3m", "SHIBOR 3月"),
            ("6M", "shibor_6m", "SHIBOR 6月"),
            ("9M", "shibor_9m", "SHIBOR 9月"),
            ("1Y", "shibor_1y", "SHIBOR 1年"),
        ]
        out: list[dict] = []
        for _, row in df.iterrows():
            period = _coerce_date(row.get("日期"))
            if period is None:
                continue
            for prefix, code, name_zh in tenors:
                value = _coerce_float(row.get(f"{prefix}-定价"))
                if value is None:
                    continue
                out.append({
                    "code": code,
                    "period": period,
                    "value": value,
                    "name_zh": name_zh,
                    "unit": "%",
                })
        return out

    # ------------------------------------------------------------------
    # A-share / HK index spot quotes — used by the Global Markets page
    # for 上证综指 / 深证成指 / 沪深300 / 恒生.  Returns ``list[dict]`` of
    # the most recent N trading days shaped as:
    #     [{"code", "period": YYYY-MM-DD, "value", "name_zh", "unit"}, ...]
    # ``value`` is the close.  ``name_en`` is not populated — the
    # registry owns display labels.  Source tag in the macro_indicator
    # table is "akshare".
    # ------------------------------------------------------------------

    def fetch_a_share_index_daily(
        self, symbol: str, code: str, name_zh: str, lookback_days: int = 30
    ) -> list[dict]:
        """Daily bars for an A-share index (e.g. sh000001 = 上证综指).

        Uses ``ak.stock_zh_index_daily`` which returns a clean OHLCV
        frame with no Chinese column names.  Returns the most recent
        ``lookback_days`` observations (oldest → newest) so the upsert
        is idempotent under (code, region, period, source).
        """
        try:
            df = ak.stock_zh_index_daily(symbol=symbol)
        except Exception as exc:
            print(f"[AkshareProvider] fetch_a_share_index_daily({symbol}) failed: {exc}")
            return []

        if df is None or df.empty:
            return []

        if len(df) > lookback_days:
            df = df.tail(lookback_days)

        out: list[dict] = []
        for _, row in df.iterrows():
            date_raw = row.get("date")
            value = _coerce_float(row.get("close"))
            period = _coerce_date(date_raw)
            if period is None or value is None:
                continue
            out.append({
                "code": code,
                "period": period,
                "value": value,
                "name_zh": name_zh,
                "unit": "指数",
            })
        return out

    def fetch_a_share_index_daily_ohlcv(
        self, symbol: str, code: str, lookback_days: int | None = 40
    ) -> list[dict]:
        """A 股指数日线 OHLCV bars（全球速览详情页 K 线用）.

        复用与 ``fetch_a_share_index_daily`` 相同的
        ``ak.stock_zh_index_daily`` 调用（返回干净的英文列名 OHLCV
        frame），但保留 open/high/low/volume 全字段，产出
        ``global_index_daily_bar`` 行格式的 dict：
        ``{code, trade_date, open, high, low, close, volume,
        source="akshare"}``。

        ``lookback_days=None`` 时不截断（回填脚本拉全历史用）；
        日常刷新默认 40 天。失败（网络/限流/schema 变更）返回 []
        不 raise，与批量抓取的容错约定一致。
        """
        try:
            df = ak.stock_zh_index_daily(symbol=symbol)
        except Exception as exc:
            print(
                f"[AkshareProvider] fetch_a_share_index_daily_ohlcv({symbol}) failed: {exc}"
            )
            return []

        if df is None or df.empty:
            return []

        if lookback_days is not None and len(df) > lookback_days:
            df = df.tail(lookback_days)

        out: list[dict] = []
        for _, row in df.iterrows():
            period = _coerce_date(row.get("date"))
            close = _coerce_float(row.get("close"))
            if period is None or close is None:
                continue
            vol_f = _coerce_float(row.get("volume"))
            out.append({
                "code": code,
                "trade_date": period,
                "open": _coerce_float(row.get("open")),
                "high": _coerce_float(row.get("high")),
                "low": _coerce_float(row.get("low")),
                "close": close,
                "volume": int(vol_f) if (vol_f is not None and vol_f > 0) else None,
                "source": "akshare",
            })
        return out

    def fetch_hk_index_daily_sina(
        self, symbol: str, code: str, name_zh: str, lookback_days: int = 30
    ) -> list[dict]:
        """Daily bars for an HK index via Sina (e.g. HSI = 恒生指数).

        Sina endpoint works reliably from China-hosted runners; the EM
        variant (``stock_hk_index_daily_em``) frequently returns empty
        data, so we prefer Sina.
        """
        try:
            df = ak.stock_hk_index_daily_sina(symbol=symbol)
        except Exception as exc:
            print(f"[AkshareProvider] fetch_hk_index_daily_sina({symbol}) failed: {exc}")
            return []

        if df is None or df.empty:
            return []

        if len(df) > lookback_days:
            df = df.tail(lookback_days)

        out: list[dict] = []
        for _, row in df.iterrows():
            value = _coerce_float(row.get("close"))
            period = _coerce_date(row.get("date"))
            if period is None or value is None:
                continue
            out.append({
                "code": code,
                "period": period,
                "value": value,
                "name_zh": name_zh,
                "unit": "指数",
            })
        return out

    def fetch_china_macro_rrr(self) -> list[dict]:
        """存款准备金率 - 大型/中小金融机构 (%). akshare: macro_china_reserve_requirement_ratio."""
        try:
            df = ak.macro_china_reserve_requirement_ratio()
        except Exception as exc:
            print(f"[AkshareProvider] fetch_china_macro_rrr failed: {exc}")
            return []

        if df is None or df.empty:
            return []

        out: list[dict] = []
        for _, row in df.iterrows():
            period = _coerce_date(row.get("生效时间"))
            if period is None:
                period = _coerce_chinese_date(row.get("生效时间"))
            large = _coerce_float(row.get("大型金融机构-调整后"))
            small = _coerce_float(row.get("中小金融机构-调整后"))
            if period is None:
                continue
            if large is not None:
                out.append({
                    "code": "rrr_large",
                    "period": period,
                    "value": large,
                    "name_zh": "存款准备金率 大型机构",
                    "unit": "%",
                })
            if small is not None:
                out.append({
                    "code": "rrr_small",
                    "period": period,
                    "value": small,
                    "name_zh": "存款准备金率 中小机构",
                    "unit": "%",
                })
        return out

    def fetch_sw_industry_index_daily(
        self, symbol: str, lookback_days: int = 400
    ) -> list[dict]:
        """申万一级行业指数日线 — Phase 3 sector rotation 数据源。

        调用 AKShare ``ak.index_hist_sw(symbol="801xxx", period="day")``。
        该 API 一次返回指数全历史（数千行），不接受起止日期过滤；我们
        本地 ``tail(lookback_days)`` 截断。

        Args:
            symbol: 6 位行业代码 (e.g. ``"801080"`` = 电子), 与
                ``etf_info.sw_l1_code`` 一致 (去掉 ``.SI`` 后缀)。
            lookback_days: 截断到最近 N 个交易日 (默认 400 ≈ 一年半)。

        Returns:
            list of dict ``[{date, close}, ...]`` 按日期升序。空列表表示
            拉取失败 (AKShare 限流 / 网络抖动 / 行业代码错误)。
        """
        try:
            df = ak.index_hist_sw(symbol=symbol, period="day")
        except Exception as exc:
            print(
                f"[AkshareProvider] fetch_sw_industry_index_daily("
                f"{symbol}) failed: {exc}"
            )
            return []

        if df is None or df.empty:
            return []

        if len(df) > lookback_days:
            df = df.tail(lookback_days)

        out: list[dict] = []
        for _, row in df.iterrows():
            period = _coerce_date(row.get("日期"))
            close = _coerce_float(row.get("收盘"))
            if period is None or close is None:
                continue
            out.append({"date": period, "close": close})
        return out

    def fetch_sw_industry_index_info(self) -> list[dict]:
        """申万一级行业清单 (代码 + 名称)。

        用于初始化时获取全部 31 个 SW2021 一级行业的代码清单，便于
        调度任务不依赖硬编码。

        Returns:
            list of ``{index_code, industry_name}`` (e.g.
            ``"801080.SI" / "电子"``)。
        """
        try:
            df = ak.sw_index_first_info()
        except Exception as exc:
            print(f"[AkshareProvider] fetch_sw_industry_index_info failed: {exc}")
            return []

        if df is None or df.empty:
            return []

        out: list[dict] = []
        for _, row in df.iterrows():
            code = row.get("行业代码")
            name = row.get("行业名称")
            if not code or not name:
                continue
            out.append({"index_code": str(code), "industry_name": str(name)})
        return out
