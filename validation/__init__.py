"""Доказательный бэктест точности (оффлайн, воспроизводимо).

Честность прежде всего: этот пакет доказывает ВНУТРЕННЮЮ валидность платформы на
синтетической правде — калибровочное покрытие честных интервалов, снятие смещения
реактивной моделью, снижение ошибки петлёй обучения и восстановление ИЗВЕСТНОЙ
причинной связи без ложных срабатываний. Он НЕ заявляет реальную рыночную точность
— её тот же харнесс считает на реальных парах «решение→факт» через ``score_real``.
"""

from .backtest import (run_backtest, backtest_accuracy, backtest_learning,
                       backtest_discovery, score_real, backfill_ledger,
                       proof_html, ProofReport)

__all__ = ["run_backtest", "backtest_accuracy", "backtest_learning",
           "backtest_discovery", "score_real", "backfill_ledger",
           "proof_html", "ProofReport"]
