"""Estatística determinística para pontuar o interesse de cada gráfico."""
from __future__ import annotations

import math

import numpy as np


def eta_squared(groups: np.ndarray, values: np.ndarray) -> float:
    """Variância explicada pela dimensão (ANOVA de um fator)."""
    if len(values) < 3:
        return 0.0
    mean = values.mean()
    ss_tot = float(((values - mean) ** 2).sum())
    if ss_tot <= 0:
        return 0.0
    ss_b = 0.0
    uniq, inv = np.unique(groups, return_inverse=True)
    for k in range(len(uniq)):
        v = values[inv == k]
        if len(v):
            ss_b += len(v) * (v.mean() - mean) ** 2
    return max(0.0, min(1.0, ss_b / ss_tot))


def unevenness(shares: list[float]) -> float:
    """1 - entropia normalizada: 0 = tudo igual, 1 = uma categoria domina."""
    s = [x for x in shares if x > 0]
    k = len(s)
    if k <= 1:
        return 0.0
    tot = sum(s)
    h = -sum((x / tot) * math.log(x / tot) for x in s)
    return max(0.0, 1 - h / math.log(k))


def mann_kendall(series: list[float]) -> tuple[float, float]:
    """Retorna (tau, z). |z| > 1,96 ≈ tendência significativa a 5%."""
    x = [v for v in series if v is not None and not (isinstance(v, float) and math.isnan(v))]
    n = len(x)
    if n < 4:
        return 0.0, 0.0
    s = 0
    for i in range(n - 1):
        for j in range(i + 1, n):
            d = x[j] - x[i]
            s += (d > 0) - (d < 0)
    var = n * (n - 1) * (2 * n + 5) / 18
    z = (s - 1) / math.sqrt(var) if s > 0 else (s + 1) / math.sqrt(var) if s < 0 else 0.0
    tau = s / (n * (n - 1) / 2)
    return tau, z


def gini(values: list[float]) -> float:
    v = np.sort(np.array([max(0.0, float(x)) for x in values if x is not None]))
    n = len(v)
    if n < 2 or v.sum() <= 0:
        return 0.0
    cum = np.cumsum(v)
    return float((n + 1 - 2 * (cum.sum() / cum[-1])) / n)


def spearman(x: np.ndarray, y: np.ndarray) -> float:
    if len(x) < 3:
        return 0.0
    rx = np.argsort(np.argsort(x)).astype(float)
    ry = np.argsort(np.argsort(y)).astype(float)
    if rx.std() == 0 or ry.std() == 0:
        return 0.0
    return float(np.corrcoef(rx, ry)[0, 1])


def skewness(x: np.ndarray) -> float:
    if len(x) < 3 or x.std() == 0:
        return 0.0
    return float(((x - x.mean()) ** 3).mean() / x.std() ** 3)
