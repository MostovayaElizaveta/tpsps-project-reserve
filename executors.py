from __future__ import annotations

import logging
import math
from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, Protocol

_logger = logging.getLogger(__name__)

# Системные директории, в которые запрещена запись
_FORBIDDEN_ROOTS: tuple[Path, ...] = (
    Path("C:/Windows"),
    Path("C:/Windows/System32"),
    Path("/etc"),
    Path("/usr"),
    Path("/bin"),
    Path("/sbin"),
    Path("/boot"),
)


def _validate_export_path(raw: str) -> Path:
    """
    Разрешает путь экспорта в абсолютный и проверяет, что он не указывает
    на системные директории. Возвращает абсолютный Path.
    """
    p = Path(raw).resolve()

    for forbidden in _FORBIDDEN_ROOTS:
        try:
            p.relative_to(forbidden.resolve())
            raise RuntimeError(
                f"Export CSV: запись в системную директорию запрещена: {p}"
            )
        except ValueError:
            pass  # не является дочерним — всё в порядке

    return p

import numpy as np
import pandas as pd
from PySide6 import QtWidgets

from context import PipelineContext
from csvwizard import Wizard
from technical.report_channel import ReportChannel
from technical.plots import GraphPlots
from technical.arima_executor import ArimaExecutor
from technical.sarima_executor import SarimaExecutor
from technical.ets_executor import EtsExecutor
from technical.ensemble_executor import EnsembleExecutor
from technical.ensemble_by_errors_executor import EnsembleByErrorsExecutor


class NodeExecutor(Protocol):
    def run(self, node, inputs: Dict[str, Any], report: ReportChannel) -> Dict[str, Any]:
        ...


def _parse_int(node, prop_name: str, default: int) -> int:
    raw = (node.get_property(prop_name) or "").strip()
    try:
        return int(raw)
    except Exception:
        return default


def _parse_str(node, prop_name: str, default: str) -> str:
    raw = (node.get_property(prop_name) or "").strip()
    return raw or default


class StartCsvExecutor:
    def run(self, node, inputs: Dict[str, Any], report: ReportChannel) -> Dict[str, Any]:
        csv_path = (node.get_property("csv_path") or "").strip()
        if not csv_path:
            raise RuntimeError("START: не задан csv_path")

        p = Path(csv_path)
        if not p.exists():
            raise RuntimeError(f"START: CSV файл не найден: {p}")

        df = pd.read_csv(p)
        if df.empty:
            raise RuntimeError("START: CSV пустой")

        if callable(getattr(report, "wizard_opener", None)):
            # Threading mode: open wizard via main-thread callback
            ctx = report.wizard_opener(df, report)
            if ctx is None:
                raise RuntimeError("Отменено пользователем")
        else:
            # Direct mode (no background thread)
            w = Wizard(df, report=report)
            if w.exec() != QtWidgets.QDialog.Accepted:
                raise RuntimeError("Отменено пользователем")
            ctx = w.result_context()

        report.add_text(
            f"Загружено строк: {len(ctx.df)}\n"
            f"time_col: {ctx.time_col}\n"
            f"value_col: {ctx.value_col}\n"
            f"freq: {ctx.freq}",
            title="Загрузка данных",
        )

        return {"ctx": ctx}


class SimpleSeriesPlotExecutor:
    def run(self, node, inputs, report):
        ctx = inputs["ctx"]
        fig = GraphPlots.time_series(ctx)
        report.add_figure(fig, title="Временной ряд")
        return {"ctx": ctx}


class ACFPlotExecutor:
    def run(self, node, inputs, report):
        ctx = inputs["ctx"]
        lags = _parse_int(node, "lags", 40)
        fig = GraphPlots.acf(ctx, lags=lags)
        report.add_figure(fig, title=f"ACF (lags={lags})")
        return {"ctx": ctx}


class PACFPlotExecutor:
    def run(self, node, inputs, report):
        ctx = inputs["ctx"]
        lags = _parse_int(node, "lags", 40)
        fig = GraphPlots.pacf(ctx, lags=lags)
        report.add_figure(fig, title=f"PACF (lags={lags})")
        return {"ctx": ctx}


class RollingStatsPlotExecutor:
    def run(self, node, inputs, report):
        ctx = inputs["ctx"]
        window = _parse_int(node, "window", 12)
        fig = GraphPlots.rolling_stats(ctx, window=window)
        report.add_figure(fig, title=f"Скользящие статистики (window={window})")
        return {"ctx": ctx}


class DifferencePlotExecutor:
    def run(self, node, inputs, report):
        ctx = inputs["ctx"]
        order = _parse_int(node, "order", 1)
        fig = GraphPlots.difference(ctx, order=order)
        report.add_figure(fig, title=f"Разность порядка {order}")
        return {"ctx": ctx}


class SeasonalDifferencePlotExecutor:
    def run(self, node, inputs, report):
        ctx = inputs["ctx"]
        seasonal_period = _parse_int(node, "seasonal_period", 12)
        fig = GraphPlots.seasonal_difference(ctx, seasonal_period=seasonal_period)
        report.add_figure(fig, title=f"Сезонная разность (lag={seasonal_period})")
        return {"ctx": ctx}


class DecompositionPlotExecutor:
    def run(self, node, inputs, report):
        ctx = inputs["ctx"]
        period = _parse_int(node, "period", 12)
        model = _parse_str(node, "model", "additive")
        fig = GraphPlots.decomposition(ctx, period=period, model=model)
        report.add_figure(fig, title=f"Decomposition ({model}, period={period})")
        return {"ctx": ctx}


class HistogramPlotExecutor:
    def run(self, node, inputs, report):
        ctx = inputs["ctx"]
        bins = _parse_int(node, "bins", 30)
        fig = GraphPlots.histogram(ctx, bins=bins)
        report.add_figure(fig, title=f"Гистограмма (bins={bins})")
        return {"ctx": ctx}


class QQPlotExecutor:
    def run(self, node, inputs, report):
        ctx = inputs["ctx"]
        fig = GraphPlots.qq(ctx)
        report.add_figure(fig, title="Q-Q plot")
        return {"ctx": ctx}


class SeasonalProfilePlotExecutor:
    def run(self, node, inputs, report):
        ctx = inputs["ctx"]
        fig = GraphPlots.seasonal_profile(ctx)
        report.add_figure(fig, title="Сезонный профиль")
        return {"ctx": ctx}


class LogTransformExecutor:
    def run(self, node, inputs: Dict[str, Any], report: ReportChannel) -> Dict[str, Any]:
        ctx: PipelineContext = inputs["ctx"]
        log_type = _parse_str(node, "log_type", "ln")

        if ctx.logarithmized:
            raise RuntimeError(
                "Логарифмирование: данные уже логарифмированы. "
                "Сначала примените узел «Экспонента» для обратного преобразования."
            )

        values = ctx.df[ctx.value_col]
        n_total = len(values)
        n_nonpos = int((values <= 0).sum())

        if n_nonpos > 0:
            raise RuntimeError(
                f"Логарифмирование: в колонке «{ctx.value_col}» найдено {n_nonpos} "
                f"неположительных значений (≤ 0). Логарифм определён только для x > 0."
            )

        new_df = ctx.df.copy()

        if log_type == "ln":
            new_df[ctx.value_col] = np.log(values)
            label = "натуральный логарифм (ln)"
            base_str = "e ≈ 2.718"
        else:
            new_df[ctx.value_col] = np.log10(values)
            label = "десятичный логарифм (log₁₀)"
            base_str = "10"

        # test_actual/test_predicted сбрасываются: они принадлежат модели,
        # обученной до логарифмирования, и больше не соответствуют шкале df.
        new_ctx = replace(ctx, df=new_df, logarithmized=True,
                          log_base=math.e if log_type == "ln" else 10.0,
                          test_actual=None, test_predicted=None)

        v_before = values.describe()
        v_after = new_ctx.df[ctx.value_col].describe()

        report.add_text(
            f"Применён {label}\n"
            f"Основание: {base_str}\n"
            f"Строк обработано: {n_total}\n\n"
            f"До:\n"
            f"  min={v_before['min']:.4g}  max={v_before['max']:.4g}"
            f"  среднее={v_before['mean']:.4g}\n"
            f"После:\n"
            f"  min={v_after['min']:.4g}  max={v_after['max']:.4g}"
            f"  среднее={v_after['mean']:.4g}",
            title="Логарифмирование",
        )

        return {"ctx": new_ctx}


class ExpTransformExecutor:
    def run(self, node, inputs: Dict[str, Any], report: ReportChannel) -> Dict[str, Any]:
        ctx: PipelineContext = inputs["ctx"]

        if not ctx.logarithmized:
            raise RuntimeError(
                "Экспонента: данные не помечены как логарифмированные. "
                "Убедитесь, что перед этим узлом стоит узел «Логарифм»."
            )

        values = ctx.df[ctx.value_col]
        use_log10 = (ctx.log_base == 10.0)

        def _inv(s: pd.Series) -> pd.Series:
            return np.power(10.0, s) if use_log10 else np.exp(s)

        new_df = ctx.df.copy()

        # Обратное преобразование тестовых рядов (если модель уже работала)
        new_test_actual    = _inv(ctx.test_actual)    if ctx.test_actual    is not None else None
        new_test_predicted = _inv(ctx.test_predicted) if ctx.test_predicted is not None else None

        new_ctx = replace(ctx, df=new_df, logarithmized=False, log_base=None,
                          test_actual=new_test_actual, test_predicted=new_test_predicted)

        if use_log10:
            new_ctx.df[ctx.value_col] = np.power(10.0, values)
            label = "10^x  (обратное к log₁₀)"
        else:
            new_ctx.df[ctx.value_col] = np.exp(values)
            label = "e^x  (обратное к ln)"

        v_before = values.describe()
        v_after = new_ctx.df[ctx.value_col].describe()

        test_note = ""
        if new_test_actual is not None:
            test_note = f"\nТестовые ряды ({len(new_test_actual)} точек) также преобразованы."

        report.add_text(
            f"Применено обратное преобразование: {label}\n"
            f"Строк обработано: {len(values)}{test_note}\n\n"
            f"До (лог. шкала):\n"
            f"  min={v_before['min']:.4g}  max={v_before['max']:.4g}"
            f"  среднее={v_before['mean']:.4g}\n"
            f"После (исходная шкала):\n"
            f"  min={v_after['min']:.4g}  max={v_after['max']:.4g}"
            f"  среднее={v_after['mean']:.4g}",
            title="Экспоненцирование",
        )

        return {"ctx": new_ctx}


class RecalcMetricsExecutor:
    def run(self, node, inputs: Dict[str, Any], report: ReportChannel) -> Dict[str, Any]:
        ctx: PipelineContext = inputs["ctx"]

        if ctx.test_actual is None or ctx.test_predicted is None:
            raise RuntimeError(
                "Пересчёт метрик: в контексте отсутствуют тестовые ряды. "
                "Убедитесь, что перед этим узлом стоит модель (ARIMA/SARIMA/ETS)."
            )

        if ctx.logarithmized:
            raise RuntimeError(
                "Пересчёт метрик: данные всё ещё в логарифмической шкале. "
                "Сначала примените узел «Экспонента», затем «Пересчёт метрик»."
            )

        y_true = ctx.test_actual.reset_index(drop=True)
        y_pred = ctx.test_predicted.reset_index(drop=True)

        from math import sqrt as _sqrt

        new_mae  = float(np.mean(np.abs(y_true - y_pred)))
        new_rmse = float(_sqrt(float(np.mean((y_true - y_pred) ** 2))))
        mask = y_true != 0
        new_mape = (
            float(np.mean(np.abs((y_true[mask] - y_pred[mask]) / y_true[mask])) * 100.0)
            if mask.any() else float("nan")
        )

        old_mae  = ctx.mae
        old_mape = ctx.mape
        old_rmse = ctx.rmse

        new_ctx = replace(ctx, mae=new_mae, mape=new_mape, rmse=new_rmse)

        def _fmt(v):
            return f"{v:.4f}" if v is not None and np.isfinite(v) else "—"

        report.add_table(
            headers=["Метрика", "В лог. шкале (до exp)", "В исходной шкале (после exp)"],
            rows=[
                ["MAE",  _fmt(old_mae),  f"{new_mae:.4f}"],
                ["RMSE", _fmt(old_rmse), f"{new_rmse:.4f}"],
                ["MAPE, %",
                 _fmt(old_mape),
                 f"{new_mape:.2f}" if np.isfinite(new_mape) else "не вычисляется (нули в фактических)"],
            ],
            title=f"Пересчёт метрик в исходной шкале — {ctx.model_name or 'модель'}",
        )

        return {"ctx": new_ctx}


class OutlierCleaningExecutor:
    def run(self, node, inputs: Dict[str, Any], report: ReportChannel) -> Dict[str, Any]:
        from technical.clearing import Clearing

        ctx: PipelineContext = inputs["ctx"]

        raw_threshold = (node.get_property("threshold") or "3.5").strip()
        try:
            threshold = float(raw_threshold)
            if threshold <= 0:
                raise ValueError
        except ValueError:
            threshold = 3.5

        fill_policy = (node.get_property("fill_policy") or "time").strip()
        if fill_policy not in ("time", "ffill", "bfill", "const", "none"):
            fill_policy = "time"

        raw_fill_value = (node.get_property("fill_value") or "0.0").strip()
        try:
            fill_value = float(raw_fill_value)
        except ValueError:
            fill_value = 0.0

        log_lines: list[str] = []
        clearing = Clearing(log_func=log_lines.append)

        new_ctx = clearing.detect_and_fix_outliers(
            ctx,
            threshold=threshold,
            fill_policy=fill_policy,
            fill_value=fill_value,
        )

        report.add_text(
            "\n".join(log_lines),
            title="Очистка выбросов",
        )

        return {"ctx": new_ctx}


class ExportCsvExecutor:
    def run(self, node, inputs: Dict[str, Any], report: ReportChannel) -> Dict[str, Any]:
        ctx: PipelineContext = inputs["ctx"]
        export_path = (node.get_property("export_path") or "").strip()
        if not export_path:
            raise RuntimeError("Export CSV: не задан путь для выгрузки.")

        p = _validate_export_path(export_path)
        p.parent.mkdir(parents=True, exist_ok=True)

        ctx.df.to_csv(p, index=False)

        report.add_text(
            f"Данные экспортированы в: {p}\nСтрок: {len(ctx.df)}, столбцов: {len(ctx.df.columns)}",
            title="Экспорт CSV",
        )

        return {"ctx": ctx}


EXECUTORS = {
    "pipeline.start.StartCsvNode": StartCsvExecutor(),
    "pipeline.plot.SimpleSeriesPlotNode": SimpleSeriesPlotExecutor(),
    "pipeline.plot.ACFPlotNode": ACFPlotExecutor(),
    "pipeline.plot.PACFPlotNode": PACFPlotExecutor(),
    "pipeline.plot.RollingStatsPlotNode": RollingStatsPlotExecutor(),
    "pipeline.plot.DifferencePlotNode": DifferencePlotExecutor(),
    "pipeline.plot.SeasonalDifferencePlotNode": SeasonalDifferencePlotExecutor(),
    "pipeline.plot.DecompositionPlotNode": DecompositionPlotExecutor(),
    "pipeline.plot.HistogramPlotNode": HistogramPlotExecutor(),
    "pipeline.plot.QQPlotNode": QQPlotExecutor(),
    "pipeline.plot.SeasonalProfilePlotNode": SeasonalProfilePlotExecutor(),
    "pipeline.model.ArimaModelNode": ArimaExecutor(),
    "pipeline.model.SarimaModelNode": SarimaExecutor(),
    "pipeline.model.EtsModelNode": EtsExecutor(),
    "pipeline.ensemble.EnsembleModelNode": EnsembleExecutor(),
    "pipeline.ensemble.EnsembleByErrorsModelNode": EnsembleByErrorsExecutor(),
    "pipeline.transform.LogTransformNode": LogTransformExecutor(),
    "pipeline.transform.ExpTransformNode": ExpTransformExecutor(),
    "pipeline.transform.RecalcMetricsNode": RecalcMetricsExecutor(),
    "pipeline.transform.OutlierCleaningNode": OutlierCleaningExecutor(),
    "pipeline.export.ExportCsvNode": ExportCsvExecutor(),
}