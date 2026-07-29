"""Выгрузка отчёта в .xlsx на чистой стандартной библиотеке.

.xlsx — такой же zip-контейнер с OOXML, как и .docx, поэтому книга собирается тем
же приёмом, что в `docx_writer.py`: ноль сторонних зависимостей (openpyxl/pandas НЕ
требуются). Строки пишутся инлайном (`t="inlineStr"`), поэтому таблица общих строк
не нужна.

Зачем это вообще: Word отвечает на вопрос «что решать», а Excel — на вопрос «покажи
цифры, я пересчитаю сам». В разобранных вакансиях аналитика Excel стоит отдельным
требованием во всех без исключения, и отчёт без выгрузки в него на практике
переписывают руками.

Числа выгружаются ЧИСЛАМИ, а не текстом: доли остаются долями с процентным
форматом ячейки. Иначе в получившейся книге ничего нельзя посчитать — а ради этого
её и открывают.

Лист выгружается только если в отчёте есть соответствующие данные: пустых вкладок
книга не содержит.
"""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any, List, Optional, Sequence
from xml.sax.saxutils import escape

from ..models import Report

# --------------------------------------------------------------------------- стили
# 0 — обычный, 1 — жирный заголовок, 2 — процент (0.0%), 3 — число (0.00)
_S_PLAIN, _S_HEAD, _S_PCT, _S_NUM = 0, 1, 2, 3

_STYLES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
<numFmts count="1"><numFmt numFmtId="164" formatCode="0.0%"/></numFmts>
<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>
<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>
<fills count="2"><fill><patternFill patternType="none"/></fill>
<fill><patternFill patternType="gray125"/></fill></fills>
<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="4">
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/>
<xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
<xf numFmtId="2" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
</cellXfs>
<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
</styleSheet>"""


class _Cell:
    """Ячейка: значение + стиль. Число остаётся числом, текст — текстом."""

    __slots__ = ("value", "style")

    def __init__(self, value: Any, style: int = _S_PLAIN) -> None:
        self.value = value
        self.style = style


def _head(*names: str) -> List[_Cell]:
    return [_Cell(n, _S_HEAD) for n in names]


def _pct(x: Optional[float]) -> _Cell:
    """Доля как ЧИСЛО с процентным форматом — чтобы её можно было пересчитать."""
    return _Cell("" if x is None else float(x), _S_PCT)


def _num(x: Optional[float]) -> _Cell:
    return _Cell("" if x is None else float(x), _S_NUM)


def _col_name(idx: int) -> str:
    """0 → A, 25 → Z, 26 → AA."""
    name = ""
    idx += 1
    while idx:
        idx, rem = divmod(idx - 1, 26)
        name = chr(65 + rem) + name
    return name


def _cell_xml(col: int, row: int, cell: _Cell) -> str:
    ref = f"{_col_name(col)}{row}"
    style = f' s="{cell.style}"' if cell.style else ""
    value = cell.value
    if value is None or value == "":
        return f'<c r="{ref}"{style}/>'
    if isinstance(value, bool):                  # bool раньше int — иначе True станет 1
        value = "да" if value else "нет"
    elif isinstance(value, (int, float)):
        return f'<c r="{ref}"{style}><v>{value}</v></c>'
    text = escape(str(value))
    return (f'<c r="{ref}"{style} t="inlineStr"><is><t xml:space="preserve">'
            f'{text}</t></is></c>')


def _sheet_xml(rows: Sequence[Sequence[_Cell]]) -> str:
    body = []
    for r, row in enumerate(rows, start=1):
        cells = "".join(_cell_xml(c, r, cell) for c, cell in enumerate(row))
        body.append(f'<row r="{r}">{cells}</row>')
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f'<sheetData>{"".join(body)}</sheetData></worksheet>')


class XlsxBook:
    """Накопитель листов; `save` собирает валидный .xlsx одним проходом."""

    #: Excel запрещает в имени листа : \\ / ? * [ ] и длину > 31
    _BAD = set(':\\/?*[]')

    def __init__(self) -> None:
        self._sheets: List[tuple[str, List[List[_Cell]]]] = []

    def add(self, title: str, rows: Sequence[Sequence[_Cell]]) -> "XlsxBook":
        """Добавить лист. Пустой (только заголовок или совсем ничего) пропускается."""
        if len(rows) <= 1:
            return self
        self._sheets.append((self._safe_title(title), [list(r) for r in rows]))
        return self

    def _safe_title(self, title: str) -> str:
        clean = "".join(ch for ch in title if ch not in self._BAD)[:31] or "Лист"
        existing = {t for t, _ in self._sheets}
        if clean not in existing:
            return clean
        for i in range(2, 100):                  # разводим совпадающие имена
            candidate = f"{clean[:28]}-{i}"
            if candidate not in existing:
                return candidate
        return clean[:29] + "-x"

    # ------------------------------------------------------------------ сборка
    def _content_types(self) -> str:
        sheets = "".join(
            f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType='
            '"application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            for i in range(1, len(self._sheets) + 1))
        return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Default Extension="rels" ContentType='
                '"application/vnd.openxmlformats-package.relationships+xml"/>'
                '<Default Extension="xml" ContentType="application/xml"/>'
                '<Override PartName="/xl/workbook.xml" ContentType='
                '"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                '<Override PartName="/xl/styles.xml" ContentType='
                '"application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
                f'{sheets}</Types>')

    def _workbook(self) -> str:
        sheets = "".join(
            f'<sheet name="{escape(title)}" sheetId="{i}" r:id="rId{i}"/>'
            for i, (title, _) in enumerate(self._sheets, start=1))
        return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                f'<sheets>{sheets}</sheets></workbook>')

    def _workbook_rels(self) -> str:
        n = len(self._sheets)
        rels = "".join(
            f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/'
            f'officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>'
            for i in range(1, n + 1))
        rels += (f'<Relationship Id="rId{n + 1}" Type="http://schemas.openxmlformats.org/'
                 'officeDocument/2006/relationships/styles" Target="styles.xml"/>')
        return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
                f'relationships">{rels}</Relationships>')

    def save(self, path: str | Path) -> str:
        if not self._sheets:                     # книга без листов невалидна
            self.add("Пусто", [_head("Данных нет"), [_Cell("")]])
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("[Content_Types].xml", self._content_types())
            z.writestr("_rels/.rels",
                       '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                       '<Relationships xmlns="http://schemas.openxmlformats.org/'
                       'package/2006/relationships"><Relationship Id="rId1" '
                       'Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                       'relationships/officeDocument" Target="xl/workbook.xml"/>'
                       '</Relationships>')
            z.writestr("xl/workbook.xml", self._workbook())
            z.writestr("xl/_rels/workbook.xml.rels", self._workbook_rels())
            z.writestr("xl/styles.xml", _STYLES_XML)
            for i, (_, rows) in enumerate(self._sheets, start=1):
                z.writestr(f"xl/worksheets/sheet{i}.xml", _sheet_xml(rows))
        return str(p)


# --------------------------------------------------------------------------- отчёт
def write_xlsx(report: Report, path: str | Path) -> str:
    """Собрать книгу по отчёту. Возвращает путь к файлу.

    Состав листов повторяет структуру отчёта, а не форму документа Word: здесь
    нужны данные для пересчёта, а не изложение."""
    book = XlsxBook()
    book.add("Сводка", _summary_rows(report))
    book.add("Агрегаты", _aggregate_rows(report))
    book.add("Сегменты", _segment_rows(report))
    book.add("Факторы", _factor_rows(report))
    book.add("Гипотезы", _hypothesis_rows(report))
    return book.save(path)


def _summary_rows(report: Report) -> List[List[_Cell]]:
    verdict = report.verdict
    rows = [_head("Показатель", "Значение"),
            [_Cell("Отчёт"), _Cell(report.id)],
            [_Cell("Страна"), _Cell(report.geo)],
            [_Cell("Тариф"), _Cell(report.tier)],
            [_Cell("Решение"), _Cell(report.decision_text)],
            [_Cell("Продукт"), _Cell(report.product_ref)],
            [_Cell("Рекомендация"), _Cell(report.recommendation)],
            [_Cell("Размер выборки"), _Cell(report.sample_size)],
            [_Cell("Итераций"), _Cell(report.iterations)]]
    if verdict is not None:
        rows += [[_Cell("Контроль качества пройден"), _Cell(bool(verdict.passed))],
                 [_Cell("Класс отклонения"), _Cell(verdict.deviation_class)],
                 [_Cell("Отклонение"), _num(verdict.deviation)]]
    return rows


def _aggregate_rows(report: Report) -> List[List[_Cell]]:
    rows = [_head("Срез", "Агентов", "Доля «да»", "Средняя уверенность")]
    for agg in report.aggregates or []:
        rows.append([_Cell(agg.label or "—"), _Cell(agg.n),
                     _pct(agg.yes_rate), _num(agg.avg_confidence)])
    return rows


def _segment_rows(report: Report) -> List[List[_Cell]]:
    rows = [_head("Срез", "Измерение", "Сегмент", "Агентов",
                  "Доля «да»", "Средняя уверенность", "Ключевой фактор")]
    for agg in report.aggregates or []:
        for dimension, stats in sorted((agg.segments or {}).items()):
            for st in stats:
                rows.append([_Cell(agg.label or "—"), _Cell(dimension), _Cell(st.name),
                             _Cell(st.n), _pct(st.yes_rate), _num(st.avg_confidence),
                             _Cell(st.dominant_factor)])
    return rows


def _factor_rows(report: Report) -> List[List[_Cell]]:
    rows = [_head("Срез", "Ключевой фактор", "Агентов")]
    for agg in report.aggregates or []:
        for factor, count in sorted((agg.dominant_factors or {}).items(),
                                    key=lambda kv: (-kv[1], kv[0])):
            rows.append([_Cell(agg.label or "—"), _Cell(factor), _Cell(count)])
    return rows


def _hypothesis_rows(report: Report) -> List[List[_Cell]]:
    rows = [_head("Гипотеза", "Подтверждена", "Доля «да»", "Эффект", "Обоснование")]
    for hyp in report.hypotheses or []:
        rows.append([_Cell(hyp.statement),
                     _Cell("—" if hyp.supported is None else bool(hyp.supported)),
                     _pct(hyp.yes_rate), _pct(hyp.effect),
                     _Cell(hyp.rationale or hyp.note)])
    return rows


__all__ = ["write_xlsx", "XlsxBook"]
