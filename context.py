from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional
import pandas as pd


@dataclass
class PipelineContext:
    df: pd.DataFrame
    freq: Optional[str]
    time_col: str
    value_col: str
    mae: Optional[float] = None
    mape: Optional[float] = None
    rmse: Optional[float] = None
    model_name: Optional[str] = None
    logarithmized: bool = False
    log_base: Optional[float] = None  # math.e (ln) или 10 (log10)
    # Фактические и предсказанные значения на тестовой выборке.
    # Хранятся в той же шкале, что и df.value_col в момент работы модели.
    # ExpTransformExecutor применяет к ним обратное преобразование;
    # RecalcMetricsExecutor пересчитывает mae/mape/rmse по этим рядам.
    test_actual: Optional[pd.Series] = None
    test_predicted: Optional[pd.Series] = None