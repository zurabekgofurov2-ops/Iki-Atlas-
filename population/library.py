"""Библиотека популяций — персистентное хранилище, индексированное по географии.

ТЗ 4.3/8: библиотека индексирована по географии, не единая статичная популяция.
Первый запрос по новой стране запускает генерацию; далее популяция хранится
**постоянно** и переиспользуется всеми клиентами, которым нужна эта география.
Отчёты эфемерны (48 ч), а популяция — нет.

Формат хранения — NDJSON (один компактный JSON-профиль на строку, ≈300 байт/
профиль, ТЗ 4.4) + сайдкар-метаданные (seed, count, марджиналы, время создания).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Dict, List, Optional

from .. import config
from ..geo import get_geography
from ..models import AgentProfile
from .generator import generate_population


def _stable_seed(geo_code: str) -> int:
    """Стабильный seed по коду страны — воспроизводимость генерации."""
    return sum((i + 1) * ord(ch) for i, ch in enumerate(geo_code.upper())) * 2654435761 % (2**31)


class PopulationLibrary:
    """Персистентная библиотека популяций по географиям."""

    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root) if root else config.populations_dir()

    # -- пути -------------------------------------------------------------
    def _data_path(self, geo_code: str) -> Path:
        return self.root / f"{geo_code.upper()}.ndjson"

    def _meta_path(self, geo_code: str) -> Path:
        return self.root / f"{geo_code.upper()}.meta.json"

    # -- метаданные -------------------------------------------------------
    def exists(self, geo_code: str) -> bool:
        return self._data_path(geo_code).exists()

    def meta(self, geo_code: str) -> Optional[Dict]:
        mp = self._meta_path(geo_code)
        if not mp.exists():
            return None
        return json.loads(mp.read_text(encoding="utf-8"))

    def count(self, geo_code: str) -> int:
        m = self.meta(geo_code)
        return int(m["count"]) if m else 0

    # -- генерация / персистентность -------------------------------------
    def generate(self, geo_code: str, size: int, seed: Optional[int] = None) -> int:
        """Сгенерировать и **персистентно** сохранить популяцию для географии.

        Проверка гео-допуска (ТЗ 10.3) выполнена в ``get_geography``.
        """
        geo = get_geography(geo_code)
        seed = _stable_seed(geo_code) if seed is None else seed
        agents = generate_population(geo, size, seed)

        self.root.mkdir(parents=True, exist_ok=True)
        dp = self._data_path(geo_code)
        with dp.open("w", encoding="utf-8") as f:
            for a in agents:
                f.write(json.dumps(a.to_dict(), ensure_ascii=False,
                                   separators=(",", ":")))
                f.write("\n")

        # бинарный кэш для быстрой загрузки крупных популяций (до 1,5 млн):
        # канонический формат остаётся JSONL (ТЗ 4.2), pickle — ускоритель
        import pickle
        with self._pickle_path(geo_code).open("wb") as pf:
            pickle.dump(agents, pf, protocol=pickle.HIGHEST_PROTOCOL)

        meta = {
            "geo": geo_code.upper(),
            "name": geo.name,
            "count": len(agents),
            "seed": seed,
            "created_at": time.time(),
            "marginals": self._marginals(agents),
        }
        self._meta_path(geo_code).write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return len(agents)

    def _pickle_path(self, geo_code: str):
        return self.root / f"{geo_code.upper()}.pkl"

    def load(self, geo_code: str, limit: Optional[int] = None) -> List[AgentProfile]:
        # быстрый путь: бинарный кэш (парсинг JSONL на 1,5 млн — минуты)
        pp = self._pickle_path(geo_code)
        if pp.exists():
            import pickle
            try:
                with pp.open("rb") as pf:
                    agents = pickle.load(pf)
                return agents[:limit] if limit is not None else agents
            except Exception:
                pass  # битый кэш — падаем на канонический JSONL
        dp = self._data_path(geo_code)
        if not dp.exists():
            return []
        out: List[AgentProfile] = []
        with dp.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                out.append(AgentProfile.from_dict(json.loads(line)))
                if limit is not None and len(out) >= limit:
                    break
        return out

    def get(self, geo_code: str, size: int, seed: Optional[int] = None) -> List[AgentProfile]:
        """Вернуть выборку размера ``size`` для географии, генерируя при нехватке.

        Библиотека хранит суперсет; клиенты с меньшей выборкой получают
        детерминированный префикс — популяция переиспользуется (ТЗ 4.3).
        """
        if self.count(geo_code) < size:
            self.generate(geo_code, size, seed)
        return self.load(geo_code, limit=size)

    # -- диагностика ------------------------------------------------------
    @staticmethod
    def _marginals(agents: List[AgentProfile]) -> Dict:
        n = max(len(agents), 1)
        by_region: Dict[str, int] = {}
        by_religion: Dict[str, int] = {}
        muslim_obs = 0.0
        muslim_n = 0
        for a in agents:
            by_region[a.region] = by_region.get(a.region, 0) + 1
            by_religion[a.religion] = by_religion.get(a.religion, 0) + 1
            if a.religion == "muslim":
                muslim_obs += a.observance
                muslim_n += 1
        return {
            "region_share": {k: round(v / n, 4) for k, v in by_region.items()},
            "religion_share": {k: round(v / n, 4) for k, v in by_religion.items()},
            "avg_income": int(sum(a.income for a in agents) / n),
            "avg_muslim_observance": round(muslim_obs / max(muslim_n, 1), 3),
        }

    def list_geographies(self) -> List[Dict]:
        if not self.root.exists():
            return []
        out = []
        for mp in sorted(self.root.glob("*.meta.json")):
            out.append(json.loads(mp.read_text(encoding="utf-8")))
        return out
