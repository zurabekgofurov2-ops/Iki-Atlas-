"""Публикационные чёрно-белые диаграммы для отчёта (matplotlib → PNG).

Стиль академический, как в справочных материалах: горизонтальные столбцы со
штриховкой, круговые («пай») в оттенках серого с внешними подписями,
временные ряды с заливкой площади и датированными событиями. Всё Ч/Б.

matplotlib — опциональная зависимость: если он не установлен, ``available()``
вернёт False, и отчёт деградирует к простым таблицам-диаграммам (docx_writer).
"""

from __future__ import annotations

import io
from typing import List, Optional, Sequence, Tuple

try:
    import matplotlib
    matplotlib.use("Agg")                       # без экрана (серверная генерация)
    import matplotlib.pyplot as plt
    from matplotlib import font_manager  # noqa: F401
    _OK = True
except Exception:                               # matplotlib не установлен
    _OK = False

_DPI = 150
_GRAYS = ["#2b2b2b", "#d9d9d9", "#7f7f7f", "#bdbdbd", "#4d4d4d", "#efefef"]


def available() -> bool:
    return _OK


def _style():
    plt.rcParams.update({
        "font.size": 13, "font.family": "DejaVu Sans",
        "axes.edgecolor": "#000000", "axes.linewidth": 1.0,
        "axes.grid": True, "grid.color": "#cccccc", "grid.linewidth": 0.8,
        "figure.facecolor": "white", "axes.facecolor": "white",
        "savefig.facecolor": "white",
    })


def _ru(v: float, d: int = 1, pct: bool = False, signed: bool = False) -> str:
    s = f"{v:+.{d}f}" if signed else f"{v:.{d}f}"
    return s.replace(".", ",") + ("%" if pct else "")


def _png(fig) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=_DPI, bbox_inches="tight",
                facecolor="white")
    plt.close(fig)
    return buf.getvalue()


def hbar(items: Sequence[Tuple[str, float]], xlabel: str = "",
         signed: bool = False, unit: str = "%", dec: int = 1,
         size: Tuple[float, float] = (9.0, 0.0)) -> bytes:
    """Горизонтальные столбцы со штриховкой (Ч/Б). items — [(подпись, значение)].

    ``value`` — уже в единицах отображения (46.3 для 46,3%). Отрицательные уходят
    влево от нуля; у каждого столбца — подпись со значением и ``unit``; ноль —
    жирная вертикаль (справочный стиль).
    """
    _style()
    labels = [l for l, _ in items]
    vals = [float(v) for _, v in items]
    n = len(items)
    h = size[1] or max(2.2, 0.62 * n + 1.0)
    fig, ax = plt.subplots(figsize=(size[0], h))
    ypos = range(n)
    ax.barh(list(ypos), vals, height=0.62, facecolor="white",
            edgecolor="black", linewidth=1.2, hatch="....", zorder=3)
    ax.set_yticks(list(ypos))
    ax.set_yticklabels(labels)
    ax.invert_yaxis()                            # первый элемент — сверху
    ax.axvline(0, color="black", linewidth=1.6, zorder=4)
    ax.grid(axis="y", visible=False)
    ax.grid(axis="x", visible=True)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    span = (max(vals + [0]) - min(vals + [0])) or 1.0
    for y, v in zip(ypos, vals):
        ax.annotate(_ru(v, dec, signed=signed) + unit, (v, y),
                    xytext=(6 if v >= 0 else -6, 0), textcoords="offset points",
                    va="center", ha="left" if v >= 0 else "right",
                    fontweight="bold", fontsize=12)
    if xlabel:
        ax.set_xlabel(xlabel)
    ax.margins(x=0.16)
    return _png(fig)


def pie(items: Sequence[Tuple[str, float]],
        size: Tuple[float, float] = (7.2, 4.6)) -> bytes:
    """Круговая («пай») диаграмма в оттенках серого, внешние подписи с процентами."""
    _style()
    labels = [l for l, _ in items]
    vals = [max(0.0, float(v)) for _, v in items]
    total = sum(vals) or 1.0
    fig, ax = plt.subplots(figsize=size)
    colors = [_GRAYS[i % len(_GRAYS)] for i in range(len(items))]

    def _autopct(pctval):
        return _ru(pctval, 1, pct=True)

    wedges, texts, autotexts = ax.pie(
        vals, labels=labels, colors=colors, startangle=90, counterclock=False,
        autopct=_autopct, pctdistance=0.72,
        wedgeprops={"edgecolor": "black", "linewidth": 1.4},
        textprops={"fontsize": 12})
    for i, at in enumerate(autotexts):
        # тёмные секторы — белый текст, светлые — чёрный (контраст)
        dark = colors[i] in ("#2b2b2b", "#4d4d4d", "#7f7f7f")
        at.set_color("white" if dark else "black")
        at.set_fontweight("bold")
    ax.set_aspect("equal")
    ax.grid(False)
    return _png(fig)


def area(x: Sequence[float], y: Sequence[float], xlabel: str = "",
         ylabel: str = "", events: Optional[Sequence[Tuple[float, str]]] = None,
         hlines: Optional[Sequence[Tuple[float, str]]] = None,
         size: Tuple[float, float] = (9.0, 4.0)) -> bytes:
    """Временной ряд с заливкой площади (Ч/Б), опц. датированные события и уровни."""
    _style()
    fig, ax = plt.subplots(figsize=size)
    ax.fill_between(list(x), list(y), color="#d9d9d9", zorder=2)
    ax.plot(list(x), list(y), color="black", linewidth=2.4, zorder=3,
            marker="o", markersize=4, markerfacecolor="black")
    xs = list(x)
    x0, x1 = xs[0], xs[-1]
    for i, (hy, hlbl) in enumerate(hlines or []):
        ax.axhline(hy, color="#555555", linewidth=1.2, linestyle="--", zorder=2)
        lx = x0 + (0.10 + 0.34 * i) * (x1 - x0 or 1)   # разнести подписи по x
        ax.annotate(hlbl, (lx, hy), xytext=(0, 4), textcoords="offset points",
                    fontsize=10, color="#222222", ha="left", va="bottom", zorder=5,
                    bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.85))
    for ex, elbl in (events or []):
        ax.axvline(ex, color="#555555", linewidth=1.2, linestyle="--", zorder=2)
        if elbl:
            ax.annotate(elbl, (ex, max(y)), xytext=(4, -2),
                        textcoords="offset points", fontsize=10, color="#333333")
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    if xlabel:
        ax.set_xlabel(xlabel)
    if ylabel:
        ax.set_ylabel(ylabel)
    ax.margins(x=0.02)
    ax.set_ylim(bottom=min(0, min(y)))
    return _png(fig)
