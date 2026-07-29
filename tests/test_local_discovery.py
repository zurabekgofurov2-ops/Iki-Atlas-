# -*- coding: utf-8 -*-
"""Обход локальных файлов клиента (iki/local_discovery.py) -> авто-предложение
биндингов через уже существующий iki.integrations.autobind.infer_binding.

Ключевой инвариант: обход только ПРЕДЛАГАЕТ (consent.granted всегда False) --
ничего не начинает приниматься в леджер сам по себе."""

from __future__ import annotations

import json
import zipfile
import xml.etree.ElementTree as ET

from iki.local_discovery import discover_files, propose_bindings, read_file_rows


# --------------------------------------------------------------- обход папок
def test_discover_files_finds_supported_extensions_recursively(tmp_path):
    (tmp_path / "a.csv").write_text("id,revenue\n1,100\n", encoding="utf-8")
    sub = tmp_path / "sub"
    sub.mkdir()
    (sub / "b.json").write_text("[]", encoding="utf-8")
    (sub / "ignore.txt").write_text("не наш формат", encoding="utf-8")
    found = discover_files(str(tmp_path))
    names = {p.split("\\")[-1].split("/")[-1] for p in found}
    assert names == {"a.csv", "b.json"}


def test_discover_files_honestly_empty_for_missing_root(tmp_path):
    assert discover_files(str(tmp_path / "does-not-exist")) == []


def test_discover_files_refuses_own_data_dir_as_root(tmp_path, monkeypatch):
    """Защита: если клиент (по ошибке или иначе) указал прямо на служебный
    каталог платформы (data/) -- обход честно ничего не находит, а не
    предлагает смаппить totp_secret/users.ndjson как обычный бизнес-файл."""
    monkeypatch.setenv("IKI_DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "totp_secret").write_text("секрет", encoding="utf-8")
    (tmp_path / "data" / "leak.csv").write_text("id\n1\n", encoding="utf-8")
    assert discover_files(str(tmp_path / "data")) == []


def test_discover_files_prunes_own_data_dir_when_nested_in_wider_root(tmp_path, monkeypatch):
    """Тот же случай, но клиент указал на РОДИТЕЛЬСКУЮ папку, внутри которой
    случайно оказался каталог платформы -- обход не должен спуститься туда."""
    monkeypatch.setenv("IKI_DATA_DIR", str(tmp_path / "atlas_install" / "data"))
    (tmp_path / "atlas_install" / "data").mkdir(parents=True)
    (tmp_path / "atlas_install" / "data" / "leak.csv").write_text("id\n1\n", encoding="utf-8")
    (tmp_path / "atlas_install" / "business.csv").write_text("id,revenue\n1,100\n", encoding="utf-8")
    found = discover_files(str(tmp_path / "atlas_install"))
    names = {p.split("\\")[-1].split("/")[-1] for p in found}
    assert names == {"business.csv"}   # business.csv нашли, leak.csv из data/ -- нет


def test_discover_files_respects_max_files(tmp_path):
    for i in range(5):
        (tmp_path / f"f{i}.csv").write_text("id\n1\n", encoding="utf-8")
    found = discover_files(str(tmp_path), max_files=2)
    assert len(found) == 2


# --------------------------------------------------------------- чтение строк
def test_read_file_rows_csv(tmp_path):
    p = tmp_path / "sales.csv"
    p.write_text("id,revenue,region\n1,1000,Tashkent\n2,2000,Samarkand\n", encoding="utf-8")
    rows = read_file_rows(str(p))
    assert rows == [{"id": "1", "revenue": "1000", "region": "Tashkent"},
                    {"id": "2", "revenue": "2000", "region": "Samarkand"}]


def test_read_file_rows_tsv(tmp_path):
    p = tmp_path / "sales.tsv"
    p.write_text("id\trevenue\tregion\n1\t1000\tTashkent\n", encoding="utf-8")
    rows = read_file_rows(str(p))
    assert rows == [{"id": "1", "revenue": "1000", "region": "Tashkent"}]


def test_discover_files_includes_tsv(tmp_path):
    (tmp_path / "r.tsv").write_text("id\n1\n", encoding="utf-8")
    found = discover_files(str(tmp_path))
    assert any(p.endswith("r.tsv") for p in found)


def test_read_file_rows_csv_semicolon_delimited(tmp_path):
    """РУ-локаль Excel по умолчанию сохраняет "CSV" через ';' (запятая --
    десятичный разделитель в этой локали) -- реальный формат для нашего
    целевого рынка (Узбекистан/СНГ), не гипотетический."""
    p = tmp_path / "sales_ru.csv"
    p.write_text("id;revenue;region\n1;1000;Ташкент\n2;2000;Самарканд\n", encoding="utf-8")
    rows = read_file_rows(str(p))
    assert rows == [{"id": "1", "revenue": "1000", "region": "Ташкент"},
                    {"id": "2", "revenue": "2000", "region": "Самарканд"}]


def test_read_file_rows_csv_quoted_field_with_embedded_delimiter(tmp_path):
    p = tmp_path / "sales.csv"
    p.write_text('id,revenue,region\n1,1000,"Tashkent, Uzbekistan"\n', encoding="utf-8")
    rows = read_file_rows(str(p))
    assert rows == [{"id": "1", "revenue": "1000", "region": "Tashkent, Uzbekistan"}]


def test_read_file_rows_json(tmp_path):
    p = tmp_path / "customers.json"
    p.write_text(json.dumps([{"id": "1", "email": "a@b.com"}]), encoding="utf-8")
    rows = read_file_rows(str(p))
    assert rows == [{"id": "1", "email": "a@b.com"}]


def test_read_file_rows_unsupported_extension_is_honest_error(tmp_path):
    p = tmp_path / "notes.txt"
    p.write_text("что-то", encoding="utf-8")
    try:
        read_file_rows(str(p))
        assert False, "должен был поднять ValueError"
    except ValueError as e:
        assert "неподдерживаемый" in str(e)


# ------------------------------------------------------------------- .xlsx
_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


def _make_xlsx(path, headers, rows):
    """Собрать минимальный настоящий .xlsx (zip+XML, только stdlib) -- без
    openpyxl/pandas, той же дисциплиной "без внешних зависимостей", что у
    остального ядра платформы."""
    shared = list(dict.fromkeys([*headers, *[str(c) for r in rows for c in r]]))
    idx = {s: i for i, s in enumerate(shared)}

    def col_letter(i):
        s = ""
        i += 1
        while i:
            i, rem = divmod(i - 1, 26)
            s = chr(65 + rem) + s
        return s

    def row_xml(values, row_num):
        cells = "".join(
            f'<c r="{col_letter(i)}{row_num}" t="s"><v>{idx[str(v)]}</v></c>'
            for i, v in enumerate(values))
        return f'<row r="{row_num}">{cells}</row>'

    all_rows = [headers] + [list(r) for r in rows]
    sheet_rows = "".join(row_xml(vals, n + 1) for n, vals in enumerate(all_rows))
    sheet_xml = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f'<worksheet xmlns="{_NS}"><sheetData>{sheet_rows}</sheetData></worksheet>')
    shared_xml = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                 f'<sst xmlns="{_NS}" count="{len(shared)}" uniqueCount="{len(shared)}">'
                 + "".join(f"<si><t>{s}</t></si>" for s in shared) + "</sst>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("xl/worksheets/sheet1.xml", sheet_xml)
        z.writestr("xl/sharedStrings.xml", shared_xml)


def test_read_file_rows_xlsx(tmp_path):
    p = tmp_path / "report.xlsx"
    _make_xlsx(p, ["id", "revenue", "region"],
              [["1", "1000", "Tashkent"], ["2", "2000", "Samarkand"]])
    rows = read_file_rows(str(p))
    assert rows == [{"id": "1", "revenue": "1000", "region": "Tashkent"},
                    {"id": "2", "revenue": "2000", "region": "Samarkand"}]


def test_parse_xlsx_refuses_oversized_entry_honestly(tmp_path, monkeypatch):
    """Защита от испорченного/zip-бомбового XLSX: заявленный несжатый размер
    записи сверх лимита -- честный ValueError, не попытка распаковать
    гигантский объём в память."""
    import iki.local_discovery as ld
    monkeypatch.setattr(ld, "_MAX_XLSX_ENTRY_BYTES", 10)   # игрушечный лимит для теста
    p = tmp_path / "report.xlsx"
    _make_xlsx(p, ["id", "revenue", "region"],
              [["1", "1000", "Tashkent"], ["2", "2000", "Samarkand"]])
    try:
        read_file_rows(str(p))
        assert False, "должен был поднять ValueError"
    except ValueError as e:
        assert "zip-бомбу" in str(e) or "повреждённый" in str(e)


def test_fileconnector_sync_path_also_reads_xlsx(tmp_path):
    """Не только прямой read_file_rows() -- обычный путь синхронизации
    интеграций (FileConnector, custom_file) обязан читать XLSX так же честно,
    иначе биндинг, предложенный обходом, сломался бы при следующей
    синхронизации (см. iki/integrations/base.py::FileConnector)."""
    from iki.integrations.base import FileConnector
    from iki.integrations.schema import ConsentScope, IntegrationBinding
    from iki.integrations.transports import file_transport

    p = tmp_path / "report.xlsx"
    _make_xlsx(p, ["id", "revenue"], [["1", "1000"]])
    binding = IntegrationBinding(client_id="c1", platform_key="custom_file",
                                credentials_ref="",
                                consent=ConsentScope(client_id="c1", purpose="test"),
                                endpoint=str(p))
    rows = FileConnector().pull(binding, file_transport())
    assert rows == [{"id": "1", "revenue": "1000"}]


def test_discover_files_includes_xlsx(tmp_path):
    _make_xlsx(tmp_path / "r.xlsx", ["id"], [["1"]])
    found = discover_files(str(tmp_path))
    assert any(p.endswith("r.xlsx") for p in found)


# --------------------------------------------------------- предложение биндингов
def test_propose_bindings_end_to_end_with_mixed_files(tmp_path):
    (tmp_path / "sales.csv").write_text(
        "customer_email,balance\na@b.com,1000\nc@d.com,2000\n", encoding="utf-8")
    _make_xlsx(tmp_path / "extra.xlsx", ["id", "balance"], [["1", "500"], ["2", "700"]])

    proposals = propose_bindings(str(tmp_path), client_id="c1", purpose="analysis")
    assert len(proposals) == 2
    for p in proposals:
        assert "error" not in p
        assert p["rows_sampled"] == 2
        # ключевой инвариант: обход только предлагает, согласие не выдано сам собой
        assert p["binding"].consent.granted is False


def test_propose_bindings_flags_pii_fields_honestly(tmp_path):
    (tmp_path / "customers.csv").write_text(
        "email,phone\na@b.com,123\nc@d.com,456\n", encoding="utf-8")
    proposals = propose_bindings(str(tmp_path), client_id="c1", purpose="analysis")
    mapped_fields = {m.source_field: m.is_pii for m in proposals[0]["binding"].field_map}
    assert mapped_fields.get("email") is True
    assert mapped_fields.get("phone") is True


def test_propose_bindings_reports_unparseable_file_without_stopping_others(tmp_path):
    (tmp_path / "bad.xlsx").write_bytes(b"not actually a zip file")
    (tmp_path / "good.csv").write_text("id,revenue\n1,100\n", encoding="utf-8")

    proposals = propose_bindings(str(tmp_path), client_id="c1", purpose="analysis")
    assert len(proposals) == 2
    by_ext = {p["path"].rsplit(".", 1)[-1]: p for p in proposals}
    assert "error" in by_ext["xlsx"]
    assert "error" not in by_ext["csv"]


def test_propose_bindings_empty_file_is_honest_not_an_error(tmp_path):
    (tmp_path / "empty.csv").write_text("", encoding="utf-8")
    proposals = propose_bindings(str(tmp_path), client_id="c1", purpose="analysis")
    assert proposals[0]["rows_sampled"] == 0
    assert "error" not in proposals[0]
    assert "note" in proposals[0]


def test_propose_bindings_drops_unrecognized_fields_by_default(tmp_path):
    """Приватность по умолчанию (то же поведение, что у infer_binding для любого
    другого источника): совсем незнакомые поля не мапятся молча во что попало."""
    (tmp_path / "weird.csv").write_text(
        "xyzzy_unknown_field,plugh\n1,2\n", encoding="utf-8")
    proposals = propose_bindings(str(tmp_path), client_id="c1", purpose="analysis")
    assert proposals[0]["binding"].field_map == []
    assert set(proposals[0]["dropped"]) == {"xyzzy_unknown_field", "plugh"}
