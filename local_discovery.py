# -*- coding: utf-8 -*-
"""Обход локальных файлов клиента для авто-предложения биндингов интеграций.

Клиент говорит «вот папка, где лежат наши данные» (сотни тысяч разрозненных,
несистематизированных файлов — вручную не промаппить), а не размечает каждый
файл вручную. Этот модуль обходит дерево папок, для каждого поддерживаемого
файла берёт сэмпл строк и отдаёт его в уже существующий
``iki.integrations.autobind.infer_binding`` — тот же авто-маппинг полей и
честная приватность по умолчанию (неопознанные поля не берутся), что и у
любого другого источника.

Ключевой инвариант не меняется и здесь: ``infer_binding()`` возвращает биндинг
с ``consent.granted=False`` — обход ТОЛЬКО предлагает, ничего не начинает
приниматься в леджер, пока клиент явно не подтвердит биндинг (тот же гейт
согласия, что у REST/SQL/др. источников). «Полегче покопаться» — это про
УДОБСТВО обнаружения формы данных, не про снятие согласия.

Только ЛОКАЛЬНО: обходится папка, которую указал клиент (не весь диск,
не системные каталоги) — это выбор клиента, куда смотреть, не автоматическое
сканирование всей машины."""

from __future__ import annotations

import json
import os
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .integrations.autobind import infer_binding

#: расширения, которые умеем разбирать в строки -- CSV/TSV/JSON (уже
#: поддержаны FileConnector, delimiter sniffing сам отличит запятую/точку с
#: запятой/таб) + XLSX (минимальный stdlib-парсер ниже, без openpyxl/pandas --
#: платформа принципиально без внешних зависимостей в ядре)
DEFAULT_EXTENSIONS: Tuple[str, ...] = (".csv", ".tsv", ".json", ".xlsx")

_XLSX_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _own_data_dir() -> Optional[Path]:
    """Собственный каталог данных платформы (``data/`` -- секреты TOTP,
    реестр пользователей, леджеры), если его получится определить. Обход
    не должен спускаться туда: иначе платформа могла бы "предложить"
    смаппить свой же totp_secret/users.ndjson как обычный бизнес-файл."""
    try:
        from . import config
        return config.data_dir().resolve()
    except Exception:
        return None


def discover_files(root: str, extensions: Tuple[str, ...] = DEFAULT_EXTENSIONS,
                   max_files: Optional[int] = None) -> List[str]:
    """Обойти дерево папок от ``root``, честно пропуская недоступные пути
    (permission denied и т.п. — не падаем на одном плохом каталоге). Пустой
    список, если ``root`` не существует — не выдумываем файлы.

    Никогда не спускается в собственный каталог данных платформы (см.
    ``_own_data_dir``) — ни как сам ``root``, ни как вложенная папка при
    обходе более широкого дерева."""
    root_path = Path(root)
    if not root_path.exists() or not root_path.is_dir():
        return []
    own_dir = _own_data_dir()
    resolved_root = root_path.resolve()
    if own_dir is not None and (resolved_root == own_dir or own_dir in resolved_root.parents):
        return []   # клиент указал прямо на служебный каталог платформы -- честно ничего не обходим

    found: List[str] = []
    exts = {e.lower() for e in extensions}
    for dirpath, dirnames, filenames in os.walk(str(root_path), onerror=lambda e: None):
        if own_dir is not None:
            dirnames[:] = [d for d in dirnames if (Path(dirpath) / d).resolve() != own_dir]
        for fn in filenames:
            if Path(fn).suffix.lower() in exts:
                found.append(str(Path(dirpath) / fn))
                if max_files and len(found) >= max_files:
                    return found
    return found


def _col_index(cell_ref: str) -> int:
    """"A1" -> 0, "B1" -> 1, "AA1" -> 26, ..."""
    letters = re.match(r"[A-Za-z]+", cell_ref)
    if not letters:
        return 0
    idx = 0
    for ch in letters.group().upper():
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


#: защита от испорченного/zip-бомбового XLSX -- у CSV/JSON уже есть похожий
#: лимит (``file_transport(max_bytes=...)``), у бинарного XLSX его не было
#: вовсе: zipfile.read() распаковывает запись ЦЕЛИКОМ в память без проверки
#: заявленного несжатого размера
_MAX_XLSX_ENTRY_BYTES = 200_000_000


def _parse_xlsx(path: str) -> List[Dict[str, Any]]:
    """Минимальный разбор XLSX (zip + XML, оба stdlib) -- только ПЕРВЫЙ лист,
    плоская таблица (первая строка -- заголовки). Честная граница: не формулы
    (берётся только кэшированное значение ``v``), не объединённые ячейки, не
    несколько листов -- для сотен разрозненных файлов-выгрузок этого
    достаточно, это не замена полноценному Excel-движку."""
    with zipfile.ZipFile(path) as z:
        names = z.namelist()

        def _safe_read(name: str) -> bytes:
            info = z.getinfo(name)
            if info.file_size > _MAX_XLSX_ENTRY_BYTES:
                raise ValueError(f"'{name}' в {path} слишком велик после распаковки "
                                 f"({info.file_size} байт) -- похоже на повреждённый "
                                 "файл или zip-бомбу, честно отказываюсь разбирать")
            return z.read(name)

        shared: List[str] = []
        if "xl/sharedStrings.xml" in names:
            root_el = ET.fromstring(_safe_read("xl/sharedStrings.xml"))
            for si in root_el.findall(f"{_XLSX_NS}si"):
                shared.append("".join(t.text or "" for t in si.iter(f"{_XLSX_NS}t")))
        sheets = sorted(n for n in names
                        if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
        if not sheets:
            return []
        root_el = ET.fromstring(_safe_read(sheets[0]))

        rows_out: List[Dict[str, Any]] = []
        header: Optional[List[str]] = None
        for row in root_el.iter(f"{_XLSX_NS}row"):
            cells: Dict[int, str] = {}
            for i, c in enumerate(row.findall(f"{_XLSX_NS}c")):
                ref = c.get("r", "")
                col = _col_index(ref) if ref else i
                v = c.find(f"{_XLSX_NS}v")
                text = v.text if v is not None and v.text is not None else ""
                if c.get("t") == "s" and text:
                    si = int(text)
                    text = shared[si] if 0 <= si < len(shared) else ""
                cells[col] = text
            if not cells:
                continue
            if header is None:
                width = max(cells.keys()) + 1
                header = [cells.get(i, "") or f"col{i}" for i in range(width)]
                continue
            rows_out.append({header[i]: cells.get(i, "") for i in range(len(header))})
        return rows_out


def read_file_rows(path: str) -> List[Dict[str, Any]]:
    """Разобрать один файл в список строк (dict per row). CSV/JSON -- через уже
    существующий ``FileConnector`` (см. iki/integrations/base.py); XLSX --
    ``_parse_xlsx`` выше. Неизвестное расширение -- честный ``ValueError``,
    не молчаливый пустой список (иначе не отличить "файл пуст" от "не умеем
    читать этот тип")."""
    suffix = Path(path).suffix.lower()
    if suffix == ".xlsx":
        return _parse_xlsx(path)
    if suffix in (".csv", ".tsv", ".json"):
        from .integrations.base import FileConnector
        from .integrations.schema import ConsentScope, IntegrationBinding
        from .integrations.transports import file_transport
        binding = IntegrationBinding(
            client_id="_scan", platform_key="local_file", credentials_ref="",
            consent=ConsentScope(client_id="_scan", purpose="scan"), endpoint=path)
        return FileConnector().pull(binding, file_transport())
    raise ValueError(f"неподдерживаемый тип файла: {suffix}")


def propose_bindings(root: str, client_id: str, purpose: str, *,
                     extensions: Tuple[str, ...] = DEFAULT_EXTENSIONS,
                     max_files: Optional[int] = None,
                     lawful_basis: str = "contract") -> List[Dict[str, Any]]:
    """Обойти папку и предложить биндинг на каждый разобранный файл. НИЧЕГО не
    записывает и не даёт согласия — только предложения (``binding.consent.
    granted`` всегда False, см. ``infer_binding``), клиент подтверждает сам.

    Один файл — один плохой результат (не распарсился) НЕ останавливает обход
    остальных, честно попадает в вывод как ``error``, а не проглатывается."""
    proposals: List[Dict[str, Any]] = []
    for path in discover_files(root, extensions=extensions, max_files=max_files):
        try:
            rows = read_file_rows(path)
        except Exception as e:
            proposals.append({"path": path, "error": str(e), "rows_sampled": 0})
            continue
        if not rows:
            proposals.append({"path": path, "rows_sampled": 0,
                              "note": "файл пуст или не удалось разобрать ни одной строки"})
            continue
        # platform_key = "custom_file" -- уже существующий каталожный тип
        # (см. integrations/directory.py), не отдельный выдуманный ключ:
        # предложенный биндинг подключается через тот же POST /api/sources,
        # что и любой другой файловый источник, и синкается тем же FileConnector
        result = infer_binding(rows, client_id=client_id, platform_key="custom_file",
                               purpose=purpose, lawful_basis=lawful_basis)
        result["path"] = path
        result["rows_sampled"] = len(rows)
        proposals.append(result)
    return proposals


__all__ = ["discover_files", "read_file_rows", "propose_bindings", "DEFAULT_EXTENSIONS"]
