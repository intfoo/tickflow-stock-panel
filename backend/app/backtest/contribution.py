"""回测标的市值贡献归因 (fork 私有)。

上游 v0.5 起 tivelo-backtest 迁为独立包, ``SimResult`` 不再携带
``symbol_contributions``; 这里按 fork 原模拟器算法 (逐日盯市:
``contribution_i(d) = mv_i(d) - mv_i(d-1) - 当日净投入_i(d)``) 从成交记录 +
收盘价在后端重算, 恒有 ``Σsymbol(当年 pnl) = 当年权益变动`` (含未实现浮动)。
"""
from __future__ import annotations

from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date as _date
from typing import Any

import numpy as np
import polars as pl


def _date_text(value: Any) -> str:
    if isinstance(value, _date):
        return value.isoformat()
    text = str(value or "")
    return text[:10]


@dataclass
class _Position:
    shares: float
    entry_price: float


def _compute(
    trades: list[Any],
    *,
    calendar: list[str],
    name_by_symbol: dict[str, str],
    close_lookup: Callable[[str, str], float | None],
) -> list[dict]:
    if not trades:
        return []
    entries: dict[str, list[Any]] = {}
    exits: dict[str, list[Any]] = {}
    for trade in trades:
        entries.setdefault(_date_text(trade.entry_date), []).append(trade)
        exits.setdefault(_date_text(trade.exit_date), []).append(trade)
    start = min(entries)
    stop = max(exits)
    positions: dict[str, _Position] = {}
    prev_market_values: dict[str, float] = {}
    contrib_by_symbol_year: dict[str, dict[int, float]] = {}

    for date_text in calendar:
        if date_text < start or date_text > stop:
            continue
        day_invest: dict[str, float] = {}
        for trade in exits.get(date_text, ()):
            symbol = str(trade.symbol)
            positions.pop(symbol, None)
            day_invest[symbol] = day_invest.get(symbol, 0.0) - float(trade.exit_value)
        for trade in entries.get(date_text, ()):
            symbol = str(trade.symbol)
            positions[symbol] = _Position(
                shares=float(trade.shares),
                entry_price=float(trade.entry_price),
            )
            day_invest[symbol] = day_invest.get(symbol, 0.0) + float(trade.entry_value)

        year = int(date_text[:4])
        for symbol in set(positions) | set(prev_market_values):
            pos = positions.get(symbol)
            if pos is not None:
                mark = close_lookup(symbol, date_text)
                if mark is None or not (mark > 0):
                    mark = pos.entry_price
                mv = pos.shares * float(mark)
            else:
                mv = 0.0
            delta = mv - prev_market_values.get(symbol, 0.0) - day_invest.get(symbol, 0.0)
            if abs(delta) > 1e-9:
                per_year = contrib_by_symbol_year.setdefault(symbol, {})
                per_year[year] = per_year.get(year, 0.0) + delta
            if mv > 0.0:
                prev_market_values[symbol] = mv
            else:
                prev_market_values.pop(symbol, None)

    return [
        {
            "symbol": symbol,
            "name": name_by_symbol.get(symbol, ""),
            "year": year,
            # float() 转换: delta 可能经 numpy 标量传播, JSON 序列化不接受
            "pnl": round(float(pnl), 2),
        }
        for symbol, per_year in contrib_by_symbol_year.items()
        for year, pnl in sorted(per_year.items())
    ]


def from_market_matrix(trades: list[Any], matrix: Any) -> list[dict]:
    """从日线/分钟回测的 MarketMatrix 计算贡献 (与模拟器同一收盘价口径)。"""
    if not trades:
        return []
    raw_labels = tuple(str(label) for label in matrix.timestamp_labels)
    labels = tuple(label[:10] for label in raw_labels)
    symbols = tuple(str(sym) for sym in matrix.symbols)
    names = tuple(str(name) for name in getattr(matrix, "names", ()))
    symbol_ids = {sym: idx for idx, sym in enumerate(symbols)}
    name_by_symbol = {
        sym: names[idx] if idx < len(names) else ""
        for sym, idx in symbol_ids.items()
    }
    close = np.asarray(matrix.close)
    date_to_time: dict[str, int] = {}
    for time_id, label in enumerate(labels):
        date_to_time.setdefault(label, time_id)

    valid_closes: dict[str, tuple[list[int], np.ndarray]] = {}
    for symbol in {str(t.symbol) for t in trades}:
        asset_id = symbol_ids.get(symbol)
        if asset_id is None:
            valid_closes[symbol] = ([], np.array([], dtype=np.float64))
            continue
        column = close[:, asset_id].astype(np.float64, copy=False)
        valid_mask = np.isfinite(column) & (column > 0)
        valid_closes[symbol] = (
            list(np.flatnonzero(valid_mask).tolist()),
            column[valid_mask],
        )

    def close_lookup(symbol: str, date_text: str) -> float | None:
        time_id = date_to_time.get(date_text)
        entry = valid_closes.get(symbol)
        if time_id is None or entry is None:
            return None
        times, values = entry
        if not times:
            return None
        idx = bisect_right(times, time_id) - 1
        if idx < 0:
            return None
        return float(values[idx])

    return _compute(
        trades,
        calendar=list(dict.fromkeys(labels)),
        name_by_symbol=name_by_symbol,
        close_lookup=close_lookup,
    )


def from_panel(trades: list[Any], panel: pl.DataFrame | None) -> list[dict]:
    """从日线 panel (symbol/date/close) 计算贡献 (分钟策略回测路径)。"""
    if not trades or panel is None or panel.is_empty():
        return []
    if not {"symbol", "date", "close"}.issubset(panel.columns):
        return []
    used = sorted({str(t.symbol) for t in trades})
    frame = panel.select(
        pl.col("symbol").cast(pl.Utf8),
        pl.col("date").cast(pl.Utf8).str.slice(0, 10).alias("_d"),
        pl.col("close").cast(pl.Float64),
    ).filter(pl.col("symbol").is_in(used))
    calendar = sorted(set(frame["_d"].drop_nulls().to_list()))
    name_by_symbol: dict[str, str] = {}
    if "name" in panel.columns:
        for sym, name in (
            panel.select(pl.col("symbol").cast(pl.Utf8), pl.col("name").cast(pl.Utf8))
            .unique(subset=["symbol"])
            .iter_rows()
        ):
            name_by_symbol[str(sym)] = name or ""
    per_symbol: dict[str, tuple[list[str], list[float]]] = {}
    for symbol, date_text, close in frame.iter_rows():
        if close is None or not np.isfinite(close) or close <= 0:
            continue
        per_symbol.setdefault(str(symbol), ([], []))[0].append(str(date_text))
        per_symbol[str(symbol)][1].append(float(close))
    for symbol, (dates, values) in per_symbol.items():
        if dates != sorted(dates):
            order = sorted(range(len(dates)), key=dates.__getitem__)
            per_symbol[symbol] = ([dates[i] for i in order], [values[i] for i in order])

    def close_lookup(symbol: str, date_text: str) -> float | None:
        entry = per_symbol.get(symbol)
        if not entry:
            return None
        dates, values = entry
        idx = bisect_right(dates, date_text) - 1
        if idx < 0:
            return None
        return values[idx]

    return _compute(
        trades,
        calendar=calendar,
        name_by_symbol=name_by_symbol,
        close_lookup=close_lookup,
    )
