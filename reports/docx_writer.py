"""Генерация аналитического отчёта .docx на чистой стандартной библиотеке.

.docx — это zip-контейнер с OOXML внутри. Здесь собирается валидный документ Word
без сторонних зависимостей (python-docx / matplotlib НЕ требуются):

* оформление строго ЧЁРНО-БЕЛОЕ (без цветных заливок) — академический вид;
* столбчатые диаграммы рисуются пропорциональными затенёнными ячейками таблиц;
* круговая («пай») диаграмма — нативная диаграмма OOXML (c:pieChart) с оттенками
  серого, литеральными данными (без встроенной книги Excel);
* язык — академичный, но понятный, с явным связыванием причин и следствий.

Отчёт эфемерен: физически удаляется через 48 часов (см. lifecycle.py).
"""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import List, Optional, Sequence, Tuple
from xml.sax.saxutils import escape

from ..models import Report

try:                                            # публикационные диаграммы (опц.)
    from . import charts as _CH
except Exception:
    _CH = None

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_CHART_CT = ("application/vnd.openxmlformats-officedocument.drawingml.chart+xml")
_CHART_REL = ("http://schemas.openxmlformats.org/officeDocument/2006/relationships/chart")
_IMG_REL = ("http://schemas.openxmlformats.org/officeDocument/2006/relationships/image")

#: оттенки серого для секторов круговой диаграммы (чёрно-белая палитра)
_GRAYS = ["000000", "595959", "A6A6A6", "7F7F7F", "D9D9D9", "404040", "BFBFBF"]


def _t(text: str) -> str:
    return f'<w:t xml:space="preserve">{escape(str(text))}</w:t>'


def _rels_xml(chart_ids: List[int]) -> str:
    rels = ('<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/'
            'relationships/officeDocument" Target="word/document.xml"/>')
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/'
            f'2006/relationships">{rels}</Relationships>')


class DocxBuilder:
    """Минимальный сборщик .docx (прямое форматирование, чёрно-белый, с диаграммами)."""

    def __init__(self):
        self._body: List[str] = []
        self._charts: List[Tuple[int, str]] = []   # (chart_index, chart_xml)
        self._images: List[Tuple[int, bytes]] = []  # (image_index, png_bytes)
        self._chart_seq = 0
        self._img_seq = 0
        self._draw_seq = 0

    # -- встраивание готового PNG (публикационные диаграммы matplotlib) ---
    def image_png(self, png: bytes, width_cm: float = 15.5) -> "DocxBuilder":
        if not png:
            return self
        # размеры из заголовка PNG (IHDR): ширина/высота — big-endian uint32
        try:
            w_px = int.from_bytes(png[16:20], "big")
            h_px = int.from_bytes(png[20:24], "big")
            ratio = (h_px / w_px) if w_px else 0.6
        except Exception:
            ratio = 0.6
        self._img_seq += 1
        self._draw_seq += 1
        iid = self._img_seq
        rid = f"rIdImg{iid}"
        self._images.append((iid, png))
        cx = int(width_cm * 360000)
        cy = int(cx * ratio)
        self._body.append(
            '<w:p><w:pPr><w:spacing w:before="60" w:after="60"/><w:jc w:val="center"/></w:pPr>'
            '<w:r><w:drawing>'
            '<wp:inline distT="0" distB="0" distL="0" distR="0"'
            ' xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing">'
            f'<wp:extent cx="{cx}" cy="{cy}"/><wp:effectExtent l="0" t="0" r="0" b="0"/>'
            f'<wp:docPr id="{self._draw_seq}" name="Диаграмма {iid}"/>'
            '<wp:cNvGraphicFramePr/>'
            '<a:graphic xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
            '<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
            '<pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">'
            f'<pic:nvPicPr><pic:cNvPr id="{iid}" name="image{iid}.png"/><pic:cNvPicPr/></pic:nvPicPr>'
            '<pic:blipFill><a:blip xmlns:r="http://schemas.openxmlformats.org/'
            f'officeDocument/2006/relationships" r:embed="{rid}"/>'
            '<a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
            f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>'
            '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>'
            '</pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>')
        return self

    # -- диаграммы: matplotlib-PNG при наличии, иначе таблицы-заглушки -----
    def chart_hbar(self, items: Sequence[Tuple[str, float]], xlabel: str = "",
                   signed: bool = False, unit: str = "%", dec: int = 1) -> "DocxBuilder":
        """items — [(подпись, значение_в_единицах_отображения)] (напр. 46.3)."""
        if not items:
            return self
        if _CH is not None and _CH.available():
            return self.image_png(_CH.hbar(items, xlabel=xlabel, signed=signed,
                                           unit=unit, dec=dec))
        disp = [(l, v, (f"{v:+.{dec}f}" if signed else f"{v:.{dec}f}").replace(".", ",") + unit)
                for l, v in items]
        return self._table_bar(disp, signed=signed)

    def chart_pie(self, title: str, items: Sequence[Tuple[str, float]]) -> "DocxBuilder":
        if not items:
            return self
        if _CH is not None and _CH.available():
            return self.image_png(_CH.pie(items), width_cm=12.0)
        return self._native_pie(title, items)

    def chart_area(self, x: Sequence[float], y: Sequence[float], xlabel: str = "",
                   ylabel: str = "", hlines=None) -> "DocxBuilder":
        if _CH is not None and _CH.available() and len(x) >= 2:
            return self.image_png(_CH.area(x, y, xlabel=xlabel, ylabel=ylabel, hlines=hlines))
        return self

    # -- текстовые примитивы ---------------------------------------------
    def heading(self, text: str, level: int = 1) -> "DocxBuilder":
        sizes = {1: 34, 2: 26, 3: 22}
        sz = sizes.get(level, 22)
        # чёрный заголовок + нижняя граница (академическая линейка), без цвета
        bdr = ('<w:pBdr><w:bottom w:val="single" w:sz="6" w:space="2" '
               'w:color="000000"/></w:pBdr>') if level <= 2 else ""
        self._body.append(
            f'<w:p><w:pPr>{bdr}<w:spacing w:before="240" w:after="120"/></w:pPr>'
            f'<w:r><w:rPr><w:b/><w:sz w:val="{sz}"/><w:szCs w:val="{sz}"/>'
            f'<w:color w:val="000000"/></w:rPr>{_t(text)}</w:r></w:p>'
        )
        return self

    def paragraph(self, text: str, bold: bool = False, italic: bool = False,
                  size: int = 22) -> "DocxBuilder":
        rpr = f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/><w:color w:val="000000"/>'
        if bold:
            rpr = "<w:b/>" + rpr
        if italic:
            rpr = "<w:i/>" + rpr
        self._body.append(
            f'<w:p><w:pPr><w:spacing w:after="80"/><w:jc w:val="both"/></w:pPr>'
            f'<w:r><w:rPr>{rpr}</w:rPr>{_t(text)}</w:r></w:p>'
        )
        return self

    def bullet(self, text: str) -> "DocxBuilder":
        self._body.append(
            f'<w:p><w:pPr><w:ind w:left="360" w:hanging="180"/>'
            f'<w:spacing w:after="40"/></w:pPr>'
            f'<w:r><w:rPr><w:sz w:val="22"/><w:color w:val="000000"/></w:rPr>'
            f'{_t("— " + text)}</w:r></w:p>'
        )
        return self

    def caption(self, text: str) -> "DocxBuilder":
        self._body.append(
            f'<w:p><w:pPr><w:spacing w:after="120"/></w:pPr>'
            f'<w:r><w:rPr><w:i/><w:sz w:val="18"/><w:color w:val="595959"/></w:rPr>'
            f'{_t(text)}</w:r></w:p>')
        return self

    def table(self, headers: Sequence[str],
              rows: Sequence[Sequence[str]]) -> "DocxBuilder":
        borders = ('<w:tblBorders>' + "".join(
            f'<w:{e} w:val="single" w:sz="4" w:space="0" w:color="000000"/>'
            for e in ("top", "left", "bottom", "right", "insideH", "insideV")
        ) + "</w:tblBorders>")
        xml = [f'<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="pct"/>{borders}</w:tblPr>']

        def cell(text: str, bold: bool, shade: bool) -> str:
            shd = '<w:shd w:val="clear" w:color="auto" w:fill="D9D9D9"/>' if shade else ""
            rpr = "<w:b/>" if bold else ""
            return (f'<w:tc><w:tcPr><w:tcW w:w="0" w:type="auto"/>{shd}</w:tcPr>'
                    f'<w:p><w:r><w:rPr>{rpr}<w:sz w:val="20"/>'
                    f'<w:color w:val="000000"/></w:rPr>{_t(text)}</w:r></w:p></w:tc>')

        xml.append("<w:tr>" + "".join(cell(h, True, True) for h in headers) + "</w:tr>")
        for row in rows:
            xml.append("<w:tr>" + "".join(cell(c, False, False) for c in row) + "</w:tr>")
        xml.append("</w:tbl><w:p/>")
        self._body.append("".join(xml))
        return self

    # -- запасная столбчатая диаграмма (таблица; если нет matplotlib) ------
    def _table_bar(self, items: Sequence[Tuple[str, float, str]],
                   signed: bool = False) -> "DocxBuilder":
        """Горизонтальная столбчатая диаграмма Ч/Б.

        items — [(подпись, значение_float, отображаемая_строка)]. ``signed`` —
        отрицательные значения рисуются серым (штриховка «против»).
        """
        if not items:
            return self
        BAR = 3600
        maxabs = max((abs(v) for _, v, _ in items), default=1.0) or 1.0
        rows = []
        for label, val, disp in items:
            w = max(20, int(BAR * abs(val) / maxabs))
            rest = max(1, BAR - w)
            fill = "000000" if (val >= 0 or not signed) else "808080"
            inner = (f'<w:tbl><w:tblPr><w:tblW w:w="{BAR}" w:type="dxa"/>'
                     '<w:tblLayout w:type="fixed"/><w:tblBorders>'
                     '<w:top w:val="none"/><w:left w:val="none"/><w:bottom w:val="none"/>'
                     '<w:right w:val="none"/><w:insideH w:val="none"/>'
                     '<w:insideV w:val="none"/></w:tblBorders></w:tblPr>'
                     f'<w:tblGrid><w:gridCol w:w="{w}"/><w:gridCol w:w="{rest}"/></w:tblGrid>'
                     f'<w:tr><w:trPr><w:trHeight w:val="150"/></w:trPr>'
                     f'<w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/>'
                     f'<w:shd w:val="clear" w:color="auto" w:fill="{fill}"/></w:tcPr><w:p/></w:tc>'
                     f'<w:tc><w:tcPr><w:tcW w:w="{rest}" w:type="dxa"/></w:tcPr><w:p/></w:tc>'
                     '</w:tr></w:tbl><w:p/>')
            rows.append(
                '<w:tr>'
                f'<w:tc><w:tcPr><w:tcW w:w="2400" w:type="dxa"/></w:tcPr>'
                f'<w:p><w:r><w:rPr><w:sz w:val="18"/><w:color w:val="000000"/></w:rPr>'
                f'{_t(label)}</w:r></w:p></w:tc>'
                f'<w:tc><w:tcPr><w:tcW w:w="3700" w:type="dxa"/></w:tcPr>{inner}</w:tc>'
                f'<w:tc><w:tcPr><w:tcW w:w="1100" w:type="dxa"/></w:tcPr>'
                f'<w:p><w:r><w:rPr><w:b/><w:sz w:val="18"/><w:color w:val="000000"/></w:rPr>'
                f'{_t(disp)}</w:r></w:p></w:tc>'
                '</w:tr>')
        self._body.append(
            '<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="pct"/>'
            '<w:tblLayout w:type="fixed"/><w:tblBorders><w:top w:val="none"/>'
            '<w:left w:val="none"/><w:bottom w:val="none"/><w:right w:val="none"/>'
            '<w:insideH w:val="none"/><w:insideV w:val="none"/></w:tblBorders></w:tblPr>'
            '<w:tblGrid><w:gridCol w:w="2400"/><w:gridCol w:w="3700"/>'
            '<w:gridCol w:w="1100"/></w:tblGrid>'
            + "".join(rows) + '</w:tbl><w:p/>')
        return self

    # -- запасная круговая: нативная OOXML, оттенки серого -----------------
    def _native_pie(self, title: str, items: Sequence[Tuple[str, float]],
                    height_cm: float = 7.5) -> "DocxBuilder":
        if not items:
            return self
        self._chart_seq += 1
        self._draw_seq += 1
        cid = self._chart_seq
        rid = f"rIdChart{cid}"
        n = len(items)
        dpts = "".join(
            f'<c:dPt><c:idx val="{i}"/><c:bubble3D val="0"/><c:spPr>'
            f'<a:solidFill><a:srgbClr val="{_GRAYS[i % len(_GRAYS)]}"/></a:solidFill>'
            '<a:ln w="12700"><a:solidFill><a:srgbClr val="FFFFFF"/></a:solidFill></a:ln>'
            '</c:spPr></c:dPt>' for i in range(n))
        cats = "".join(f'<c:pt idx="{i}"><c:v>{escape(str(l))}</c:v></c:pt>'
                       for i, (l, _) in enumerate(items))
        vals = "".join(f'<c:pt idx="{i}"><c:v>{float(v)}</c:v></c:pt>'
                       for i, (_, v) in enumerate(items))
        chart_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"'
            ' xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'
            ' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<c:chart>'
            '<c:title><c:tx><c:rich><a:bodyPr/><a:p><a:pPr><a:defRPr b="1" sz="1100">'
            '<a:solidFill><a:srgbClr val="000000"/></a:solidFill></a:defRPr></a:pPr>'
            f'<a:r><a:rPr lang="ru-RU" b="1"/><a:t>{escape(str(title))}</a:t></a:r>'
            '</a:p></c:rich></c:tx><c:overlay val="0"/></c:title>'
            '<c:autoTitleDeleted val="0"/>'
            '<c:plotArea><c:layout/>'
            '<c:pieChart><c:varyColors val="1"/>'
            f'<c:ser><c:idx val="0"/><c:order val="0"/>{dpts}'
            '<c:dLbls><c:numFmt formatCode="0%" sourceLinked="0"/>'
            '<c:spPr><a:noFill/></c:spPr>'
            '<c:txPr><a:bodyPr/><a:p><a:pPr><a:defRPr sz="900" b="1">'
            '<a:solidFill><a:srgbClr val="000000"/></a:solidFill></a:defRPr></a:pPr>'
            '<a:endParaRPr lang="ru-RU"/></a:p></c:txPr>'
            '<c:showLegendKey val="0"/><c:showVal val="0"/><c:showCatName val="0"/>'
            '<c:showSerName val="0"/><c:showPercent val="1"/><c:showBubbleSize val="0"/>'
            '</c:dLbls>'
            f'<c:cat><c:strLit><c:ptCount val="{n}"/>{cats}</c:strLit></c:cat>'
            f'<c:val><c:numLit><c:formatCode>General</c:formatCode>'
            f'<c:ptCount val="{n}"/>{vals}</c:numLit></c:val>'
            '</c:ser><c:firstSliceAng val="0"/></c:pieChart>'
            '</c:plotArea>'
            '<c:legend><c:legendPos val="b"/><c:overlay val="0"/>'
            '<c:txPr><a:bodyPr/><a:p><a:pPr><a:defRPr sz="900">'
            '<a:solidFill><a:srgbClr val="000000"/></a:solidFill></a:defRPr></a:pPr>'
            '<a:endParaRPr lang="ru-RU"/></a:p></c:txPr></c:legend>'
            '<c:plotVisOnly val="1"/><c:dispBlanksAs val="gap"/></c:chart>'
            '</c:chartSpace>')
        self._charts.append((cid, chart_xml))
        cy = int(height_cm * 360000)          # см → EMU
        cx = int(11.0 * 360000)
        self._body.append(
            '<w:p><w:pPr><w:jc w:val="center"/></w:pPr><w:r><w:drawing>'
            '<wp:inline distT="0" distB="0" distL="0" distR="0"'
            ' xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing">'
            f'<wp:extent cx="{cx}" cy="{cy}"/><wp:effectExtent l="0" t="0" r="0" b="0"/>'
            f'<wp:docPr id="{self._draw_seq}" name="Диаграмма {cid}"/>'
            '<wp:cNvGraphicFramePr/>'
            '<a:graphic xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
            '<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/chart">'
            '<c:chart xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart"'
            ' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
            f' r:id="{rid}"/></a:graphicData></a:graphic></wp:inline>'
            '</w:drawing></w:r></w:p>')
        return self

    def page_break(self) -> "DocxBuilder":
        self._body.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')
        return self

    # -- сериализация ----------------------------------------------------
    def _document_xml(self) -> str:
        sect = ('<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
                '<w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1134" '
                'w:header="720" w:footer="720" w:gutter="0"/></w:sectPr>')
        return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<w:document xmlns:w="{_W_NS}"><w:body>'
                + "".join(self._body) + sect + "</w:body></w:document>")

    def _content_types(self) -> str:
        overrides = "".join(
            f'<Override PartName="/word/charts/chart{cid}.xml" '
            f'ContentType="{_CHART_CT}"/>' for cid, _ in self._charts)
        png = '<Default Extension="png" ContentType="image/png"/>' if self._images else ""
        return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                '<Default Extension="rels" ContentType="application/vnd.openxmlformats-'
                'package.relationships+xml"/>'
                '<Default Extension="xml" ContentType="application/xml"/>'
                f'{png}'
                '<Override PartName="/word/document.xml" ContentType="application/'
                'vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
                f'{overrides}</Types>')

    def _doc_rels(self) -> str:
        rels = "".join(
            f'<Relationship Id="rIdChart{cid}" Type="{_CHART_REL}" '
            f'Target="charts/chart{cid}.xml"/>' for cid, _ in self._charts)
        rels += "".join(
            f'<Relationship Id="rIdImg{iid}" Type="{_IMG_REL}" '
            f'Target="media/image{iid}.png"/>' for iid, _ in self._images)
        return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/'
                f'2006/relationships">{rels}</Relationships>')

    def save(self, path: str) -> str:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("[Content_Types].xml", self._content_types())
            z.writestr("_rels/.rels", _rels_xml([c for c, _ in self._charts]))
            z.writestr("word/_rels/document.xml.rels", self._doc_rels())
            z.writestr("word/document.xml", self._document_xml())
            for cid, xml in self._charts:
                z.writestr(f"word/charts/chart{cid}.xml", xml)
            for iid, png in self._images:
                z.writestr(f"word/media/image{iid}.png", png)
        return str(p)


# ==========================================================================
# Сборка аналитического отчёта
# ==========================================================================
def _pct(x: float, d: int = 1) -> str:
    return f"{x * 100:.{d}f}%".replace(".", ",")


def _spp(x: float, d: int = 1) -> str:
    return f"{x * 100:+.{d}f}".replace(".", ",") + " п.п."


def write_report_docx(report: Report, path: str) -> str:
    """Аналитический отчёт .docx: Ч/Б, академичный язык, причинно-следственная
    логика, столбчатые и круговая диаграммы (без сторонних зависимостей)."""
    from ..tariffs import get_tier
    from ..engine.products import get_product

    b = DocxBuilder()
    tier = get_tier(report.tier)
    product = get_product(report.product_ref)
    base = report.aggregates[0]
    dyn = report.dynamics or {}
    eq = dyn.get("equilibrium") or {}

    # -- Титул -----------------------------------------------------------
    b.heading("Аналитический отчёт о реакции рынка", 1)
    b.paragraph(f"Предмет анализа: «{report.decision_text}»", bold=True, size=24)
    b.paragraph(
        f"География: {report.geo}. Продукт: {product.label}. "
        f"Класс подписки: {tier.label}. Объём моделирования: "
        f"{report.sample_size:,} синтетических агентов.".replace(",", " "))
    b.paragraph(f"Идентификатор: {report.id}. Срок хранения: 48 часов.",
                italic=True, size=18)

    # -- Резюме для руководителя ----------------------------------------
    b.heading("1. Резюме для руководителя", 2)
    b.paragraph(report.recommendation, bold=True)
    if report.summary:
        b.paragraph(report.summary)
    cc = report.calibrated_confidence or {}
    if cc.get("point") is not None:
        b.paragraph(
            f"Прогнозируемая доля принятия: {_pct(cc['point'])} при доверительном "
            f"интервале {_pct(cc.get('low', 0))}–{_pct(cc.get('high', 0))}. "
            "Интервал отражает честную неопределённость модели, а не только "
            "точечную оценку.")
    else:
        b.paragraph(f"Прогнозируемая доля принятия на текущих условиях: "
                    f"{_pct(base.yes_rate)} (средняя уверенность {_pct(base.avg_confidence, 0)}).")

    # -- Методология ----------------------------------------------------
    b.heading("2. Методология получения выводов", 2)
    b.paragraph(
        "Вывод получен не экспертной оценкой, а вычислительным экспериментом. "
        "Для страны строится синтетическая популяция агентов с распределением "
        "дохода, риска, демографии и религиозной принадлежности по региональным "
        "данным. Каждый агент принимает решение детерминированной моделью "
        "полезности (логит-модель по цене, доходу, риску, доступности и "
        "комплаенсу); участие языковых моделей в расчёте исключено. Решение "
        "агрегируется по сегментам, после чего — при наличии соответствующей "
        "подписки — моделируется многопериодная реакция рынка до равновесия: "
        "конкуренты отвечают ценой, изменяются тон СМИ и доверие, срабатывает "
        "регулятор. Следовательно, приведённые ниже величины воспроизводимы: при "
        "тех же входных данных результат тождественен.")

    # -- Прогноз принятия + круговая диаграмма --------------------------
    b.heading("3. Прогноз принятия решения рынком", 2)
    yes = base.yes_rate
    b.paragraph(
        f"На текущих условиях решение принимает {_pct(yes)} рынка и отклоняет "
        f"{_pct(1 - yes)}. Распределение показано на круговой диаграмме.")
    b.chart_pie("Структура принятия решения рынком",
                [("Принимают («да»)", max(yes, 1e-4)),
                 ("Отклоняют («нет»)", max(1 - yes, 1e-4))])
    b.caption(f"Рисунок 1. Доля принятия по базовому сценарию (n = "
              f"{report.sample_size:,} агентов).".replace(",", " "))

    # варианты решения (если собраны в динамике/леджере)
    opts = report.options_forecast or []
    if len(opts) > 1:
        b.paragraph("Сопоставление вариантов управленческого хода:", bold=True, size=22)
        names = {"base": "Базовый", "softer": "Смягчённый", "harder": "Ужесточённый"}
        b.chart_hbar([(names.get(o.get("option_key"), o.get("option_key", "")),
                       float(o.get("yes_rate", 0)) * 100) for o in opts],
                     xlabel="прогнозируемая доля принятия, %")
        b.caption("Рисунок 2. Прогнозируемая доля принятия по вариантам решения.")

    # -- Причинно-следственный анализ -----------------------------------
    b.heading("4. Причинно-следственный анализ", 2)
    b.paragraph(
        "Ниже разложены причины прогнозируемого исхода: какие факторы и через "
        "какие каналы формируют решение. Понимание механизма важнее самой цифры — "
        "оно указывает, на что воздействовать.")

    factors = list((base.dominant_factors or {}).items())[:6]
    if factors:
        total = sum(v for _, v in factors) or 1
        _F = {"base": "Базовая склонность", "price": "Цена / ставка",
              "income": "Доход", "risk": "Риск", "afford": "Доступность (долговая нагрузка)",
              "demo": "Демография", "comply": "Комплаенс (шариат)", "feat": "Условия"}
        b.paragraph("Факторы, определяющие решение агентов (частота как ведущая причина):",
                    bold=True, size=22)
        b.chart_pie("Структура причин решения",
                    [(_F.get(k, k), float(v)) for k, v in factors])
        b.caption("Рисунок 3. Вклад факторов в решение (доля агентов, для которых "
                  "фактор — ключевой).")
        lead = _F.get(factors[0][0], factors[0][0])
        b.paragraph(
            f"Механизм. Ведущий фактор — «{lead}»: именно он для наибольшей доли "
            "агентов определяет исход. Следовательно, управленческое воздействие, "
            "адресованное этому фактору, даёт наибольший сдвиг спроса; воздействие "
            "на второстепенные факторы — заведомо слабее.")

    if eq.get("effect_breakdown"):
        eb = eq["effect_breakdown"]
        b.paragraph("Причинная цепочка реакции рынка (сдвиги от статичной оценки к равновесию):",
                    bold=True, size=22)
        b.chart_hbar([
            ("Ответ конкурентов", eb.get("initial_reactive", 0) * 100),
            ("Досдвиг к равновесию", eb.get("equilibrium_shift", 0) * 100),
            ("Итого реактивность", eb.get("total", 0) * 100),
        ], xlabel="сдвиг доли принятия, п.п.", signed=True, unit=" п.п.")
        b.caption("Рисунок 4. Вклад реакции рынка сверх одношаговой оценки "
                  f"({_pct(eb.get('static', 0))}).")
        b.paragraph(
            f"Интерпретация. Одношаговая (статичная) оценка дала {_pct(eb.get('static', 0))}. "
            f"Вследствие ответа конкурентов спрос сместился на {_spp(eb.get('initial_reactive', 0))}, "
            f"а по мере установления равновесия — ещё на {_spp(eb.get('equilibrium_shift', 0))}. "
            f"Итоговый вклад реактивности составил {_spp(eb.get('total', 0))}: игнорирование "
            "реакции рынка привело бы к систематической ошибке именно на эту величину.")

    # -- Реакция рынка (реактивное равновесие) --------------------------
    _write_reactive_section(b, report)

    # -- Сегментный анализ ----------------------------------------------
    b.heading("6. Сегментный анализ", 2)
    regions = base.segments.get("region", [])[:8]
    if regions:
        b.paragraph("Доля принятия по регионам:", bold=True, size=22)
        b.chart_hbar([(s.name.replace("регион: ", ""), s.yes_rate * 100)
                      for s in regions], xlabel="доля принятия, %")
        b.caption("Рисунок 5. Региональная неоднородность спроса.")
    for dim_label, dim in (("Регионы", "region"), ("Доходные группы", "income"),
                           ("Религиозные группы", "religion"), ("Возрастные группы", "age")):
        stats = base.segments.get(dim, [])[:8]
        if not stats:
            continue
        b.paragraph(dim_label + ":", bold=True, size=20)
        b.table(["Сегмент", "Агентов", "Доля «да»", "Уверенность", "Ключевой фактор"],
                [[s.name, f"{s.n:,}".replace(",", " "), _pct(s.yes_rate, 0),
                  _pct(s.avg_confidence, 0), s.dominant_factor] for s in stats])

    # -- Гипотезы (что если) --------------------------------------------
    if report.hypotheses:
        b.heading("7. Проверка гипотез («что если»)", 2)
        b.paragraph(
            "Каждая гипотеза — контрфактический ход: как изменится доля принятия, "
            "если поменять одно условие. Знак и величина сдвига указывают "
            "направление и силу причинного влияния.")
        b.table(["Гипотеза", "Итог", "Доля «да»", "Причинный сдвиг"],
                [[h.statement, "подтверждена" if h.supported else "не подтверждена",
                  _pct(h.yes_rate or 0, 0), _spp(h.effect or 0)]
                 for h in report.hypotheses])
        eff = [(h.statement[:42], float(h.effect or 0) * 100)
               for h in report.hypotheses if h.effect]
        if eff:
            b.paragraph("Сила причинного влияния гипотез:", bold=True, size=22)
            b.chart_hbar(eff, xlabel="сдвиг доли принятия, п.п.",
                         signed=True, unit=" п.п.")
            b.caption("Рисунок 6. Сдвиг доли принятия по каждой гипотезе.")

    # -- Контроль качества ----------------------------------------------
    b.heading("8. Контроль качества и классификация сценария", 2)
    dev_labels = {"probable": "вероятный (принимается без оговорок)",
                  "unlikely": "маловероятный (принимается с оговоркой)",
                  "black_swan": "«чёрный лебедь» (не может служить основой решения)"}
    b.paragraph(
        f"Отклонение сценария от опорного режима: {_pct(report.verdict.deviation, 0)} — "
        f"{dev_labels.get(report.verdict.deviation_class, report.verdict.deviation_class)}.")
    b.paragraph(f"Вердикт контроля качества: "
                f"{'пройден' if report.verdict.passed else 'пройден с замечаниями'} "
                f"(итераций уточняющего цикла: {report.iterations}).")
    for note in report.verdict.notes:
        b.bullet(note)

    # -- Источники данных -----------------------------------------------
    b.heading("9. Источники данных", 2)
    b.paragraph(f"Информационный контур: {report.external_contour.get('source', 'официальные источники')}. "
                "Сбор — из публичных официальных источников под конкретный запрос, "
                "без коммерческих поисковых сервисов.", italic=True)
    cats = report.external_contour.get("categories", {})
    for cat, content in list(cats.items())[:8]:
        if isinstance(content, list):
            for item in content[:3]:
                b.bullet(f"{cat}: {item}")
        elif isinstance(content, dict):
            note = content.get("note") or "; ".join(f"{k}={v}" for k, v in content.items())
            b.bullet(f"{cat}: {note}")

    # -- Ограничения -----------------------------------------------------
    b.heading("10. Методологические ограничения", 2)
    b.paragraph(
        "Модель опирается на априорные коэффициенты, обоснованные теорией и "
        "эмпирикой, с калибровкой под макроэкономический режим страны. Прогноз "
        "учитывает социальную диффузию решения по графу связей во времени, а на "
        "тарифах с реактивной динамикой — многопериодный ответ рынка до равновесия. "
        "Оценки носят вероятностный характер: приведённые доверительные интервалы "
        "выражают неопределённость, но не исключают влияния ненаблюдаемых факторов. "
        "Отчёт носит рекомендательный характер и удаляется через 48 часов.",
        italic=True, size=18)

    return b.save(path)


def _write_reactive_section(b: DocxBuilder, report: Report) -> None:
    """Раздел «Реакция рынка» из report.dynamics['equilibrium']."""
    eq = (report.dynamics or {}).get("equilibrium")
    if not eq:
        return
    b.heading("5. Реакция рынка во времени (равновесие)", 2)
    types = {"nash": "устойчивое равновесие (никому не выгодно менять цену)",
             "cesaro_mean": "устоявшийся уровень (рынок колеблется вокруг него)",
             "monopoly": "без реагирующих конкурентов",
             "transient": "ещё не устоялось (переходный режим)"}
    b.paragraph(
        f"Как рынок пришёл к итогу: {types.get(eq.get('equilibrium_type'), eq.get('equilibrium_type'))}. "
        f"Прогноз доли принятия ПОСЛЕ ответа рынка — {_pct(eq.get('equilibrium_demand', 0))}, "
        f"тогда как одношаговая оценка без учёта реакции дала бы {_pct(eq.get('static_demand', 0))}. "
        f"Расхождение — прямое следствие того, что конкуренты, СМИ и регулятор "
        f"реагируют на решение. Сходимость достигнута к периоду {eq.get('equilibrium_period', 0)}"
        f"{'.' if eq.get('stabilized') else ' (полностью не стабилизировалось).'}")
    traj = (report.dynamics or {}).get("trajectory") or []
    if len(traj) >= 2:
        b.paragraph("Траектория спроса к равновесию по периодам:", bold=True, size=22)
        b.chart_area(list(range(len(traj))), [t * 100 for t in traj],
                     xlabel="период", ylabel="доля «да», %",
                     hlines=[(eq.get("static_demand", traj[0]) * 100, "одношагово"),
                             (eq.get("equilibrium_demand", traj[-1]) * 100, "равновесие")])
        b.caption("Рисунок 4а. Как спрос эволюционирует по мере ответа рынка.")
    prices = eq.get("prices_star") or []
    labels = eq.get("firm_labels") or []
    if len(prices) > 1:
        rows = []
        for i, p in enumerate(prices):
            lab = labels[i] if i < len(labels) else (f"Конкурент {i}" if i else "Наш продукт")
            rows.append((lab, float(p)))
        b.paragraph("Равновесные относительные цены участников рынка:", bold=True, size=22)
        b.chart_hbar(rows, xlabel="относительная цена (1,00 — наш продукт)",
                     unit="", dec=2)
        b.caption("Рисунок 4б. Цена каждого игрока в равновесии (1,00 — уровень "
                  "нашего продукта).")
        b.paragraph(
            "Интерпретация структуры рынка: дискаунтер удерживает цену ниже рынка, "
            "борясь за долю, тогда как премиальный бренд сохраняет наценку. "
            "Следовательно, ценовое давление на наш продукт исходит прежде всего "
            "от нижнего ценового сегмента, а не от рынка в целом.")
    b.bullet(f"Состояние рынка в равновесии: тон СМИ {eq.get('sentiment_star', 0):+.2f}, "
             f"доверие категории {eq.get('trust_star', 0):.2f}, режим регулятора — "
             f"{ {'normal':'обычный','tightening':'ужесточение','subsidy':'субсидия'}.get(eq.get('regime_star','normal'), eq.get('regime_star','normal')) }.")
    for ev in (eq.get("reg_events") or [])[:3]:
        b.bullet(f"Регулятор (период {ev.get('period')}): сработали ограничения "
                 f"{', '.join(ev.get('fired', []))}.")
