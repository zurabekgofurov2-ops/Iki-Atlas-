"""Тестовый стенд сети: детерминированные HTTP-ответы официальных доменов.

Это НЕ офлайн-база системы: боевой код всегда ищет данные с нуля в сети.
Стенд подменяет только транспорт (инъекция fetch_fn в NetworkSearchProvider),
имитируя живые ответы сайтов — чтобы тесты были быстрыми и воспроизводимыми.
"""

from datetime import date, timedelta

CB_DOMAINS = {"cbu.uz", "nationalbank.kz", "nbkr.kg", "cbar.az", "nbt.tj",
              "nbg.gov.ge"}


class FakeNet:
    def __init__(self, stale_domains=(), fail_domains=(), quiet_domains=(),
                 rate_text=True):
        self.stale = set(stale_domains)
        self.fail = set(fail_domains)
        self.quiet = set(quiet_domains)
        self.rate_text = rate_text  # печатать ли ставку/инфляцию у ЦБ

    def _domain(self, url):
        return url.split("//", 1)[1].split("/", 1)[0].replace("www.", "")

    def fetch(self, url, timeout=None):
        d = self._domain(url)
        if d in self.fail:
            raise OSError("нет ответа от " + d)
        if "arkhiv-kursov-valyut/json" in url:
            dt = date.today().strftime("%d.%m.%Y")
            return f'[{{"Ccy":"USD","Rate":"12650.55","Date":"{dt}"}}]'
        if "rates_all.xml" in url:
            return ("<rss><channel><item><title>USD</title>"
                    "<description>512.3</description></item></channel></rss>")
        if ("daily.xml" in url or "export_xml" in url
                or ("/currencies/" in url and url.endswith(".xml"))):
            return ('<Rates><Currency ISOCode="USD"><Value>87,45</Value>'
                    "</Currency></Rates>")
        if "monetarypolicy/currencies" in url:
            return ('[{"currencies":[{"code":"USD","rate":2.71,"quantity":1,'
                    '"date":"2026-07-04T00:00:00"}]}]')
        if d in self.quiet:
            return "<html><body>тишина</body></html>"
        if "/rss" in url or "/feed" in url:
            return self._rss(d)
        return self._home(d)

    def _rss(self, d):
        days = 900 if d in self.stale else 3
        pub = (date.today() - timedelta(days=days)).strftime(
            "%a, %d %b %Y 10:00:00 +0500")
        titles = (
            "Ключевая ставка и кредитование: обзор недели",
            "Инфляция и цены: аналитический отчёт",
            "Прогноз развития экономики на 2026–2027",
            "Госпрограммы поддержки и субсидии: сводка",
            "Население и занятость: статистический выпуск",
            "Банковский сектор: квартальный обзор",
            "Малый бизнес и торговля: исследование рынка",
            "Ставки, тарифы и цены: информационный бюллетень",
        )
        items = "".join(
            f"<item><title>{t} — {d}</title><pubDate>{pub}</pubDate></item>"
            for t in titles)
        return f"<rss><channel>{items}</channel></rss>"

    def _home(self, d):
        rate = ("Основная ставка: 13,5% годовых. Инфляция: 8,7%."
                if self.rate_text and d in CB_DOMAINS else "")
        return (f"<html><head><title>Официальный портал {d}</title></head>"
                f"<body><h1>Материалы и публикации {d}</h1><p>{rate}</p>"
                '<a href="/files/otchet.pdf">Аналитический отчёт о состоянии '
                "рынка</a>"
                '<a href="/files/prognoz.pdf">Прогноз социально-экономического '
                "развития</a>"
                '<a href="/files/data.xlsx">Статистический датасет '
                "показателей</a></body></html>")


def provider(**kw):
    """NetworkSearchProvider поверх стенда — для инъекции в цепочку/пайплайн."""
    from iki.intake.a4_search import NetworkSearchProvider
    return NetworkSearchProvider(fetch_fn=FakeNet(**kw).fetch)
