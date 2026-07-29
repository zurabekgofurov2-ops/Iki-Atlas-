"""Жизненный цикл данных (ТЗ раздел 8).

Отчёт (.docx) и визуализация (.html) хранятся 48 часов и затем **физически**
удаляются — не скрываются в интерфейсе, а именно стираются с диска. Популяция
агентов, напротив, хранится постоянно и отдельно по каждой географии — за это
отвечает ``population.library`` (эта единица цикла её не трогает).
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import config
from .models import Report
from .reports.docx_writer import write_report_docx
from .reports.html_viz import write_report_html
from .reports.xlsx_writer import write_xlsx


class ReportStore:
    """Хранилище эфемерных отчётов с TTL 48 часов и физическим удалением."""

    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root) if root else config.reports_dir()

    def _dir(self, report_id: str) -> Path:
        return self.root / report_id

    def render(self, report: Report,
               trace: Optional[List[Dict[str, Any]]] = None) -> Report:
        """Сгенерировать .docx + .xlsx + .html и зарегистрировать TTL."""
        d = self._dir(report.id)
        d.mkdir(parents=True, exist_ok=True)
        report.docx_path = write_report_docx(report, str(d / "report.docx"))
        report.xlsx_path = write_xlsx(report, str(d / "report.xlsx"))
        report.html_path = write_report_html(report, str(d / "viz.html"), trace)
        meta = {
            "id": report.id,
            "created_at": report.created_at,
            "expires_at": report.expires_at,
            "geo": report.geo,
            "tier": report.tier,
            "decision_text": report.decision_text,
            "docx": report.docx_path,
            "xlsx": report.xlsx_path,
            "html": report.html_path,
        }
        (d / "meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        # живая карта: каждый агент выборки (до MAP_AGENTS_CAP) отдельным
        # компактным файлом — report.json остаётся лёгким
        if report.map_agents:
            (d / "agents.json").write_text(
                json.dumps({"n_total": report.sample_size,
                            "agents": report.map_agents},
                           ensure_ascii=False, separators=(",", ":")),
                encoding="utf-8",
            )
            report.map_agents = []
        (d / "report.json").write_text(
            json.dumps(report.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return report

    @staticmethod
    def _safe_id(report_id: str) -> bool:
        """id отчёта не должен выводить за папку отчётов (обход каталога).

        id генерируются платформой (hex), поэтому строгая проверка безопасна:
        сепараторы пути и ``..`` запрещены. Это защита на будущее — сейчас kind
        берётся из белого списка имён, но валидировать вход дешевле, чем полагаться
        на это в каждом новом код-пути."""
        return bool(report_id) and not (
            "/" in report_id or "\\" in report_id or ".." in report_id
            or report_id in (".", ""))

    def path(self, report_id: str, kind: str) -> Optional[Path]:
        """Путь к артефакту (kind: docx|html|report). None если истёк/нет/небезопасен."""
        if not self._safe_id(report_id):
            return None
        d = self._dir(report_id)
        mp = d / "meta.json"
        if not mp.exists():
            return None
        meta = json.loads(mp.read_text(encoding="utf-8"))
        if meta.get("expires_at", 0) < time.time():
            return None
        name = {"docx": "report.docx", "html": "viz.html",
                "report": "report.json", "agents": "agents.json"}.get(kind)
        p = d / name if name else None
        return p if (p and p.exists()) else None

    def list_active(self, now: Optional[float] = None) -> List[Dict[str, Any]]:
        now = now if now is not None else time.time()
        out: List[Dict[str, Any]] = []
        if not self.root.exists():
            return out
        for mp in sorted(self.root.glob("*/meta.json")):
            meta = json.loads(mp.read_text(encoding="utf-8"))
            if meta.get("expires_at", 0) >= now:
                out.append(meta)
        return out

    def purge_expired(self, now: Optional[float] = None) -> List[str]:
        """Физически удалить отчёты старше TTL. Возвращает id удалённых.

        Популяция (population.library) не затрагивается — она постоянна (ТЗ 8).
        """
        now = now if now is not None else time.time()
        purged: List[str] = []
        if not self.root.exists():
            return purged
        for mp in list(self.root.glob("*/meta.json")):
            try:
                meta = json.loads(mp.read_text(encoding="utf-8"))
            except Exception:
                continue
            if meta.get("expires_at", 0) < now:
                shutil.rmtree(mp.parent, ignore_errors=True)  # физическое удаление
                purged.append(meta.get("id", mp.parent.name))
        return purged
