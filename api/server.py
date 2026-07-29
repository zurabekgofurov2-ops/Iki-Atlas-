"""HTTP API + отдача веб-UI на стандартной библиотеке (без сторонних зависимостей).

Эндпоинты:
  GET  /                       — веб-UI (одностраничное приложение)
  GET  /api/tiers              — тарифы
  GET  /api/products           — продукты
  GET  /api/geos               — страны (поддерживаемые/заблокированные)
  POST /api/analyze            — запуск цикла анализа → краткий результат + ссылки
  GET  /api/report/{id}        — полный JSON отчёта (пока не истёк TTL)
  GET  /api/report/{id}/docx   — скачать .docx
  GET  /api/report/{id}/html   — открыть .html-граф
  POST /api/purge              — физически удалить просроченные отчёты
  GET  /api/osint/providers    — каталог провайдеров разведки (за IKI_OSINT)
  POST /api/osint/scan         — разведать цель под мандатом → лиды + граф связей

Фоновый поток раз в час физически удаляет просроченные отчёты (ТЗ 8). Популяция
не затрагивается.
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional

from ..accounts import AccountError, AccountManager, GeoBlockedError
from ..engine.products import list_products
from ..geo import BLOCKED_COUNTRIES, SUPPORTED_COUNTRIES, UnknownGeographyError
from ..lifecycle import ReportStore
from ..models import Report
from ..pipeline import Pipeline
from ..tariffs import list_tiers
from ..verification import (PROVIDERS, VerificationError, VerificationService)

_WEB_DIR = Path(__file__).parent / "web"
#: потолок тела POST-запроса — защита от исчерпания памяти (гигантский
#: Content-Length) и от зависания на отрицательном/битом значении
_MAX_BODY = 8 * 1024 * 1024
# Максимальная выборка через веб-API: по умолчанию полный потолок (1,5 млн);
# на небольших хостинг-контейнерах ограничивается переменной IKI_DEMO_CAP
# (например, IKI_DEMO_CAP=100000 для контейнера с 1 ГБ памяти).
_DEMO_CAP = int(os.environ.get("IKI_DEMO_CAP", "1500000"))


def _execute_analysis(payload: Dict[str, Any], store: ReportStore,
                      trace: Optional[list] = None) -> tuple:
    """Выполнить анализ по данным запроса → (json-результат, http-код).

    Общее ядро для синхронного и фонового режимов /api/analyze;
    ``trace`` — живой список шагов (виден в /api/job/{id} как этап).
    """
    geo = payload.get("geo", "UZ")
    tier = payload.get("tier", "premium")
    # явный выбор продукта в форме (непустой) уважаем и не гейтим; пусто/нет =
    # «движок определит сам» → включается честный роутер ниже
    explicit_product = bool((payload.get("product") or "").strip())
    product = payload.get("product") or "consumer_credit"
    decision = (payload.get("decision") or "").strip()
    # Запрос пользователя главнее выпадашки формы: если текст явно про
    # другой продукт («открыть производство пива» при выбранном кредите),
    # продукт корректируется — иначе анализ считает не то, что спросили.
    product, product_corrected = resolve_product(decision, product)
    user_inputs = {}
    sample_size = payload.get("sample_size")
    # числовые поля из запроса разбираем защищённо: нечисловое значение раньше
    # летело ValueError ДО try ниже — синхронный запрос падал в 500, а в async
    # поток умирал и задача навсегда оставалась «running». Теперь — чистый 400.
    try:
        if payload.get("income"):
            user_inputs["income"] = int(payload["income"])
        if payload.get("price"):
            user_inputs["price"] = float(payload["price"])
        if sample_size:
            sample_size = min(int(sample_size), _DEMO_CAP)
    except (TypeError, ValueError):
        return {"error": "поля income / price / sample_size должны быть числами"}, 400

    from ..analyst.factory import get_analyst
    analyst = get_analyst(payload.get("analyst"))
    trace = trace if trace is not None else []
    # причинный анализ требует записанного прогноза (леджер) — включаем режим
    # решений автоматически, если запрошена причинность, но decision_mode не задан
    causal = payload.get("causal")
    decision_mode = payload.get("decision_mode")
    if causal and decision_mode is None:
        decision_mode = True

    # Честный роутер (главный фикс «титана»): если пользователь НЕ выбрал продукт
    # явно И вопрос ни за что не цепляется (нет распознанного продукта и нет
    # моделируемого решения) — это ОТКРЫТЫЙ вопрос, а не симуляция принятия
    # продукта. Раньше сюда молча подставлялся «потребкредит» и выдавался
    # уверенный, но не относящийся к делу отчёт (плюс вечная «рассрочка»). Теперь:
    # либо Claude даёт реальный разбор (при ключе), либо честный ответ «это вне
    # моего движка, вот что я умею». Явный выбор продукта в форме не трогаем.
    if not explicit_product:
        from ..reason import open_answer, route_question
        routing = route_question(decision, geo, explicit_product=False)
        if routing["route"] == "open":
            return open_answer(decision, geo, routing["pq"], routing["spec"],
                               analyst=analyst), 200
        # in-scope: продукт от резолвера (в т.ч. Claude при ключе) шире, чем
        # keyword-хинт. Офлайн spec.product = keyword-хинт или дефолт → значение
        # то же, поведение прежнее; с ключом Claude может распознать точнее.
        rp = routing.get("product")
        if rp and rp != product:
            product, product_corrected = rp, True

    try:
        report = Pipeline(analyst=analyst).run(
            geo=geo, tier=tier, product_ref=product, decision_text=decision,
            user_inputs=user_inputs, sample_size=sample_size, trace=trace,
            decision_mode=decision_mode,
            reactive=payload.get("reactive"),
            accuracy=payload.get("accuracy"),
            learning=payload.get("learning"),
            causal=causal,
            market_competitors=payload.get("n_competitors"),
        )
    except GeoBlockedError as e:
        return {"error": str(e), "blocked": True}, 403
    except (UnknownGeographyError, AccountError, KeyError) as e:
        return {"error": str(e)}, 400
    except Exception as e:  # фоновая задача не должна умирать молча
        return {"error": f"внутренняя ошибка анализа: {e}"}, 500

    store.render(report, trace)
    brief = report_brief(report, analyst.name)
    if product_corrected:
        brief["product_autocorrected"] = True
        brief["summary"] = (f"Продукт скорректирован по тексту запроса: "
                            f"«{product}». " + brief["summary"])
    return brief, 200


def resolve_product(decision_text: str, requested: str) -> tuple:
    """Продукт из текста запроса приоритетнее выбранного в форме.

    Фронтенд подставляет продукт по умолчанию (потребкредит); если пользователь
    спрашивает про пиво/ипотеку/депозит — анализ должен считать его продукт.
    Возвращает (ключ продукта, была ли коррекция).
    """
    from ..intake.a1_parse import parse_query
    hint = parse_query(decision_text).product_hint
    if hint and hint != requested:
        return hint, True
    return requested, False


def report_brief(report: Report, analyst_name: str) -> Dict[str, Any]:
    """Компактная сводка отчёта для API (без полной выгрузки всех сегментов)."""
    base = report.aggregates[0]
    final = report.aggregates[-1]

    def top_segments(dim: str, k: int = 6):
        return [
            {"name": s.name, "n": s.n, "yes_rate": s.yes_rate,
             "confidence": s.avg_confidence, "factor": s.dominant_factor}
            for s in base.segments.get(dim, [])[:k]
        ]

    brief = {
        "id": report.id,
        "analyst": analyst_name,
        "geo": report.geo,
        "tier": report.tier,
        "product": report.product_ref,
        "decision_text": report.decision_text,
        "sample_size": report.sample_size,
        "iterations": report.iterations,
        "recommendation": report.recommendation,
        "summary": report.summary,
        "base_yes_rate": base.yes_rate,
        "final_yes_rate": final.yes_rate,
        "avg_confidence": base.avg_confidence,
        "dominant_factors": dict(list(base.dominant_factors.items())[:6]),
        "segments": {
            "region": top_segments("region"),
            "income": top_segments("income"),
            "religion": top_segments("religion"),
            "age": top_segments("age"),
        },
        "hypotheses": [
            {"statement": h.statement, "supported": h.supported,
             "yes_rate": h.yes_rate, "effect": h.effect, "note": h.note}
            for h in report.hypotheses
        ],
        "verdict": {
            "passed": report.verdict.passed,
            "deviation": report.verdict.deviation,
            "deviation_class": report.verdict.deviation_class,
            "notes": report.verdict.notes,
        },
        "external_source": report.external_contour.get("source"),
        "n_materials": report.external_contour.get("materials_count"),
        "n_sources": report.external_contour.get("sources_count"),
        "calibration": report.calibration,
        "dynamics": report.dynamics,
        "docx_url": f"/api/report/{report.id}/docx",
        "html_url": f"/api/report/{report.id}/html",
    }
    # Компактный блок реактивного равновесия (если считалась реактивная динамика):
    # прогноз ПОСЛЕ ответа рынка, отдельно от одношаговой статики.
    eq = report.dynamics.get("equilibrium") if report.dynamics else None
    if eq:
        brief["reactive_market"] = {
            "equilibrium_type": eq.get("equilibrium_type"),
            "static_yes_rate": eq.get("static_demand"),
            "equilibrium_yes_rate": eq.get("equilibrium_demand"),
            "peak_yes_rate": eq.get("peak_demand"),
            "converged_at": eq.get("equilibrium_period"),
            "competitor_prices": eq.get("prices_star"),
            "firm_labels": eq.get("firm_labels"),
            "sentiment_star": eq.get("sentiment_star"),
            "trust_star": eq.get("trust_star"),
            "regime": eq.get("regime_star"),
            "stabilized": eq.get("stabilized"),
            "effect_breakdown": eq.get("effect_breakdown"),
        }
    # Ключи Decision Intelligence — только когда режим решений или методология
    # точности их заполнили (иначе выдача /api/analyze байт-в-байт прежняя).
    if report.decision_id or report.accuracy or report.calibrated_confidence:
        brief["calibrated_confidence"] = report.calibrated_confidence
        brief["accuracy"] = report.accuracy
        if report.decision_id:
            brief["decision_id"] = report.decision_id
            brief["forecast_id"] = report.forecast_id
            brief["monitoring"] = report.monitoring
            brief["options_forecast"] = report.options_forecast
            brief["decision_url"] = f"/api/decision/{report.decision_id}"
    return brief


def _console_log(msg: str) -> None:
    """Строка в консоль сервера — живой журнал работы платформы."""
    try:
        print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)
    except Exception:
        try:
            print(msg.encode("ascii", "replace").decode(), flush=True)
        except Exception:
            pass


class _LiveTrace(list):
    """Трасса шагов анализа, которая печатает каждый этап в консоль."""

    def append(self, item):
        try:
            _console_log(f"    этап: {item.get('step', '')}")
        except Exception:
            pass
        super().append(item)


class Handler(BaseHTTPRequestHandler):
    server_version = "Iki"     # не раскрываем версию/стек (меньше подсказок атакующему)
    sys_version = ""
    store: ReportStore = None  # проставляется в serve()
    accounts: AccountManager = None
    verifier: VerificationService = None
    access = None              # AccessControl; None/выключен = гейт не действует
    throttle = None            # LoginThrottle; защита входа от перебора
    users = None               # UserStore; учётки кабинета (см. api/users.py)
    audit = None               # AuditLog; бизнес-аудит кабинета (см. api/audit.py)
    license_daemon = None      # LicenseDaemon; проставляется в serve(), см. api/license.py

    def end_headers(self):
        """Заголовки безопасности на КАЖДЫЙ ответ (единая точка)."""
        from .access import DEFAULT_SECURITY_HEADERS
        for name, value in DEFAULT_SECURITY_HEADERS.items():
            self.send_header(name, value)
        if self._client_is_secure():          # HSTS только по HTTPS (за TLS-туннелем)
            self.send_header("Strict-Transport-Security",
                             "max-age=31536000; includeSubDomains")
        super().end_headers()
    # фоновые задачи анализа: {"id": {"status", "result", "code", "created"}}.
    # Асинхронный режим нужен хостингам: их прокси обрывают долгие запросы,
    # а короткие POST + опрос статуса раз в 2 секунды проходят всегда.
    jobs: Dict[str, Dict[str, Any]] = {}
    jobs_lock = threading.Lock()

    # -- утилиты ----------------------------------------------------------
    def _json(self, obj: Any, code: int = 200,
             extra_headers: Optional[Dict[str, str]] = None) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path: Path, content_type: str, download: bool = False) -> None:
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        # интерфейс обновляется вместе с сервером: браузер не должен
        # показывать устаревший бандл из кэша
        self.send_header("Cache-Control", "no-store")
        if download:
            self.send_header("Content-Disposition",
                             f'attachment; filename="{path.name}"')
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        line = str(args[0]) if args else ""
        if "/api/job/" in line:
            return  # браузер опрашивает статус каждые 2 с — не засоряем журнал
        parts = line.split()
        code = args[1] if len(args) > 1 else ""
        if len(parts) >= 2:
            _console_log(f"запрос: {parts[0]} {parts[1]} -> {code}")

    # -- GET --------------------------------------------------------------
    # -- контроль доступа -------------------------------------------------
    def _access_ok(self, path: str) -> bool:
        """Пропустить запрос: публичный путь, гейт выключен, или валидная сессия."""
        from .access import PUBLIC_PATHS
        if path in PUBLIC_PATHS or path.startswith("/static/login"):
            return True
        ac = self.access
        if ac is None or not ac.enabled:
            return True
        import time as _t
        return ac.authed(self.headers.get("Cookie"), _t.time())

    def _current_user(self):
        """Текущий вошедший (см. api/users.py) -- None, если сессия
        отсутствует или просрочена. Единственная сессия платформы: имя,
        привязанное к TOTP-входу, не отдельный "гостевой" токен без имени."""
        ac, users = self.access, self.users
        if ac is None or users is None:
            return None
        import time as _t
        uid = ac.session_user(self.headers.get("Cookie"), _t.time())
        return users.get(uid) if uid else None

    def _deny(self, path: str) -> None:
        """HTML-запросу — форма входа (302 → /login), API — 401 JSON."""
        if path.startswith("/api/"):
            return self._json({"error": "unauthorized", "login": "/login"}, 401)
        self.send_response(302)
        self.send_header("Location", "/login")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _client_is_secure(self) -> bool:
        """Пришёл ли запрос по HTTPS (напрямую или через TLS-прокси/туннель)."""
        xf = (self.headers.get("X-Forwarded-Proto") or "").lower()
        return xf == "https" or bool(getattr(self.server, "is_tls", False))

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if not self._access_ok(path):
            return self._deny(path)
        if path == "/login":
            from .access import login_page
            html = login_page(error=self.path.endswith("?e=1")).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            return self.wfile.write(html)
        if path == "/healthz":
            return self._json({"status": "ok"})
        if path in ("/", "/index.html", "/app", "/app.html", "/app_atlas.html"):
            # ЭТО ФОРК: пакета iki.metatron здесь физически нет (см. README
            # этого репозитория) -- терминал Метатрона не подключается по
            # определению, отдаём всегда бизнес-интерфейс Атласа. Канонический
            # iki-platform по-прежнему выбирает файл по IKI_METATRON.
            atlas_app = _WEB_DIR / "app_atlas.html"
            if atlas_app.exists():
                return self._file(atlas_app, "text/html; charset=utf-8")
            return self._file(_WEB_DIR / "index.html", "text/html; charset=utf-8")
        if path in ("/classic", "/classic.html"):
            # прежний служебный UI — оставлен как запасной
            return self._file(_WEB_DIR / "index.html", "text/html; charset=utf-8")
        if path == "/api/tiers":
            return self._json(list_tiers())
        if path == "/api/me":
            u = self._current_user()
            if u is None:
                return self._json({"error": "не авторизован"}, 401)
            return self._json(u.to_public_dict())
        if path == "/api/audit":
            # один уровень доступа для всех, кто прошёл вход (см. api/access.py) --
            # права администратора убраны, требуется только сама сессия
            u = self._current_user()
            if u is None:
                return self._json({"error": "не авторизован"}, 401)
            entries = self.audit.recent() if self.audit else []
            return self._json({"entries": entries})
        if path == "/api/users":
            u = self._current_user()
            if u is None:
                return self._json({"error": "не авторизован"}, 401)
            users = self.users.all() if self.users else []
            return self._json({"users": [x.to_public_dict() for x in users]})
        if path == "/api/client-profile":
            # настройка развёртывания под конкретного клиента (см.
            # client_profile.py) -- читать может любая роль (продукт-селекты
            # фронтенда фильтруются по enabled_products для всех), править --
            # только администратор (см. POST-ветку в do_POST).
            from ..client_profile import ClientProfileStore, business_categories
            from ..industry_classification import industries
            p = ClientProfileStore().get()
            out = p.to_dict()
            out["business_categories"] = business_categories()
            # более гранулярный слой (500+, ISIC-based) поверх 10 надгрупп --
            # доп. поле, не замена business_category (см. industry_classification.py)
            out["industries"] = industries()
            return self._json(out)
        if path == "/api/profile":
            # ЭТОТ ФОРК только бизнес-профиль (пакета iki.metatron тут нет) —
            # поле оставлено ради совместимости фронтенда с каноническим
            # iki-platform, где профиль реально переключается флагом.
            return self._json({"profile": "atlas", "metatron_enabled": False})
        if path == "/api/products":
            return self._json(list_products())
        if path == "/api/atlas/classify":
            # свободный текст (заголовок новости/решения) -> сегмент реального
            # бизнес-каталога Атласа (10 отраслей x 100 кластеров x 2700
            # доменов), а не узкий список из 9 симулируемых продуктов engine/
            # products.py -- см. iki/atlas/scenario.py (был построен и
            # протестирован, но нигде не вызывался до этого эндпоинта).
            from .. import config
            if not config.brain_default():
                return self._json({"error": "мозг выключен (IKI_BRAIN)"}, 404)
            from urllib.parse import parse_qs, urlparse
            q = parse_qs(urlparse(self.path).query)
            text = (q.get("text", [""])[0] or "").strip()
            if not text:
                return self._json({"error": "нужен параметр text"}, 400)
            from ..brain.stores import MechanismStore
            from ..atlas.scenario import resolve_atlas_query, candidates_from_mechanisms
            from ..client_profile import business_categories, ClientProfileStore
            mechs = MechanismStore().load_active()
            # отрасль КЛИЕНТА (профиль внедрения) -- при пограничном совпадении
            # предпочесть домен из своей отрасли, не подменяя уверенный результат
            # из другой (см. iki/atlas/scenario.py::_PREFERRED_SUPERGROUP_BOOST).
            # Гранулярный industry_code (500+, ISIC-based) точнее, чем грубая
            # business_category (10 надгрупп) -- если задан, его отображение
            # в надгруппу побеждает; иначе используем business_category напрямую.
            profile = ClientProfileStore().get()
            preferred = None
            if profile.industry_code:
                try:
                    from ..industry_classification import get_industry
                    preferred = get_industry(profile.industry_code)["supergroup"]
                except KeyError:
                    preferred = None
            if not preferred:
                preferred = profile.business_category or None
            spec = resolve_atlas_query(text, mechs, mode="offline",
                                       preferred_supergroup=preferred)
            cand_by_key = {c.outcome_key: c for c in candidates_from_mechanisms(mechs)}
            cat_labels = {c["key"]: c["label"] for c in business_categories()}

            def _describe(key):
                c = cand_by_key.get(key)
                if c is None:
                    return {"outcome_key": key}
                return {"outcome_key": key, "domain": c.domain_name,
                        "cluster_label": c.cluster_label,
                        "supergroup_key": c.supergroup_key,
                        "supergroup_label": cat_labels.get(c.supergroup_key, c.supergroup_key)}

            out = spec.to_dict()
            out["resolved"] = spec.target_key is not None
            out["target"] = _describe(spec.target_key) if spec.target_key else None
            out["matched"] = [_describe(k) for k in spec.matched_domains]
            out["preferred_supergroup"] = preferred
            return self._json(out)
        if path == "/api/geos":
            # страна АНАЛИЗА — любая из библиотеки (решение заказчика);
            # blocked-список относится только к географии клиентов (ТЗ 10.3)
            from ..geo import GEOGRAPHIES
            core = {c: GEOGRAPHIES[c].name for c in
                    ("UZ", "KZ", "TJ", "KG", "AZ", "GE") if c in GEOGRAPHIES}
            rest = {c: g.name for c, g in
                    sorted(GEOGRAPHIES.items(), key=lambda kv: kv[1].name)
                    if c not in core}
            return self._json({"supported": {**core, **rest},
                               "blocked": BLOCKED_COUNTRIES})
        if path.startswith("/api/job/"):
            jid = path.rsplit("/", 1)[-1]
            with Handler.jobs_lock:
                job = Handler.jobs.get(jid)
                # прибираем задачи старше часа
                cutoff = time.time() - 3600
                for k in [k for k, v in Handler.jobs.items()
                          if v.get("created", 0) < cutoff]:
                    Handler.jobs.pop(k, None)
            if job is None:
                return self._json({"error": "задача не найдена"}, 404)
            out = {"status": job["status"]}
            tr = job.get("trace") or []
            if tr:
                out["stage"] = tr[-1].get("step", "")
            elif job["status"] == "running":
                out["stage"] = ("сбор данных из официальных источников "
                                "(обычно 30-60 секунд)")
            if job["status"] != "running":
                out["result"] = job.get("result")
            return self._json(out)
        if path == "/api/accuracy":
            from urllib.parse import parse_qs, urlparse
            from ..decision.store import DecisionStore
            q = parse_qs(urlparse(self.path).query)
            geo = (q.get("geo", ["UZ"])[0])
            product = q.get("product", [None])[0]
            summary = DecisionStore().accuracy_summary(geo, product)
            # леджер прогноз↔факт построчно -- summary() выше даёт только
            # агрегат (MAPE/coverage), а разделу "Точность" на фронтенде нужны
            # ещё и сами пары для таблицы; те же данные, просто без свёртки
            pairs = DecisionStore().load_pairs(geo, product_ref=product)
            summary["pairs"] = [
                {"prediction_id": fc.prediction_id, "product_ref": fc.product_ref,
                 "forecast": fc.equilibrium_yes_rate, "interval_low": fc.interval_low,
                 "interval_high": fc.interval_high, "actual": oc.actual_yes_rate,
                 "abs_pct_error": oc.abs_pct_error, "in_interval": oc.in_interval,
                 "created_at": fc.created_at, "observed_at": oc.observed_at}
                for fc, oc in pairs]
            return self._json(summary)
        if path == "/api/decisions":
            from urllib.parse import parse_qs, urlparse
            from ..decision.store import DecisionStore
            q = parse_qs(urlparse(self.path).query)
            geo = q.get("geo", ["UZ"])[0]
            return self._json({"geo": geo.upper(),
                               "decisions": DecisionStore().load_decisions(geo)})
        if path.startswith("/api/decision/") and path.endswith("/monitor"):
            # GET /api/decision/{id}/monitor?geo=&inflation=&rate= (Фаза 4)
            from urllib.parse import parse_qs, urlparse
            from ..decision.store import DecisionStore
            from ..decision.monitor import check_monitoring
            did = path.split("/")[3]
            q = parse_qs(urlparse(self.path).query)
            geo = q.get("geo", ["UZ"])[0]
            dec = DecisionStore().find_decision(geo, did)
            if dec is None:
                return self._json({"error": "решение не найдено"}, 404)
            current: Dict[str, float] = {}
            if "inflation" in q:
                current["central_bank.inflation_rate"] = float(q["inflation"][0])
            if "rate" in q:
                current["central_bank.policy_rate"] = float(q["rate"][0])
            return self._json(check_monitoring(dec, current))
        if path.startswith("/api/decision/"):
            from urllib.parse import parse_qs, urlparse
            from ..decision.store import DecisionStore
            did = path.rsplit("/", 1)[-1]
            q = parse_qs(urlparse(self.path).query)
            geo = q.get("geo", ["UZ"])[0]
            dec = DecisionStore().find_decision(geo, did)
            if dec is None:
                return self._json({"error": "решение не найдено"}, 404)
            return self._json(dec)

        if path == "/api/explain":
            return self._explain()
        if path == "/api/discover":
            return self._discover()
        if path == "/api/backtest":
            return self._backtest()
        if path == "/api/market":
            # НЕ отдельная симуляция: simulate_reactive() требует полной сборки
            # популяции/сценария (то, что уже делает /api/analyze) -- заново
            # гонять её здесь значило бы дублировать тяжёлый пайплайн ради
            # "тонкой" обёртки. Вместо этого -- честное сравнение static vs
            # equilibrium, УЖЕ посчитанное и сохранённое в леджере решений
            # (то самое смещение статики, см. iki/engine/reactive.py).
            from urllib.parse import parse_qs, urlparse
            from ..decision.store import DecisionStore
            q = parse_qs(urlparse(self.path).query)
            geo = q.get("geo", ["UZ"])[0]
            store = DecisionStore()
            did = q.get("decision_id", [None])[0]
            dec = store.find_decision(geo, did) if did else None
            if dec is None:
                decs = store.load_decisions(geo)
                dec = decs[-1] if decs else None
            if dec is None:
                return self._json({"error": "решений пока нет"}, 404)
            chosen = (dec.get("recommendation") or {}).get("chosen_option")
            fcs = dec.get("forecasts") or []
            f = next((x for x in fcs if x.get("option_key") == chosen), None) or (fcs[0] if fcs else None)
            if f is None:
                return self._json({"error": "у решения нет прогноза"}, 404)
            static, eq = f.get("static_yes_rate"), f.get("equilibrium_yes_rate")
            return self._json({
                "decision_id": dec.get("id"), "geo": geo,
                "static_yes_rate": static, "equilibrium_yes_rate": eq,
                "bias": (static - eq) if (static is not None and eq is not None) else None})
        if path == "/api/ontology/summary":
            from .. import config
            if not config.ontology_default():
                return self._json({"error": "онтология выключена (IKI_ONTOLOGY)"}, 404)
            # НЕ build_seed_ontology() на каждый запрос: она пишет seed-инстансы
            # через create_object() -> store.put_object() -- append-only журнал
            # на диске рос бы дубликатами на КАЖДЫЙ GET. Сеем один раз (пусто =
            # первый вызов), дальше только читаем реальное текущее состояние.
            from ..ontology.kinetic import Ontology
            from ..ontology.store import OntologyStore
            from ..ontology.seed import register_types, seed_instances
            store = OntologyStore()
            onto = Ontology(store=store)
            register_types(onto)
            if not store.current_objects():
                seed_instances(onto)
            insts = store.current_objects()
            by_type: Dict[str, int] = {}
            for o in insts.values():
                by_type[o.type_key] = by_type.get(o.type_key, 0) + 1
            return self._json({
                "object_types": [
                    {"key": t.key, "title": t.title, "n_properties": len(t.properties),
                     "n_instances": by_type.get(t.key, 0)}
                    for t in onto.object_types.values()],
                "link_types": [{"key": t.key, "title": t.title}
                              for t in onto.link_types.values()],
                "action_types": [{"key": t.key, "title": t.title,
                                  "effect_ref": t.effect_ref}
                                 for t in onto.action_types.values()],
                "n_objects_total": len(insts)})
        if path == "/api/brain/mechanisms":
            # тонкая обёртка: активный граф механизмов + свод ансамбля дисциплин
            # на нейтральном do-baseline (без привязки к конкретному решению --
            # для этого есть /api/explain). Разделу "Причинность" фронтенда.
            from .. import config
            if not config.brain_default():
                return self._json({"error": "мозг выключен (IKI_BRAIN)"}, 404)
            from ..brain.stores import MechanismStore
            from ..brain.lenses import run_ensemble
            from ..causal.graph import reference_vector
            mechs = MechanismStore().load_active()
            ensemble = run_ensemble(mechs, reference_vector()) if mechs else None
            by_conf: Dict[str, int] = {}
            for m in mechs:
                by_conf[m.confidence] = by_conf.get(m.confidence, 0) + 1
            # На большом графе (тысячи candidate-механизмов из бизнес-таксономии)
            # отдавать всё целиком нельзя -- один ответ может весить десятки МБ,
            # и таблица в UI не отрисует столько строк. Отдаём ВСЕ reference/
            # promoted (их всегда немного -- только они реально влияют на выдачу)
            # + ограниченную выборку candidate, честно помечая усечение --
            # никаких молчаливых потерь (см. по-настоящему высокая планка
            # прозрачности в остальной платформе).
            _CANDIDATE_CAP = 200
            ranked = sorted(mechs, key=lambda m: (
                {"promoted": 0, "reference": 1, "candidate": 2, "retired": 3}
                .get(m.confidence, 9)))
            shown, cand_shown = [], 0
            for m in ranked:
                if m.confidence in ("promoted", "reference"):
                    shown.append(m)
                elif cand_shown < _CANDIDATE_CAP:
                    shown.append(m)
                    cand_shown += 1
            return self._json({
                "n_mechanisms": len(mechs), "by_confidence": by_conf,
                "n_mechanisms_returned": len(shown),
                "mechanisms_truncated": len(shown) < len(mechs),
                "mechanisms": [m.to_dict() for m in shown],
                "ensemble": ensemble})

        if path == "/api/partners":
            from .. import config
            if not config.partner_check_default():
                return self._json({"error": "проверка контрагентов выключена "
                                            "(IKI_PARTNER_CHECK)"}, 404)
            from ..partners import PartnerStore, check_flags
            store = PartnerStore()
            parts = store.all()
            return self._json({"partners": [
                {**p.to_dict(), "flags": check_flags(p, parts)} for p in parts]})
        if path == "/api/competitors":
            # конкурентная разведка на публичных данных (Фаза D) -- реестр,
            # который клиент сам заполняет (мандат, как у /api/partners), не
            # открытый скан рынка. См. iki/competitors.py.
            from .. import config
            if not config.competitor_intel_default():
                return self._json({"error": "конкурентная разведка выключена "
                                            "(IKI_COMPETITOR_INTEL)"}, 404)
            from ..competitors import CompetitorStore, SnapshotStore, MentionStore
            comps = CompetitorStore().all()
            snaps, ments = SnapshotStore(), MentionStore()
            out = []
            for c in comps:
                d = c.to_dict()
                last = snaps.last(c.competitor_id)
                d["last_snapshot"] = last.to_dict() if last else None
                n_mentions = len(ments.recent(c.competitor_id))
                # переходы между снимками -- ТО ЖЕ, что recent_signals() считает
                # "page_change" (см. iki/competitors.py) -- реальная интенсивность
                # сигналов ЭТОГО конкурента, которая двигает его вес в равновесии
                # Нэша/реактивной симуляции (Фаза "глубина связей", см. autoscan.py
                # ::real_competitor_firms) — раньше это была невидимая внутренняя
                # величина, теперь честно показана в реестре, а не спрятана.
                n_page_changes = max(0, len(snaps.history(c.competitor_id)) - 1)
                d["n_mentions"] = n_mentions
                d["signal_intensity"] = n_mentions + n_page_changes
                out.append(d)
            return self._json({"competitors": out})
        if path.startswith("/api/competitors/") and path.endswith("/signals"):
            from .. import config
            if not config.competitor_intel_default():
                return self._json({"error": "конкурентная разведка выключена "
                                            "(IKI_COMPETITOR_INTEL)"}, 404)
            from ..competitors import SnapshotStore, MentionStore
            cid = path.split("/")[3]
            return self._json({
                "competitor_id": cid,
                "snapshots": [s.to_dict() for s in SnapshotStore().history(cid)],
                "mentions": MentionStore().recent(cid)})
        if path == "/api/industry/risk":
            # риск-менеджмент/операционное управление: предиктивное
            # обслуживание активов + устойчивость цепочки поставок.
            # Движок (iki/industry/predict.py) портирован из канона как есть;
            # честно деградирует при неполной телеметрии, не выдаёт точность,
            # которой нет (см. failure_risk confidence=low/medium/high).
            from .. import config
            if not config.industry_default():
                return self._json({"error": "слой промышленности выключен "
                                            "(IKI_INDUSTRY)"}, 404)
            from ..industry.predict import asset_drift, failure_risk, resilience, supplier_drift
            from ..industry_store import IndustryStore
            store = IndustryStore()
            assets = store.all_assets()
            suppliers = store.all_suppliers()
            histories = store.all_asset_history()
            return self._json({
                "assets": [{**a.to_dict(), "risk": failure_risk(a),
                           "drift": asset_drift(histories.get(a.asset_id, [a]))}
                          for a in assets],
                "suppliers": [{**s.to_dict(), "drift": supplier_drift(s)} for s in suppliers],
                "resilience": (resilience(assets, suppliers, asset_histories=histories)
                              if (assets or suppliers) else None),
            })
        if path == "/api/telemetry/pending":
            # стеклянный ящик: что БЫЛО БЫ отправлено на сервер компании, ещё
            # до того, как появится сам транспорт (см. iki/telemetry_store.py,
            # config.telemetry_default). Только структурные поля прогноз↔факт↔
            # причина -- decision_text сюда попасть не может даже теоретически
            # (это поле Decision, не ForecastRecord/OutcomeRecord).
            from .. import config
            if not config.telemetry_default():
                return self._json({"error": "экспорт обучающего сигнала выключен "
                                            "(IKI_TELEMETRY)"}, 404)
            from ..telemetry_store import TelemetryExportStore
            pending = TelemetryExportStore().pending()
            return self._json({"pending": pending, "count": len(pending)})
        if path == "/api/license/status":
            # стеклянный ящик: последний результат проверки лицензии, тот же
            # самый, что видел демон (см. iki/license_daemon.py). Пусто, если
            # демон ещё не успел ни разу проверить (только запустился).
            from .. import config
            if not config.license_daemon_default():
                return self._json({"error": "проверка лицензии выключена "
                                            "(IKI_LICENSE_DAEMON)"}, 404)
            d = self.license_daemon
            status = d.last_status if d is not None else None
            return self._json({"status": status.to_dict() if status else None})
        if path == "/api/forecast":
            # прогнозирование спроса/выручки -- отдельный контур поверх ИСТОРИИ
            # леджера приёма интеграций (не разовый сценарий А1-А10). Линейный
            # тренд, честная деградация при малом числе периодов синхронизации.
            from .. import config
            if not config.forecast_default():
                return self._json({"error": "слой прогнозирования выключен "
                                            "(IKI_FORECAST)"}, 404)
            from urllib.parse import parse_qs, urlparse
            from ..forecast import forecast_field, forecast_fields, forecastable_fields
            from ..integrations.store import IntegrationStore
            # keep_blank_values: ?fields= (пусто) должно означать "все поля
            # разом", не "параметр отсутствует" -- иначе не отличить от ?field=
            q = parse_qs(urlparse(self.path).query, keep_blank_values=True)
            store = IntegrationStore()
            field = q.get("field", [None])[0]
            fields_param = q.get("fields", [None])[0]
            binding_id = q.get("binding_id", [None])[0]
            fields = forecastable_fields(store, binding_id)
            try:
                horizon = int(q.get("horizon", ["3"])[0])
            except ValueError:
                horizon = 3
            horizon = max(1, min(12, horizon))
            if fields_param is not None:
                # совместный прогноз нескольких полей одним вызовом (?fields=a,b,c
                # или ?fields= пусто -- все найденные поля разом), см. iki/forecast.py
                wanted = [f.strip() for f in fields_param.split(",") if f.strip()] or None
                joint = forecast_fields(store, wanted, binding_id, horizon=horizon)
                return self._json(joint)
            if not field:
                if not fields:
                    return self._json({"fields": [], "forecast": None,
                                       "note": "нет числовых полей в истории приёма -- "
                                               "подключите и синхронизируйте источник"})
                field = fields[0]
            result = forecast_field(store, field, binding_id, horizon=horizon)
            return self._json({"fields": fields, "forecast": result})
        if path == "/api/dominance":
            # путь к доле рынка/доминированию -- многопериодная траектория
            # равновесия (реактивный движок, тот же, что GET /api/market), не
            # наивная экстраполяция доли. См. iki/dominance.py. По умолчанию
            # синтетическая популяция; если включены разведка конкурентов/
            # прогноз, реальные сигналы (реально отслеживаемые конкуренты,
            # реальный тренд выручки) подмешиваются автоматически -- без
            # переписывания модуля под "теперь у нас есть реальные данные".
            from .. import config
            if not config.dominance_default():
                return self._json({"error": "путь к доминированию выключен "
                                            "(IKI_DOMINANCE)"}, 404)
            from urllib.parse import parse_qs, urlparse
            from ..dominance import DEFAULT_THRESHOLD, path_to_dominance
            q = parse_qs(urlparse(self.path).query)
            try:
                threshold = float(q.get("threshold", [str(DEFAULT_THRESHOLD)])[0])
            except ValueError:
                threshold = DEFAULT_THRESHOLD
            try:
                periods = int(q.get("periods", ["16"])[0])
            except ValueError:
                periods = 16
            periods = max(4, min(40, periods))
            threshold = max(0.05, min(0.95, threshold))
            geo = (q.get("geo", ["UZ"])[0] or "UZ").upper()

            # продукт для симуляции: явный ?product_ref= побеждает; иначе --
            # первый включённый продукт в профиле КОНКРЕТНОГО клиента (не
            # жёстко зашитая заглушка "goods_normal" на всех подряд -- см.
            # dominance.py::_resolve_product про честный откат, если профиль
            # пуст/продукт не задан).
            product_ref = q.get("product_ref", [None])[0]
            if not product_ref:
                try:
                    from ..client_profile import ClientProfileStore
                    enabled = ClientProfileStore().get().enabled_products
                    if enabled:
                        product_ref = enabled[0]
                except Exception:
                    product_ref = None

            real_firms = None
            if config.competitor_intel_default():
                try:
                    from ..autoscan import real_competitor_firms
                    from ..competitors import CompetitorStore, MentionStore, SnapshotStore, recent_signals
                    sigs = recent_signals(CompetitorStore(), MentionStore(), SnapshotStore())
                    real_firms = real_competitor_firms(sigs) or None
                except Exception:
                    real_firms = None

            forecast_ctx = None
            if config.forecast_default():
                try:
                    from ..forecast import forecast_field, forecastable_fields
                    from ..integrations.store import IntegrationStore
                    istore = IntegrationStore()
                    fcast_fields = forecastable_fields(istore)
                    if fcast_fields:
                        forecast_ctx = {"forecast": forecast_field(istore, fcast_fields[0])}
                except Exception:
                    forecast_ctx = None

            # базовая цена для симуляции -- из РЕАЛЬНОЙ истории приёма
            # интеграций клиента (см. dominance.py::resolve_base_price), не
            # захардкоженное число; нет интеграций/ценового поля -- честный
            # откат на заглушку, источник указывается в ответе (стеклянный ящик).
            base_price, base_price_source = None, None
            if config.integrations_default():
                try:
                    from ..dominance import resolve_base_price
                    from ..integrations.store import IntegrationStore
                    base_price, base_price_source = resolve_base_price(
                        IntegrationStore().ingest_log())
                except Exception:
                    base_price, base_price_source = None, None

            result = path_to_dominance(threshold=threshold, periods=periods, geo=geo,
                                       product_ref=product_ref,
                                       real_firms=real_firms, forecast=forecast_ctx,
                                       base_price=base_price, base_price_source=base_price_source)
            return self._json(result)
        if path == "/api/events":
            # короткий поллинг: клиент опрашивает раз в N сек с ?since=<ts
            # последнего полученного события>, получает только новые записи.
            from urllib.parse import parse_qs, urlparse
            from ..events import EventStore
            q = parse_qs(urlparse(self.path).query)
            since = q.get("since", [None])[0]
            since_f = float(since) if since else None
            evs = EventStore().recent(since=since_f)
            return self._json({"events": [e.to_dict() for e in evs],
                               "server_time": time.time()})
        if path == "/api/intake/sources":
            # реестр официальных источников А4 (150+ доменов, iki/intake/sources.py)
            # -- НЕ то же самое, что /api/sources/catalog ниже (это каталог типов
            # ПОДКЛЮЧЕНИЙ клиента к его же данным). Здесь -- whitelist внешних
            # источников для анализа: rank/домен/категории. Верификация/свежесть/
            # число использований по КОНКРЕТНОМУ источнику реестр не хранит (это
            # статичный whitelist, не журнал сборов) -- честно не выдаём цифр,
            # которых нет.
            from urllib.parse import parse_qs, urlparse
            from ..intake.sources import all_sources_for_geo
            q = parse_qs(urlparse(self.path).query)
            geo = q.get("geo", ["UZ"])[0].upper()
            rows = all_sources_for_geo(geo)
            return self._json({"geo": geo, "count": len(rows), "sources": [
                {"key": s.key, "name": s.name, "domain": s.domain,
                 "rank": s.rank, "categories": list(s.categories)}
                for s in rows]})
        if path == "/api/integrations/platforms" or path == "/api/sources/catalog":
            from .. import config
            if not config.integrations_default():
                return self._json({"error": "интеграции выключены "
                                            "(IKI_INTEGRATIONS)"}, 404)
            from ..integrations import directory
            return self._json({"platforms": [p.to_dict()
                                             for p in directory.all_platforms()]})

        if path == "/api/sources":
            # подключения пользователя (без секретов — только хэндлы credentials_ref),
            # с последним итогом синхронизации (ручной или автономной — см.
            # iki/integrations_daemon.py) для каждого, чтобы было видно, что
            # автономный демон реально что-то делает, а не работает молча.
            from .. import config
            if not config.integrations_default():
                return self._json({"error": "интеграции выключены "
                                            "(IKI_INTEGRATIONS)"}, 404)
            from ..integrations.store import IntegrationStore
            store = IntegrationStore()
            sources = store.bindings()
            for s in sources:
                s["last_sync"] = store.last_sync(s["binding_id"])
            return self._json({"sources": sources,
                               "daemon_enabled": config.integrations_daemon_default()})
        if path.startswith("/api/integrations/ingest/"):
            from .. import config
            if not config.integrations_default():
                return self._json({"error": "интеграции выключены "
                                            "(IKI_INTEGRATIONS)"}, 404)
            from ..integrations.store import IntegrationStore
            bid = path.rsplit("/", 1)[-1]
            return self._json({"binding_id": bid,
                               "ingest": IntegrationStore().ingest_log(bid)})

        if path == "/api/osint/providers":
            from .. import config
            if not config.osint_default():
                return self._json({"error": "OSINT выключен (IKI_OSINT)"}, 404)
            from ..osint.connectors import public_specs
            return self._json({"providers": [s.to_dict() for s in public_specs()]})

        if path == "/api/metatron/watch":
            # честная проверка наблюдающих источников (камеры/микрофоны/устройства):
            # НИКАКИХ выдуманных чисел. Манифест (что могло бы наблюдать) реален
            # (iki.metatron.sources), а online-статус — реальный HTTP-запрос к
            # накопителю (components/metatron-locator, phone-analytics пишут туда
            # по сети). Хаб не настроен/недоступен → честно "не подключено", а не
            # правдоподобная выдумка вида "1 240 камер онлайн".
            from .. import config
            if not config.metatron_default():
                return self._json({"error": "Метатрон выключен (IKI_METATRON)"}, 404)
            return self._json(self._watch_status())

        if path == "/api/sovereign/sources":
            # ТОЧКА КОНТАКТА под гостайну: каталог типов источников + ЧЕСТНЫЙ статус
            # (пока контракт не подписан — «ожидает авторизации», без выдуманных данных)
            from .. import config
            if not config.sovereign_default():
                return self._json({"error": "суверенный контур выключен "
                                            "(IKI_SOVEREIGN)"}, 404)
            from ..sovereign import sovereign_status
            return self._json(sovereign_status())

        if path == "/api/metatron/audit":
            # трасса дела МЕЖДУ прогонами (persist на диске) — GET .../audit?case_ref=…
            from .. import config
            if not config.metatron_default():
                return self._json({"error": "Метатрон выключен (IKI_METATRON)"}, 404)
            from urllib.parse import parse_qs, urlparse
            from ..metatron.audit import CaseAudit
            q = parse_qs(urlparse(self.path).query)
            case_ref = q.get("case_ref", [""])[0]
            if not case_ref:
                return self._json({"error": "нужен case_ref"}, 400)
            return self._json({"case_ref": case_ref,
                               "records": CaseAudit().for_case(case_ref)})

        if path.startswith("/api/report/"):
            parts = path.strip("/").split("/")  # api report {id} [kind]
            rid = parts[2] if len(parts) > 2 else ""
            kind = parts[3] if len(parts) > 3 else "report"
            fp = self.store.path(rid, kind)
            if fp is None:
                return self._json({"error": "отчёт не найден или истёк (48ч)"}, 404)
            if kind == "docx":
                return self._file(
                    fp,
                    "application/vnd.openxmlformats-officedocument."
                    "wordprocessingml.document", download=True)
            if kind == "html":
                return self._file(fp, "text/html; charset=utf-8")
            return self._file(fp, "application/json; charset=utf-8")
        return self._json({"error": "не найдено"}, 404)

    # -- POST -------------------------------------------------------------
    def _handle_login(self, raw: bytes) -> None:
        """Единственный метод входа: имя + текущий TOTP-код (см. iki.api.totp).
        Код общий на всё развёртывание и меняется каждые 30 секунд сам — имя
        нужно только для аудита (кто именно из команды это был), не для
        проверки прав: код верный -> доступ у всех один и тот же.

        Принимает и form-urlencoded (сама форма /login без JS), и JSON
        (SPA-фетч из app_atlas.html) — оба используют один и тот же ключ
        антиперебора по IP."""
        import time as _t
        from urllib.parse import parse_qs
        ac = self.access
        if ac is None or not ac.enabled:      # гейт выключен — входить некуда
            self.send_response(302)
            self.send_header("Location", "/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        ip = self.client_address[0] if self.client_address else "?"
        now = _t.time()

        content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip()
        if content_type == "application/json":
            try:
                fields = json.loads(raw.decode("utf-8", "replace") or "{}")
            except json.JSONDecodeError:
                fields = {}
            name = str(fields.get("name") or "").strip()
            code = str(fields.get("code") or "").strip()
            is_json = True
        else:
            parsed = parse_qs(raw.decode("utf-8", "replace"))
            name = parsed.get("name", [""])[0].strip()
            code = parsed.get("code", [""])[0].strip()
            is_json = False

        if self.throttle is not None and self.throttle.blocked(ip, now):
            # слишком много промахов — временная блокировка (анти-перебор)
            retry_after = "300"
            if is_json:
                return self._json({"error": "слишком много попыток, попробуйте позже"},
                                  429, extra_headers={"Retry-After": retry_after})
            self.send_response(429)
            self.send_header("Retry-After", retry_after)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        if not name or not ac.check_code(code):
            if self.throttle is not None:
                self.throttle.record_fail(ip, now)
            if self.audit is not None:
                self.audit.record(name or f"ip:{ip}", "login_failed", "session", now=now)
            if is_json:
                return self._json({"error": "неверное имя или код"}, 401)
            self.send_response(302)
            self.send_header("Location", "/login?e=1")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        if self.throttle is not None:
            self.throttle.record_success(ip)
        user = self.users.login(name, now) if self.users else None
        if self.audit is not None:
            self.audit.record(user.display_name if user else name, "login", "session", now=now)
        cookie = ac.set_cookie_header(ac.issue_user_session(user.user_id, now),
                                      secure=self._client_is_secure())
        if is_json:
            return self._json(user.to_public_dict(), 200,
                             extra_headers={"Set-Cookie": cookie})
        self.send_response(302)
        self.send_header("Location", "/")
        self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _handle_logout(self) -> None:
        ac = self.access
        if self.audit is not None:
            u = self._current_user()
            self.audit.record(u.display_name if u else "?", "logout", "session")
        self.send_response(302)
        self.send_header("Location", "/login")
        if ac is not None:
            self.send_header("Set-Cookie", ac.clear_cookie_header())
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        # Content-Length разбираем безопасно: битое значение → 400, отрицательное
        # → 400 (иначе read(-1) висит на keep-alive), слишком большое → 413 (иначе
        # гигабайты буферизуются в память до разбора). Соединение закрываем, чтобы
        # непрочитанное тело не рассинхронило следующий запрос.
        try:
            length = int(self.headers.get("Content-Length", 0) or 0)
        except (TypeError, ValueError):
            self.close_connection = True
            return self._json({"error": "неверный заголовок Content-Length"}, 400)
        if length < 0:
            self.close_connection = True
            return self._json({"error": "неверный заголовок Content-Length"}, 400)
        if length > _MAX_BODY:
            self.close_connection = True
            return self._json({"error": "тело запроса слишком большое "
                                        f"(лимит {_MAX_BODY // (1024 * 1024)} МБ)"}, 413)
        raw = self.rfile.read(length) if length else b"{}"

        # вход/выход — до гейта и до JSON-разбора (форма шлёт form-urlencoded)
        if path == "/api/login":
            return self._handle_login(raw)
        if path == "/api/logout":
            return self._handle_logout()
        if not self._access_ok(path):
            return self._deny(path)

        try:
            payload = json.loads(raw or b"{}")
        except (json.JSONDecodeError, UnicodeDecodeError):
            return self._json({"error": "невалидный JSON (тело должно быть "
                                        "в UTF-8)"}, 400)

        if path == "/api/purge":
            purged = self.store.purge_expired()
            return self._json({"purged": purged, "count": len(purged)})

        if path == "/api/analyze":
            return self._analyze(payload)

        if path == "/api/outcome":
            return self._outcome(payload)

        if path == "/api/partners":
            from .. import config
            if not config.partner_check_default():
                return self._json({"error": "проверка контрагентов выключена "
                                            "(IKI_PARTNER_CHECK)"}, 404)
            from ..partners import PartnerStore
            name = (payload.get("name") or "").strip()
            if not name:
                return self._json({"error": "поле 'name' обязательно"}, 400)
            store = PartnerStore()
            p = store.create(name=name, kind=payload.get("kind", "Контрагент"),
                            contract_ref=payload.get("contract_ref", ""),
                            beneficiary=payload.get("beneficiary", ""),
                            prior_beneficiary=payload.get("prior_beneficiary", ""),
                            related_entities=payload.get("related_entities") or [])
            if self.audit is not None:
                u = self._current_user()
                self.audit.record(u.display_name if u else "?", "create_partner", p.name)
            return self._json(p.to_dict())

        if path == "/api/competitors":
            from .. import config
            if not config.competitor_intel_default():
                return self._json({"error": "конкурентная разведка выключена "
                                            "(IKI_COMPETITOR_INTEL)"}, 404)
            from ..competitors import CompetitorStore
            name = (payload.get("name") or "").strip()
            if not name:
                return self._json({"error": "поле 'name' обязательно"}, 400)
            store = CompetitorStore()
            c = store.create(name=name, public_url=(payload.get("public_url") or "").strip(),
                            notes=payload.get("notes", ""))
            if self.audit is not None:
                u = self._current_user()
                self.audit.record(u.display_name if u else "?", "create_competitor", c.name)
            return self._json(c.to_dict())

        if path == "/api/competitors/delete":
            from .. import config
            if not config.competitor_intel_default():
                return self._json({"error": "конкурентная разведка выключена "
                                            "(IKI_COMPETITOR_INTEL)"}, 404)
            from ..competitors import CompetitorStore
            cid = (payload.get("competitor_id") or "").strip()
            store = CompetitorStore()
            c = store.get(cid)
            if not store.delete(cid):
                return self._json({"error": "конкурент не найден"}, 404)
            if self.audit is not None:
                u = self._current_user()
                self.audit.record(u.display_name if u else "?", "delete_competitor",
                                  c.name if c else cid)
            return self._json({"deleted": True, "competitor_id": cid})

        if path == "/api/competitors/discover":
            # автоматическое обнаружение конкурентов реальным бесплатным
            # веб-поиском (Google News RSS, без ключа) -- ЛИДЫ для
            # подтверждения человеком, не готовый вердикт. См. iki/competitors.py.
            from .. import config
            if not config.competitor_intel_default():
                return self._json({"error": "конкурентная разведка выключена "
                                            "(IKI_COMPETITOR_INTEL)"}, 404)
            from ..competitors import CompetitorStore, discover_candidates
            from ..client_profile import ClientProfileStore, business_categories
            query = (payload.get("query") or "").strip()
            if not query:
                cat_key = ClientProfileStore().get().business_category
                labels = {c["key"]: c["label"] for c in business_categories()}
                query = labels.get(cat_key, "")
            if not query:
                return self._json({"error": "нужен поисковый запрос (или задайте "
                                            "отрасль в профиле клиента)"}, 400)
            existing = [c.name for c in CompetitorStore().all()]
            candidates = discover_candidates(query, exclude_names=existing)
            return self._json({"query": query,
                               "candidates": [c.to_dict() for c in candidates]})

        if path == "/api/industry/assets":
            from .. import config
            if not config.industry_default():
                return self._json({"error": "слой промышленности выключен "
                                            "(IKI_INDUSTRY)"}, 404)
            from ..industry_store import IndustryStore
            asset_id = (payload.get("asset_id") or "").strip()
            if not asset_id:
                return self._json({"error": "поле 'asset_id' обязательно"}, 400)
            store = IndustryStore()
            a = store.upsert_asset(
                asset_id=asset_id, asset_type=payload.get("asset_type", "machine"),
                temp=payload.get("temp"), vibration=payload.get("vibration"),
                hours=payload.get("hours"), error_rate=payload.get("error_rate"),
                rated_hours=payload.get("rated_hours", 40000.0),
                label=payload.get("label", ""))
            if self.audit is not None:
                u = self._current_user()
                self.audit.record(u.display_name if u else "?", "upsert_asset", a.asset_id)
            return self._json(a.to_dict())

        if path == "/api/industry/suppliers":
            from .. import config
            if not config.industry_default():
                return self._json({"error": "слой промышленности выключен "
                                            "(IKI_INDUSTRY)"}, 404)
            from ..industry_store import IndustryStore
            supplier_id = (payload.get("supplier_id") or "").strip()
            if not supplier_id:
                return self._json({"error": "поле 'supplier_id' обязательно"}, 400)
            store = IndustryStore()
            s = store.upsert_supplier(
                supplier_id=supplier_id,
                lead_times=payload.get("lead_times") or [],
                defect_rates=payload.get("defect_rates") or [],
                label=payload.get("label", ""))
            if self.audit is not None:
                u = self._current_user()
                self.audit.record(u.display_name if u else "?", "upsert_supplier", s.supplier_id)
            return self._json(s.to_dict())

        if path == "/api/client-profile":
            # один уровень доступа для всех, кто прошёл вход -- см. api/access.py
            actor = self._current_user()
            if actor is None:
                return self._json({"error": "не авторизован"}, 401)
            from ..client_profile import ClientProfileStore
            store = ClientProfileStore()
            p = store.update(
                business_category=payload.get("business_category"),
                industry_code=payload.get("industry_code"),
                enabled_products=payload.get("enabled_products"),
                news_sources=payload.get("news_sources"))
            if self.audit is not None:
                self.audit.record(actor.display_name, "update_client_profile",
                                  p.business_category or "—")
            return self._json(p.to_dict())

        if path == "/api/users":
            # регистрация имени в реестре кабинета БЕЗ пароля -- вход всё
            # равно только по общему TOTP-коду (api/access.py); это просто
            # способ заранее занести имя сотрудника, чтобы оно не появлялось
            # только "как попало" при первом самостоятельном входе.
            actor = self._current_user()
            if actor is None:
                return self._json({"error": "не авторизован"}, 401)
            display_name = (payload.get("display_name") or "").strip()
            if not display_name:
                return self._json({"error": "имя обязательно"}, 400)
            u = self.users.create(display_name)
            if self.audit is not None:
                self.audit.record(actor.display_name, "create_user", u.display_name)
            return self._json(u.to_public_dict())

        if path == "/api/account/create":
            try:
                acc = self.accounts.create(
                    tier=payload.get("tier", "free"),
                    country_code=payload.get("country", "UZ"))
            except (GeoBlockedError, AccountError, KeyError) as e:
                return self._json({"error": str(e)}, 400)
            return self._json(acc.to_dict())

        if path.startswith("/api/verify/"):
            return self._verify(path, payload)

        if path == "/api/integrations/ingest":
            return self._integrations_ingest(payload)

        if path == "/api/sources":
            return self._source_create(payload)
        if path == "/api/sources/test":
            return self._source_test(payload)
        if path == "/api/sources/delete":
            return self._source_delete(payload)
        if path == "/api/sources/sync":
            return self._source_sync(payload)
        if path == "/api/integrations/discover":
            return self._integrations_discover(payload)
        if path == "/api/autoscan":
            return self._autoscan(payload)

        if path == "/api/osint/scan":
            return self._osint_scan(payload)

        if path == "/api/orchestrate":
            return self._orchestrate(payload)

        if path == "/api/routing/safe":
            return self._routing_safe(payload)

        if path == "/api/sovereign/authorize":
            return self._sovereign_authorize(payload)

        if path == "/api/metatron/scan":
            return self._metatron_scan(payload)

        return self._json({"error": "не найдено"}, 404)

    @staticmethod
    def _watch_status() -> Dict[str, Any]:
        """Манифест наблюдающих источников + РЕАЛЬНАЯ проверка связи с накопителем.

        ``IKI_HUB_URL``/``IKI_HUB_TOKEN`` не заданы или хаб не отвечает → честное
        ``connected: False`` с причиной. Никаких приблизительных/правдоподобных
        чисел вместо реального статуса."""
        from ..metatron.sources import watch_manifest
        manifest = watch_manifest()
        hub_url = os.environ.get("IKI_HUB_URL", "").strip()
        if not hub_url:
            return {"connected": False,
                    "reason": "накопитель не настроен (IKI_HUB_URL не задан) — "
                              "источники ниже показывают, ЧТО могло бы наблюдаться, "
                              "не текущие показания",
                    "sources": manifest}
        hub_token = os.environ.get("IKI_HUB_TOKEN", "").strip()
        try:
            from urllib.request import Request, urlopen
            headers = {"Authorization": f"Bearer {hub_token}"} if hub_token else {}
            req = Request(hub_url.rstrip("/") + "/sources", headers=headers)
            with urlopen(req, timeout=3) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
            return {"connected": True, "hub_sources": data.get("sources", []),
                    "sources": manifest}
        except Exception as e:
            return {"connected": False,
                    "reason": f"накопитель не отвечает ({type(e).__name__}) — "
                              "запустите hub/server.py и продукт-наблюдатель",
                    "sources": manifest}

    # -- МЕТАТРОН: единый мандат-надзор (finint+linkgraph+integrity[+osint]) --
    def _metatron_scan(self, payload: Dict[str, Any]) -> None:
        """POST /api/metatron/scan — один прогон под одним мандатом, все контуры.

        Тело: ``{operator, mandate, case_ref, contours?, seed?, osint_seed_kind?,
        osint_seed_value?}``. Без мандата (operator+mandate+case_ref) — 403.
        Данные для finint/linkgraph/integrity — СИНТЕТИЧЕСКИЕ (детерминированный
        генератор по seed): реальные транзакции/госзакупки клиента подключаются
        через governed-интеграции (вкладка «Источники»), это демонстрационный контур
        на воспроизводимых данных — как раньше был отдельный govint.bat, но внутри
        одной платформы и под общим аудитом дела. Каждая находка — ЛИД, не приговор."""
        from .. import config
        if not config.metatron_default():
            return self._json({"error": "Метатрон выключен (IKI_METATRON)"}, 404)
        from ..metatron.contour import MandateError, MetatronContour

        operator = str(payload.get("operator", "")).strip()
        mandate = str(payload.get("mandate", "")).strip()
        case_ref = str(payload.get("case_ref", "")).strip()
        seed = int(payload.get("seed", 1) or 1)
        requested = payload.get("contours") or ["finint", "linkgraph", "integrity"]

        try:
            # без clock=time.time аудит-время застыло бы на 0.0 (дефолт контура) —
            # неизменяемый журнал с одинаковыми нулевыми метками не заслуживал бы
            # доверия покупателя, сверяющего трассу дела
            contour = MetatronContour(operator=operator, mandate=mandate,
                                      case_ref=case_ref, clock=time.time)
        except MandateError as e:
            return self._json({"error": str(e)}, 403)

        ran = []
        if "finint" in requested:
            from ..finint.synth import generate_network
            txn_graph, _labels = generate_network(seed=seed)
            contour.scan_transfers(txn_graph)
            ran.append("finint")
        if "linkgraph" in requested:
            from ..linkgraph.synth import generate_network as gen_links
            link_graph, _labels = gen_links(seed=seed)
            contour.scan_links(link_graph)
            ran.append("linkgraph")
        if "integrity" in requested:
            from ..integrity.synth import generate_cases
            housing, contracts, relations, _labels = generate_cases(seed=seed)
            contour.scan_procurement(housing, contracts, relations)
            ran.append("integrity")
        seed_kind = str(payload.get("osint_seed_kind", "")).strip()
        seed_value = str(payload.get("osint_seed_value", "")).strip()
        if seed_kind and seed_value and config.osint_default():
            from ..osint.connectors import public_connectors, live_fetch_fn
            contour.recon(seed_kind, seed_value,
                         connectors=public_connectors(), fetch_fn=live_fetch_fn())
            ran.append("osint")

        return self._json({
            "ok": True, "ran_contours": ran, "source": "synthetic (seed=%d)" % seed,
            "summary": contour.summary(),
            "leads": [l.to_dict() for l in contour.leads()],
            "audit_trail": contour.audit.for_case(case_ref),
        })

    # -- МАРШРУТИЗАЦИЯ: безопасная доставка/эвакуация гражданских (Yahwe) ---
    def _routing_safe(self, payload: Dict[str, Any]) -> None:
        """POST /api/routing/safe — самый безопасный маршрут (обход опасных участков)
        + быстрый/сбалансированный + запасные пути.

        Тело: ``{network?: {nodes, edges}, src?, dst?, k?, model_risk?}``. Без сети
        берётся демо-сеть с опасным коридором (движок реальный, данные-пример —
        реальные дороги+угрозы подключаются по контракту). ``model_risk: true`` —
        риск участков оценивает обученная модель (SparseNet) вместо ручных чисел;
        работает сразу (обучена на синтетическом правиле до появления реальных
        инцидентов), и это честно видно в ``risk_source`` ответа. Риск ∈ [0,1)."""
        from ..routing import (default_risk_model, network_from_dict,
                               plan_safe_delivery, sample_network)
        net_spec = payload.get("network")
        try:
            if net_spec:
                net = network_from_dict(net_spec)
                src = str(payload.get("src", ""))
                dst = str(payload.get("dst", ""))
                sample = False
            else:
                net = sample_network()
                src, dst = "DEPOT", "TARGET"
                sample = True
            if src not in net.nodes or dst not in net.nodes:
                return self._json({"error": "src/dst должны быть узлами сети"}, 400)
            k = min(max(int(payload.get("k", 3) or 3), 1), 6)
            risk_model = default_risk_model() if payload.get("model_risk") else None
            plan = plan_safe_delivery(net, src, dst, k=k, risk_model=risk_model)
        except (KeyError, TypeError, ValueError) as e:
            return self._json({"error": f"неверная сеть: {e}"}, 400)
        plan["on_sample_network"] = sample
        plan["disclaimer"] = (
            "Движок расчёта РЕАЛЬНЫЙ; сеть — " +
            ("демонстрационная (пример дорог и угроз). Реальную сеть дорог и оценку "
             "угроз подключают данными: открытые сейчас, закрытые (спутник/разведка) "
             "— через суверенный контур." if sample else "передана в запросе.") +
            (" Риск участков оценён моделью (SparseNet), обученной на "
             "синтетическом правиле — заменяется на модель с реальными данными "
             "без изменения движка." if risk_model is not None else ""))
        return self._json(plan)

    # -- СУВЕРЕННЫЙ КОНТУР: авторизация подключения засекреченного источника --
    def _sovereign_authorize(self, payload: Dict[str, Any]) -> None:
        """POST /api/sovereign/authorize — выдать авторизацию на подключение фида.

        Тело: ``{source_key, contract_ref, authority, operator, operator_clearance,
        operator_compartments?, valid_days?, endpoint?, secret?, transport?}``.
        Проверяет узду (гриф/отсеки/контракт/срок) ПЕРЕД сохранением — невалидную
        авторизацию сохранить нельзя. Секрет (если дан) уходит в изолированный
        SecretStore, в ответ — только хэндл. Пишет мандат-аудит."""
        from .. import config
        if not config.sovereign_default():
            return self._json({"error": "суверенный контур выключен "
                                        "(IKI_SOVEREIGN)"}, 404)
        from ..sovereign import (Classification, SovereignAuthorization,
                                 SovereignAccessError, authorize, get_source)
        from ..sovereign.store import SovereignStore

        src = get_source(str(payload.get("source_key", "")))
        if src is None:
            return self._json({"error": "неизвестный тип источника"}, 400)
        try:
            clearance = Classification(int(payload.get("operator_clearance", 0)))
        except (TypeError, ValueError):
            return self._json({"error": "operator_clearance — уровень 0..4"}, 400)
        now = time.time()
        try:
            valid_days = float(payload.get("valid_days", 365) or 365)
        except (TypeError, ValueError):
            valid_days = 365.0
        cred_ref = ""
        secret = str(payload.get("secret", "")).strip()
        if secret:
            from ..integrations.secrets import SecretStore
            cred_ref = SecretStore(root=config.sovereign_dir() / "secrets").put(secret)
        auth = SovereignAuthorization(
            source_key=src.key,
            contract_ref=str(payload.get("contract_ref", "")).strip(),
            authority=str(payload.get("authority", "")).strip(),
            operator=str(payload.get("operator", "")).strip(),
            operator_clearance=clearance,
            issued_at=now, expires_at=now + valid_days * 86400,
            endpoint=str(payload.get("endpoint", "")).strip(),
            credentials_ref=cred_ref,
            transport=str(payload.get("transport", src.transport)).strip() or src.transport,
            operator_compartments=tuple(payload.get("operator_compartments", ()) or ()))
        try:
            authorize(src, auth, now=now)          # узда ДО сохранения
        except SovereignAccessError as e:
            return self._json({"error": str(e)}, 403)
        store = SovereignStore()
        store.put_authorization(auth)
        _console_log(f"[суверенный] авторизация {src.key} под контрактом "
                     f"{auth.contract_ref} (оператор {auth.operator})")
        return self._json({"ok": True, "source_key": src.key,
                           "authorization": auth.to_dict(redact=True),
                           "note": "авторизация выдана; фид можно подключать — "
                                   "платформа применит governed-приём с изоляцией "
                                   "и мандат-аудитом"})

    # -- ОРКЕСТРАТОР «ока»: декомпозиция → сценарии → синтез ---------------
    def _orchestrate(self, payload: Dict[str, Any]) -> None:
        """POST /api/orchestrate — разложить вопрос на аспекты, прогнать по каждому
        подходящую возможность (стилизованная агентная экономика / рассуждение /
        данные), собрать стратегию с честными метками уверенности.

        Тело: ``{decision|question, geo?, n_scenarios?}``. Стилизованная модель
        помечается как таковая — это сценарный разбор, не достоверный прогноз."""
        decision = (payload.get("decision") or payload.get("question") or "").strip()
        if not decision:
            return self._json({"error": "нужен вопрос (поле decision)"}, 400)
        geo = payload.get("geo", "UZ")
        try:
            n = min(max(int(payload.get("n_scenarios", 8) or 8), 1), 10)
        except (TypeError, ValueError):
            n = 8
        from ..analyst.factory import get_analyst
        from ..orchestrator import orchestrate
        try:
            result = orchestrate(decision, geo,
                                 analyst=get_analyst(payload.get("analyst")),
                                 n_scenarios=n)
        except Exception as e:
            _console_log(f"[оркестратор] сбой: {type(e).__name__}: {e}")
            return self._json({"error": "сбой оркестратора (деталь в логе сервера)"}, 500)
        return self._json(result)

    # -- OSINT: entity-targeted разведка под мандатом ---------------------
    def _osint_scan(self, payload: Dict[str, Any]) -> None:
        """POST /api/osint/scan — разведать цель (под мандатом), вернуть лиды+граф.

        Тело: ``{seed, value, operator, mandate, case_ref, depth?}``. Требует
        operator+mandate+case_ref (узда как FinInt) — иначе 403. Скан ходит в сеть
        С УСТРОЙСТВА сервера (публичные источники), находки материализуются в граф
        связей. Каждая находка — ЛИД с DISCLAIMER, не приговор; скан пишется в аудит."""
        from .. import config
        if not config.osint_default():
            return self._json({"error": "OSINT выключен (IKI_OSINT)"}, 404)
        from ..osint import ReconEngine
        from ..osint.connectors import public_connectors, live_fetch_fn
        from ..osint.materialize import graph_summary
        eng = ReconEngine(public_connectors())
        try:
            out = eng.scan(
                str(payload.get("seed", "")), str(payload.get("value", "")),
                operator=str(payload.get("operator", "")),
                mandate=str(payload.get("mandate", "")),
                case_ref=str(payload.get("case_ref", "")),
                fetch_fn=live_fetch_fn(),
                max_depth=int(payload.get("depth", 3) or 3))
        except PermissionError as e:
            return self._json({"error": str(e)}, 403)
        if not out.get("ok", True):
            return self._json({"error": out.get("error", "невалидная цель")}, 400)
        out["graph"] = graph_summary(out)
        return self._json(out)

    # -- Интеграции: governed-приём из авторизованной платформы -----------
    def _integrations_ingest(self, payload: Dict[str, Any]) -> None:
        """POST /api/integrations/ingest — принять данные клиента (push) с гейтом.

        Тело: ``{binding: {...}, rows: [...], auto_forecast?: bool}``. Приём проходит
        согласие+ToS+минимизацию; при ``auto_forecast`` данные рынка сразу
        пересчитывают прогноз (требует IKI_BRAIN). Реальный pull из внешней системы —
        отдельный драйвер; здесь push-режим (данные в запросе)."""
        from .. import config
        if not config.integrations_default():
            return self._json({"error": "интеграции выключены (IKI_INTEGRATIONS)"}, 404)
        from ..integrations import (IntegrationHub, IntegrationBinding,
                                    ConsentScope, FieldMapping, directory)
        b = payload.get("binding") or {}
        rows = payload.get("rows") or []
        if not isinstance(rows, list):
            return self._json({"error": "'rows' должно быть списком записей"}, 400)
        try:
            platform = directory.get_platform(b.get("platform_key", "webhook"))
        except KeyError:
            return self._json({"error": "неизвестная платформа"}, 400)
        if platform.transport not in ("memory", "stream"):
            return self._json({"error": f"платформа '{platform.key}' требует pull-"
                               "драйвер; для push используйте webhook/memory"}, 400)
        c = b.get("consent") or {}
        consent = ConsentScope(
            client_id=b.get("client_id", ""), purpose=c.get("purpose", ""),
            lawful_basis=c.get("lawful_basis", "contract"),
            granted=bool(c.get("granted", False)),
            allowed_categories=tuple(c.get("allowed_categories", []) or ()))
        fmap = []
        for m in b.get("field_map", []):
            if isinstance(m, dict) and m.get("source_field") and m.get("target_prop"):
                fmap.append(FieldMapping(
                    source_field=m["source_field"], target_prop=m["target_prop"],
                    is_pii=bool(m.get("is_pii", False)),
                    category=m.get("category", "general"),
                    transform=m.get("transform", "none")))
        binding = IntegrationBinding(
            client_id=b.get("client_id", ""),
            platform_key=b.get("platform_key", "webhook"),
            credentials_ref=b.get("credentials_ref", "push"),
            consent=consent, field_map=fmap,
            target_object_type=b.get("target_object_type", ""),
            pk_field=b.get("pk_field", ""), endpoint=b.get("endpoint", "push"))

        want_forecast = bool(payload.get("auto_forecast"))
        if want_forecast and config.brain_default() \
                and binding.target_object_type == "CreditMarket":
            try:
                from ..integrations.pipeline import ingest_and_forecast
                out = ingest_and_forecast(binding, rows,
                                          n=int(payload.get("n", 800)))
                return self._json(out)
            except Exception as e:
                return self._json({"error": f"ошибка авто-прогноза: {e}"}, 500)
        hub = IntegrationHub()
        report = hub.sync(binding, rows)
        return self._json(report.to_dict())

    # -- Самообслуживание источников: пользователь сам подключает системы --
    def _sources_enabled(self):
        from .. import config
        if not config.integrations_default():
            self._json({"error": "интеграции выключены (IKI_INTEGRATIONS)"}, 404)
            return False
        return True

    @staticmethod
    def _parse_fields(spec):
        """'region:geo, amount, client_name:name!' → список FieldMapping.

        Формат: ``источник[:цель][!]`` через запятую. ``!`` помечает поле как PII
        (изолируется governance'ом). Без ``:`` цель = имя источника. Это даёт
        пользователю простой ввод «какие колонки импортировать», без формы-конструктора.
        """
        from ..integrations import FieldMapping
        out = []
        for part in (spec or "").split(","):
            part = part.strip()
            if not part:
                continue
            is_pii = part.endswith("!")
            part = part.rstrip("!").strip()
            src, _, tgt = part.partition(":")
            src = src.strip()
            tgt = (tgt.strip() or src)
            if src:
                out.append(FieldMapping(source_field=src, target_prop=tgt,
                                        is_pii=is_pii))
        return out

    def _build_binding(self, b, cred_handle):
        """Собрать IntegrationBinding из формы; credentials_ref — ХЭНДЛ, не секрет."""
        from ..integrations import (IntegrationBinding, ConsentScope, FieldMapping)
        c = b.get("consent") or {}
        consent = ConsentScope(
            client_id=b.get("client_id", "default"), purpose=c.get("purpose", ""),
            lawful_basis=c.get("lawful_basis", "contract"),
            granted=bool(c.get("granted", False)),
            allowed_categories=tuple(c.get("allowed_categories", []) or ()))
        fmap = [FieldMapping(source_field=m["source_field"], target_prop=m["target_prop"],
                             is_pii=bool(m.get("is_pii", False)),
                             category=m.get("category", "general"),
                             transform=m.get("transform", "none"))
                for m in b.get("field_map", [])
                if isinstance(m, dict) and m.get("source_field") and m.get("target_prop")]
        if not fmap and b.get("fields"):        # простой ввод «поля через запятую»
            fmap = self._parse_fields(b["fields"])
        return IntegrationBinding(
            client_id=b.get("client_id", "default"),
            platform_key=b.get("platform_key", ""),
            credentials_ref=cred_handle, consent=consent, field_map=fmap,
            target_object_type=b.get("target_object_type", ""),
            pk_field=b.get("pk_field", ""), endpoint=b.get("endpoint", ""),
            name=b.get("name", ""))

    def _source_create(self, payload):
        """POST /api/sources — пользователь подключает источник из настроек.

        Секрет (DSN/ключ) уходит в изолированный SecretStore, биндинг хранит хэндл."""
        if not self._sources_enabled():
            return
        from ..integrations import directory
        from ..integrations.store import IntegrationStore
        from ..integrations.secrets import SecretStore
        key = (payload.get("platform_key") or "").strip()
        try:
            platform = directory.get_platform(key)
        except KeyError:
            return self._json({"error": "неизвестный тип источника"}, 400)
        # разумные дефолты — чтобы поля «название» и «цель» были НЕобязательными
        if not (payload.get("name") or "").strip():
            n = len(IntegrationStore().bindings()) + 1
            payload["name"] = f"{platform.name} #{n}"
        payload.setdefault("consent", {})
        if not (payload["consent"].get("purpose") or "").strip():
            payload["consent"]["purpose"] = "аналитика и прогноз по данным клиента"
        handle = SecretStore().put((payload.get("secret") or "").strip())
        binding = self._build_binding(payload, handle)
        IntegrationStore().put_binding(binding)
        d = binding.to_dict()
        d.pop("credentials_ref", None)     # хэндл наружу не отдаём
        return self._json({"created": True, "source": d})

    @staticmethod
    def _safe_detail(exc: Exception, generic: str) -> str:
        """Текст ошибки источника для клиента без утечки секрета.

        Ошибки валидации (только-чтение ``QueryNotAllowed``, SSRF-блок
        ``BlockedTarget``) безопасны и полезны — показываем. Ошибки драйвера БД
        или сети могут содержать DSN с паролем — в ответ НЕ отдаём: клиенту общий
        текст, полная деталь только в лог сервера."""
        from ..integrations.transports import BlockedTarget, QueryNotAllowed
        if isinstance(exc, (BlockedTarget, QueryNotAllowed)):
            return str(exc)
        _console_log(f"[источник] сбой подключения (деталь только в логе): "
                     f"{type(exc).__name__}: {exc}")
        return generic

    def _integrations_discover(self, payload):
        """POST /api/integrations/discover — обойти папку, которую УКАЗАЛ клиент
        (не весь диск), и предложить биндинг на каждый разобранный файл (CSV/
        JSON/XLSX). Для сотен разрозненных, несистематизированных файлов —
        вместо ручной разметки каждого. ТОЛЬКО предложения: согласие каждого
        предложенного биндинга -- False (см. infer_binding), ничего не
        начинает приниматься в леджер само по себе. Клиент подтверждает
        нужные через уже существующий POST /api/sources."""
        if not self._sources_enabled():
            return
        root = (payload.get("root") or "").strip()
        if not root:
            return self._json({"error": "нужен путь к папке ('root')"}, 400)
        from ..local_discovery import propose_bindings
        purpose = (payload.get("purpose") or "").strip() or "аналитика и прогноз по данным клиента"
        client_id = (payload.get("client_id") or "default").strip()
        try:
            max_files = int(payload["max_files"]) if payload.get("max_files") else None
        except (TypeError, ValueError):
            max_files = None
        proposals = propose_bindings(root, client_id=client_id, purpose=purpose,
                                     max_files=max_files)
        out = []
        for p in proposals:
            d = dict(p)
            if "binding" in d:
                d["binding"] = d["binding"].to_dict()
            out.append(d)
        return self._json({"root": root, "found": len(out), "proposals": out})

    def _source_test(self, payload):
        """POST /api/sources/test — проверить подключение к источнику.

        Для SQL — реальный read-only коннект и ``SELECT 1``. Для остального —
        проверка полноты конфигурации (без внешнего вызова)."""
        if not self._sources_enabled():
            return
        from ..integrations import directory
        from ..integrations.secrets import SecretStore
        key = (payload.get("platform_key") or "").strip()
        try:
            platform = directory.get_platform(key)
        except KeyError:
            return self._json({"error": "неизвестный тип источника"}, 400)
        # секрет: либо прямо в запросе (при первичной настройке), либо по хэндлу
        secret = (payload.get("secret") or "").strip()
        if not secret and payload.get("credentials_ref"):
            secret = SecretStore().get(payload["credentials_ref"]) or ""
        endpoint = (payload.get("endpoint") or "").strip()
        tr = platform.transport
        if tr == "sql":
            if not secret:
                return self._json({"ok": False, "detail": "нужна строка подключения (DSN)"})
            try:
                from ..integrations.transports import sql_transport
                # запрос пользователя (или SELECT 1) — читаем 1 строку и ВЫТАСКИВАЕМ
                # имена колонок, чтобы фронт сам подставил поля для импорта
                rows = sql_transport(secret, max_rows=1)(endpoint or "SELECT 1")
                cols = list(rows[0].keys()) if rows else []
                return self._json({"ok": True, "detail": "соединение установлено, "
                                   "доступ только на чтение; колонки определены",
                                   "sample_rows": len(rows), "columns": cols})
            except Exception as e:
                return self._json({"ok": False, "detail": self._safe_detail(
                    e, "не подключиться к базе — проверьте строку подключения "
                       "и доступность хоста")})
        if tr == "rest":
            if not endpoint:
                return self._json({"ok": False, "detail": "нужен URL источника"})
            try:
                from ..integrations.transports import rest_transport, bearer_headers
                from ..integrations.base import RestConnector
                from ..integrations.schema import ConsentScope, IntegrationBinding
                tport = rest_transport(headers=bearer_headers(secret), max_bytes=200_000)
                b = IntegrationBinding(client_id="_probe", platform_key=key,
                                       credentials_ref="", endpoint=endpoint,
                                       consent=ConsentScope(client_id="_probe",
                                                            purpose="probe", granted=True))
                recs = RestConnector().pull(b, tport)
                cols = list(recs[0].keys()) if recs else []
                return self._json({"ok": True, "detail": "источник ответил; "
                                   f"записей в выборке {len(recs)}, поля определены",
                                   "columns": cols})
            except Exception as e:
                return self._json({"ok": False, "detail": self._safe_detail(
                    e, "источник недоступен — проверьте URL и доступ")})
        if tr == "file":
            import os
            ok = bool(endpoint) and os.path.isfile(endpoint)
            return self._json({"ok": ok, "detail": "файл найден" if ok
                               else "файл не найден по указанному пути"})
        # stream/webhook: данные приходят push-запросом, «тест» = готовность принять
        return self._json({"ok": True, "detail": "push-источник: данные принимаются "
                           "по вебхуку, отдельное соединение не требуется"})

    def _source_delete(self, payload):
        """POST /api/sources/delete — удалить подключение и его секрет."""
        if not self._sources_enabled():
            return
        from ..integrations.store import IntegrationStore
        from ..integrations.secrets import SecretStore
        bid = (payload.get("binding_id") or "").strip()
        store = IntegrationStore()
        rec = store.get_binding(bid)
        if rec is None:
            return self._json({"error": "подключение не найдено"}, 404)
        SecretStore().delete(rec.get("credentials_ref", ""))
        store.delete_binding(bid)
        return self._json({"deleted": True, "binding_id": bid})

    def _source_sync(self, payload):
        """POST /api/sources/sync — ПОТЯНУТЬ данные из подключённого источника в Iki.

        Это то, что превращает «подключение сохранено» в «данные в системе»: берём
        сохранённый биндинг, строим ЖИВОЙ транспорт из его секрета, тянем и проводим
        через governance (согласие → минимизация → провенанс). Только чтение."""
        if not self._sources_enabled():
            return
        from .. import config
        from ..integrations import IntegrationHub, directory
        from ..integrations.store import IntegrationStore
        from ..integrations.secrets import SecretStore
        from ..integrations.transports import build_transport
        bid = (payload.get("binding_id") or "").strip()
        rec = IntegrationStore().get_binding(bid)
        if rec is None:
            return self._json({"error": "подключение не найдено"}, 404)
        try:
            platform = directory.get_platform(rec.get("platform_key", ""))
        except KeyError:
            return self._json({"error": "тип источника не в каталоге"}, 400)
        from ..integrations import IntegrationBinding
        store = IntegrationStore()
        binding = IntegrationBinding.from_dict(rec)
        now = time.time()
        if not binding.field_map:
            store.append_sync_log(bid, ok=False, error="не заданы поля для импорта", at=now)
            return self._json({"ok": False, "detail": "у подключения не заданы поля "
                               "для импорта — минимизация отбросит все записи. "
                               "Укажите поля при подключении."})
        secret = SecretStore().get(rec.get("credentials_ref", "")) or ""
        transport = build_transport(platform.transport, secret=secret,
                                    endpoint=binding.endpoint)
        if transport is None:
            store.append_sync_log(bid, ok=False, error="push-источник, транспорта нет", at=now)
            return self._json({"ok": False, "detail": "это push-источник (вебхук): "
                               "данные приходят сами, тянуть нечего"})
        try:
            report = IntegrationHub(store=store).sync(binding, transport)
        except Exception as e:
            detail = self._safe_detail(e, "не удалось прочитать источник — проверьте доступ и запрос")
            store.append_sync_log(bid, ok=False, error=detail, at=now)
            return self._json({"ok": False, "detail": detail})
        store.append_sync_log(bid, ok=True, accepted=report.accepted,
                              rejected=report.rejected, note=report.note, at=now)
        if report.accepted and config.industry_default():
            # тот же авто-подхват риск-панели, что у автономного демона --
            # ручная синхронизация не должна вести себя иначе (Фаза F)
            try:
                from ..industry_store import IndustryStore
                IndustryStore().sync_from_ingest(
                    [r.to_dict() for r in report.records], store)
            except Exception:
                pass
        d = report.to_dict()
        d["ok"] = True
        return self._json(d)

    def _autoscan(self, payload):
        """POST /api/autoscan — АВТОНОМНЫЙ анализ без запроса: подключённые данные +
        внешний рынок → сводка тревог и рекомендаций.

        Это второй режим: пользователь не задаёт вопрос, Iki сама берёт всё
        синхронизированное (леджер приёма) и выдаёт, что происходит, что мешает
        развитию, готова ли компания, как ответят конкуренты."""
        if not self._sources_enabled():
            return
        from .. import config
        from ..autoscan import run_autoscan, live_external_provider
        from ..integrations.store import IntegrationStore
        records = IntegrationStore().ingest_log(payload.get("binding_id"))
        external = payload.get("external") if isinstance(payload.get("external"), dict) else None
        # конкурентная разведка (Фаза D) -- реальные упоминания/изменения
        # страниц конкурентов, если подсистема включена (Фаза E: синтез)
        competitor_signals = None
        if config.competitor_intel_default():
            from ..competitors import CompetitorStore, MentionStore, SnapshotStore, recent_signals
            competitor_signals = recent_signals(CompetitorStore(), MentionStore(), SnapshotStore())
        # причинный граф (2700 бизнес-доменов) -- статистические находки
        # (концентрация/узость базы) получают привязку к реальному домену,
        # а не остаются голой статистикой (Фаза F: глубина внутренних данных)
        mechanisms = None
        if config.brain_default():
            from ..brain.stores import MechanismStore
            mechanisms = MechanismStore().load_active()
        # живой внешний контур (мировые новости по приоритетам) — best-effort, fail-safe
        report = run_autoscan(records, external=external,
                              external_provider=live_external_provider,
                              competitor_signals=competitor_signals,
                              mechanisms=mechanisms)
        return self._json(report.to_dict())

    # -- Decision Intelligence: замыкание петли «прогноз → факт» ----------
    def _outcome(self, payload: Dict[str, Any]) -> None:
        """POST /api/outcome — записать фактический исход по прогнозу.

        Факт сверяется с прогнозом по ``prediction_id`` и копится в неэфемерном
        леджере (iki.decision). Инференс его не ждёт — это офлайн-петля обучения.
        """
        from ..decision.model import OutcomeRecord
        from ..decision.store import DecisionStore
        geo = (payload.get("geo") or "").strip()
        pid = (payload.get("prediction_id") or "").strip()
        if not geo or not pid:
            return self._json({"error": "нужны поля 'geo' и 'prediction_id'"}, 400)
        try:
            actual = float(payload.get("actual_yes_rate"))
        except (TypeError, ValueError):
            return self._json(
                {"error": "'actual_yes_rate' должно быть числом в [0;1]"}, 400)
        store = DecisionStore()
        fc = store.find_forecast(geo, pid)
        if fc is None:
            return self._json(
                {"error": "прогноз с таким prediction_id не найден"}, 404)
        rec = OutcomeRecord(
            prediction_id=pid, actual_yes_rate=actual,
            option_key=payload.get("option_key", "base"),
            sample_scope=payload.get("sample_scope", fc.sample_scope),
            actual_n=int(payload.get("actual_n", 0) or 0),
            source=payload.get("source", "manual"))
        store.append_outcome(geo, rec)
        return self._json({"recorded": True, "prediction_id": pid,
                           "error": rec.error, "abs_pct_error": rec.abs_pct_error,
                           "accuracy": store.accuracy_summary(geo, fc.product_ref)})

    # -- Причинный интеллект (Фаза 5): атрибуция + discovery по HTTP ------
    def _explain(self) -> None:
        """GET /api/explain?geo=&prediction_id= — причинная атрибуция прогноза.

        Реконструирует сценарий/продукт/популяцию из леджера по prediction_id
        (как CLI ``iki explain``) и возвращает точное Шепли-разложение эффекта
        по рутам + каналы + контрфактику. Тяжёлая часть — на детерминированной
        подвыборке (≤4000 агентов), поэтому синхронный ответ приемлем.
        """
        from urllib.parse import parse_qs, urlparse
        from ..decision.store import DecisionStore
        from ..population.library import PopulationLibrary
        from ..engine.products import get_product
        from ..models import Scenario
        from ..geo import get_geography
        from ..causal.attribution import attribute
        q = parse_qs(urlparse(self.path).query)
        geo = (q.get("geo", ["UZ"])[0]).upper()
        pid = q.get("prediction_id", [""])[0].strip()
        if not pid:
            return self._json({"error": "нужен параметр 'prediction_id'"}, 400)
        try:
            fc = DecisionStore().find_forecast(geo, pid)
        except Exception as e:
            return self._json({"error": f"ошибка чтения леджера: {e}"}, 500)
        if fc is None:
            return self._json(
                {"error": "прогноз с таким prediction_id не найден"}, 404)
        rv = fc.root_vector
        if not rv:
            return self._json(
                {"error": "у прогноза нет рут-вектора (сделан без причинного "
                          "слоя). Перезапустите анализ с включённым причинным "
                          "анализом.", "no_root_vector": True}, 409)
        try:
            product = get_product(fc.product_ref)
            lv = fc.scenario_levers or {}
            scen = Scenario(product=product.family, product_ref=fc.product_ref,
                            price_change=lv.get("price_change", 0.0),
                            price=lv.get("price", 0.0),
                            payment=lv.get("payment", 0.0),
                            substitutes=lv.get("substitutes", 1.0),
                            features=lv.get("features", {}) or {})
            geo_p = get_geography(geo)
            irm = {r: info[1] for r, info in geo_p.regions.items()}
            agents = PopulationLibrary().get(
                geo, min(fc.sample_size or 40000, 20000), None)
            res = attribute(agents, scen, product, rv, irm)
        except Exception as e:
            return self._json({"error": f"ошибка атрибуции: {e}"}, 500)
        out = res.to_dict()
        out.update({"prediction_id": pid, "geo": geo,
                    "product_ref": fc.product_ref,
                    "decision_class": getattr(fc, "decision_class", None),
                    "factual_roots": rv})
        return self._json(out)

    def _discover(self) -> None:
        """GET /api/discover?geo=&product= — кандидаты причинных рёбер из исходов.

        Read-only срез: НЕ публикует версию (candidate_store=None), чтобы GET был
        идемпотентен. Результат детерминирован при неизменном леджере.
        """
        import time as _t
        from urllib.parse import parse_qs, urlparse
        from ..causal.discovery import discover
        q = parse_qs(urlparse(self.path).query)
        geo = (q.get("geo", ["UZ"])[0]).upper()
        product = q.get("product", ["consumer_credit"])[0]
        try:
            rep = discover(geo, product, now=_t.time(), candidate_store=None)
        except Exception as e:
            return self._json({"error": f"ошибка discovery: {e}"}, 500)
        return self._json(rep.to_dict())

    def _backtest(self) -> None:
        """GET /api/backtest?seed=&markets=&backfill= — доказательный бэктест.

        Оффлайн, детерминированно: точность+честность интервала, снижение ошибки
        обучением, восстановление известной причинной связи. При backfill=1 пишет
        пары прогноз↔факт в леджер (оживляет вкладку «Точность»).
        """
        from urllib.parse import parse_qs, urlparse
        from ..validation.backtest import (run_backtest, backtest_accuracy,
                                            backfill_ledger)
        q = parse_qs(urlparse(self.path).query)
        try:
            seed = int(q.get("seed", ["0"])[0])
            markets = max(4, min(int(q.get("markets", ["10"])[0]), 24))
        except ValueError:
            return self._json({"error": "seed/markets должны быть числами"}, 400)
        do_backfill = q.get("backfill", ["0"])[0] in ("1", "true", "yes")
        try:
            rep = run_backtest(seed=seed, n_markets=markets)
            out = rep.to_dict()
            if do_backfill:
                acc = backtest_accuracy(seed=seed, n_markets=markets)
                out["backfilled_pairs"] = backfill_ledger(acc, geo="UZ")
        except Exception as e:
            return self._json({"error": f"ошибка бэктеста: {e}"}, 500)
        return self._json(out)

    # -- верификация аккаунтов (ТЗ 7.2/12.2): google/telegram/yandex/whatsapp
    def _verify(self, path: str, payload: Dict[str, Any]) -> None:
        provider = path.rsplit("/", 2)[-2] if path.endswith("/request") \
            else path.rsplit("/", 1)[-1]
        if provider not in PROVIDERS:
            return self._json({"error": f"неизвестный способ верификации; "
                                        f"доступны: {', '.join(PROVIDERS)}"}, 404)
        try:
            # WhatsApp: два шага — запрос кода и подтверждение
            if provider == "whatsapp" and path.endswith("/request"):
                self.verifier.whatsapp.request_code(payload.get("phone", ""))
                return self._json({"sent": True})

            if provider == "whatsapp":
                result = self.verifier.whatsapp.verify_code(
                    payload.get("phone", ""), payload.get("code", ""))
            elif provider == "telegram":
                result = self.verifier.telegram.verify(
                    payload.get("data") or payload)
            else:  # google | yandex — обмен кода OAuth
                v = self.verifier.google if provider == "google" \
                    else self.verifier.yandex
                if payload.get("get_url"):
                    return self._json({"authorize_url": v.authorize_url(
                        payload.get("redirect_uri", ""),
                        payload.get("state", ""))})
                result = v.verify_code(payload.get("code", ""),
                                       payload.get("redirect_uri", ""))

            acc_id = payload.get("account_id", "")
            if acc_id:
                acc = self.accounts.get(acc_id)
                self.verifier.apply(acc, result)
                return self._json({"verified": True, "provider": provider,
                                   "subject": result.subject,
                                   "account": acc.to_dict()})
            return self._json({"verified": True, "provider": provider,
                               "subject": result.subject})
        except (VerificationError, AccountError) as e:
            return self._json({"error": str(e)}, 400)

    def _analyze(self, payload: Dict[str, Any]) -> None:
        decision = (payload.get("decision") or "").strip()
        if not decision:
            return self._json({"error": "поле 'decision' обязательно"}, 400)
        if self.audit is not None:
            u = self._current_user()
            self.audit.record(u.display_name if u else "?", "run_analysis",
                             decision[:120])

        # асинхронный режим: мгновенно возвращаем id задачи, фронтенд
        # опрашивает /api/job/{id} — прокси хостинга не успевает оборвать
        if payload.get("async"):
            jid = uuid.uuid4().hex[:12]
            trace: list = _LiveTrace()
            with Handler.jobs_lock:
                Handler.jobs[jid] = {"status": "running", "trace": trace,
                                     "created": time.time()}
            store = self.store
            _console_log(
                f"АНАЛИЗ ЗАПУЩЕН (задача {jid}): "
                f"«{(payload.get('decision') or '')[:70]}» | "
                f"{payload.get('geo', 'UZ')} | {payload.get('tier', 'premium')}")

            def work():
                t0 = time.time()
                try:
                    result, code = _execute_analysis(payload, store, trace)
                except Exception as e:
                    # ни одна ошибка не должна оставить задачу в вечном «running»:
                    # поток мог умереть, а фронт опрашивал бы её бесконечно
                    _console_log(f"[X] СБОЙ ЗАДАЧИ {jid}: {type(e).__name__}: {e}")
                    with Handler.jobs_lock:
                        Handler.jobs[jid] = {
                            "status": "error",
                            "result": {"error": "внутренняя ошибка анализа"},
                            "code": 500, "created": time.time()}
                    return
                took = int(time.time() - t0)
                if code == 200:
                    _console_log(
                        f"АНАЛИЗ ГОТОВ за {took} с: отчёт {result.get('id')} "
                        f"| «да»: {round(result.get('base_yes_rate', 0) * 100, 1)}% "
                        f"| скачать: {result.get('docx_url')}")
                else:
                    _console_log(f"[X] ОШИБКА АНАЛИЗА ({took} с): "
                                 f"{result.get('error')}")
                with Handler.jobs_lock:
                    Handler.jobs[jid] = {
                        "status": "done" if code == 200 else "error",
                        "result": result, "code": code,
                        "created": time.time(),
                    }

            threading.Thread(target=work, daemon=True).start()
            return self._json({"job": jid, "status_url": f"/api/job/{jid}"})

        result, code = _execute_analysis(payload, self.store)
        return self._json(result, code)


def _sweeper(store: ReportStore, interval: int = 3600) -> None:
    while True:
        time.sleep(interval)
        try:
            store.purge_expired()
        except Exception:
            pass


class _DaemonThreadingHTTPServer(ThreadingHTTPServer):
    """`daemon_threads=True` — иначе процесс не завершается по Ctrl+C, пока жив
    хоть один поток-обработчик keep-alive соединения (stdlib-дефолт — False,
    а браузер держит соединение открытым; процесс тогда виснет неопределённо,
    оставаясь на порту после закрытия консоли)."""

    daemon_threads = True
    allow_reuse_address = True   # мгновенный повторный bind после остановки


def serve(host: str = "127.0.0.1", port: int = 8000, *,
          totp_secret: str | None = None, allow_open: bool = False) -> None:
    from .access import AccessControl, resolve_totp_secret
    from .. import config

    store = ReportStore()
    Handler.store = store
    Handler.accounts = AccountManager()
    Handler.verifier = VerificationService()

    from .users import UserStore
    users = UserStore()
    Handler.users = users
    from .audit import AuditLog
    Handler.audit = AuditLog()

    from .access import LoginThrottle
    secret = resolve_totp_secret(totp_secret, config.data_dir())
    Handler.access = AccessControl(secret)
    Handler.throttle = LoginThrottle()

    # предохранитель: не поднимать сервер наружу (не 127.0.0.1) без секрета —
    # иначе платформа (с надзорным контуром) открыта каждому, кто дотянется до порта
    exposed = host not in ("127.0.0.1", "localhost", "::1")
    if exposed and not secret and not allow_open:
        raise SystemExit(
            "ОТКАЗ: сервер слушает сеть (%s), но код доступа не настроен.\n"
            "Задайте IKI_TOTP_SECRET=... (код будет меняться каждые 30с,\n"
            "офис вводит текущий на /login), либо для локальной разработки\n"
            "запустите с --open." % host)

    if secret:
        from . import totp as _totp
        _console_log(f"[вход] текущий код доступа: {_totp.current_code(secret)}"
                    f" (обновится через {_totp.seconds_remaining():.0f}с)")

        def _reprint_code():
            while True:
                time.sleep(_totp.seconds_remaining() + 0.05)
                _console_log(f"[вход] текущий код доступа: {_totp.current_code(secret)}"
                            f" (действует {_totp.DEFAULT_PERIOD}с)")
        threading.Thread(target=_reprint_code, daemon=True).start()

    t = threading.Thread(target=_sweeper, args=(store,), daemon=True)
    t.start()

    events_daemon = None
    if config.events_daemon_default():
        # первая по-настоящему автономная подсистема платформы: без
        # HTTP-запроса пользователя собирает новости, матчит на корень
        # причинного графа, дописывает тактическую рекомендацию к событию
        from ..events import EventStore
        from ..events_daemon import EventsDaemon
        from ..events_recompute import Debouncer, process_new_events
        from ..intake.webfetch import http_get
        from ..decision.store import DecisionStore
        from ..client_profile import ClientProfileStore, resolve_news_sources
        event_store = EventStore()
        debouncer = Debouncer(window_seconds=300.0)
        # профиль клиента может задать свои ленты (интеграция под заказчика,
        # см. client_profile.py) -- пусто -> общий worldnews.DEFAULT_SOURCES
        news_sources = resolve_news_sources(ClientProfileStore().get())

        def _on_new(events_batch):
            try:
                process_new_events(events_batch, event_store, debouncer, DecisionStore())
            except Exception:
                pass   # фон не должен уронить демон на разовой ошибке пересчёта

        events_daemon = EventsDaemon(
            news_sources, fetch_fn=lambda url: http_get(url, timeout=10.0),
            store=event_store,
            on_new_event=lambda ev: _on_new([ev]))
        events_daemon.start(wake_interval=60.0)
        print("[demon] Контур мировых событий запущен (IKI_EVENTS_DAEMON).")

    integrations_daemon = None
    if config.integrations_default() and config.integrations_daemon_default():
        # второй по-настоящему автономный контур: без нажатия «обновить» в
        # интерфейсе сам, по расписанию, подтягивает данные из подключённых
        # клиентом систем (CRM/ERP/склад/аналитика) -- то, что раньше «легко
        # забыть» руководителю. См. iki/integrations_daemon.py.
        from ..integrations_daemon import IntegrationsDaemon
        # риск-панель (industry_store.py) наполняется автоматически из
        # биндингов, помеченных target_object_type="industry_asset"/
        # "industry_supplier" -- глубина внутренних данных (Фаза F), не
        # только ручной ввод формой
        industry_store_for_daemon = None
        if config.industry_default():
            from ..industry_store import IndustryStore
            industry_store_for_daemon = IndustryStore()
        integrations_daemon = IntegrationsDaemon(industry_store=industry_store_for_daemon)
        integrations_daemon.start(wake_interval=300.0)
        print("[demon] Автономная синхронизация интеграций запущена (IKI_INTEGRATIONS_DAEMON).")

    competitors_daemon = None
    if config.competitor_intel_default():
        # третий автономный контур: без участия человека проверяет упоминания
        # занесённых конкурентов в уже собираемой ленте мировых событий и
        # снимает структурные снимки их публичных страниц. См. iki/competitors_daemon.py.
        from ..events import EventStore
        from ..intake.webfetch import http_get
        from ..competitors_daemon import CompetitorsDaemon
        competitors_event_store = EventStore()
        competitors_daemon = CompetitorsDaemon(
            fetch_fn=lambda url: http_get(url, timeout=10.0),
            events_provider=lambda: competitors_event_store.recent(limit=500))
        competitors_daemon.start(wake_interval=3600.0)
        print("[demon] Конкурентная разведка запущена (IKI_COMPETITOR_INTEL).")

    alerts_daemon = None
    if config.alerts_daemon_default():
        # четвёртый автономный контур: периодический пересчёт прогноза/доли
        # рынка/риска (те же функции, что и ручная кнопка «Рассчитать») +
        # алерт на значимое изменение через общую ленту событий; критичные
        # сигналы автономного скана -> ЧЕРНОВИК решения (не исполняется,
        # только предлагается человеку на просмотр). См. iki/alerts_daemon.py.
        from ..alerts_daemon import AlertsDaemon
        from ..client_profile import ClientProfileStore
        from ..decision.store import DecisionStore
        from ..events import EventStore

        def _alerts_product_ref():
            try:
                enabled = ClientProfileStore().get().enabled_products
                return enabled[0] if enabled else ""
            except Exception:
                return ""

        def _alerts_forecast_fn():
            if not config.forecast_default():
                return None
            from ..forecast import forecast_field, forecastable_fields
            from ..integrations.store import IntegrationStore
            istore = IntegrationStore()
            fields = forecastable_fields(istore)
            return {"forecast": forecast_field(istore, fields[0])} if fields else None

        def _alerts_dominance_fn():
            if not config.dominance_default():
                return None
            from ..dominance import path_to_dominance, resolve_base_price
            from ..integrations.store import IntegrationStore
            real_firms = None
            if config.competitor_intel_default():
                from ..autoscan import real_competitor_firms
                from ..competitors import CompetitorStore, MentionStore, SnapshotStore, recent_signals
                sigs = recent_signals(CompetitorStore(), MentionStore(), SnapshotStore())
                real_firms = real_competitor_firms(sigs) or None
            base_price, base_price_source = None, None
            if config.integrations_default():
                base_price, base_price_source = resolve_base_price(IntegrationStore().ingest_log())
            return path_to_dominance(product_ref=_alerts_product_ref() or None,
                                     real_firms=real_firms, forecast=_alerts_forecast_fn(),
                                     base_price=base_price, base_price_source=base_price_source)

        def _alerts_resilience_fn():
            if not config.industry_default():
                return None
            from ..industry.predict import resilience
            from ..industry_store import IndustryStore
            istore = IndustryStore()
            assets, suppliers = istore.all_assets(), istore.all_suppliers()
            if not (assets or suppliers):
                return None
            return resilience(assets, suppliers, asset_histories=istore.all_asset_history())

        def _alerts_autoscan_fn():
            from ..autoscan import live_external_provider, run_autoscan
            from ..integrations.store import IntegrationStore
            records = IntegrationStore().ingest_log()
            competitor_signals = None
            if config.competitor_intel_default():
                from ..competitors import CompetitorStore, MentionStore, SnapshotStore, recent_signals
                competitor_signals = recent_signals(CompetitorStore(), MentionStore(), SnapshotStore())
            mechanisms = None
            if config.brain_default():
                from ..brain.stores import MechanismStore
                mechanisms = MechanismStore().load_active()
            return run_autoscan(records, external_provider=live_external_provider,
                                competitor_signals=competitor_signals, mechanisms=mechanisms)

        alerts_daemon = AlertsDaemon(
            event_store=EventStore(), decision_store=DecisionStore(),
            forecast_fn=_alerts_forecast_fn, dominance_fn=_alerts_dominance_fn,
            resilience_fn=_alerts_resilience_fn, autoscan_fn=_alerts_autoscan_fn,
            product_ref=_alerts_product_ref())
        alerts_daemon.start(wake_interval=900.0)
        print("[demon] Автономные алерты + черновики решений запущены (IKI_ALERTS_DAEMON).")

    telemetry_daemon = None
    if config.telemetry_default():
        # пятый автономный контур: собирает НОВЫЕ закрытые пары прогноз↔факт
        # в анонимизированную локальную очередь «прогноз↔факт↔причина» --
        # передачи на сервер компании здесь ещё нет (см. iki/telemetry_daemon.py).
        from ..telemetry_daemon import TelemetryDaemon
        telemetry_daemon = TelemetryDaemon()
        telemetry_daemon.start(wake_interval=1800.0)
        print("[demon] Сборка обучающего сигнала прогноз-факт-причина запущена (IKI_TELEMETRY).")

    httpd = _DaemonThreadingHTTPServer((host, port), Handler)

    license_daemon = None
    if config.license_daemon_default():
        # шестой автономный контур: первая линия защиты от неавторизованного
        # использования копии платформы. По умолчанию check_fn не задан ->
        # честная заглушка UNREACHABLE (сервера лицензий физически ещё нет),
        # что НИКОГДА само по себе не останавливает платформу -- см.
        # iki/license_daemon.py про три состояния. Останавливает только
        # ЯВНЫЙ REVOKED, и даже тогда -- мягкая остановка приёма новых
        # запросов (httpd.shutdown), не стирание файлов/данных клиента.
        from ..license_daemon import LicenseDaemon
        import os as _os

        def _on_revoked(status):
            _console_log(f"[лицензия] ОТОЗВАНА сервером компании: {status.reason} "
                        "— платформа останавливает приём новых запросов.")
            threading.Thread(target=httpd.shutdown, daemon=True).start()

        license_daemon = LicenseDaemon(
            license_key=_os.environ.get("IKI_LICENSE_KEY", ""),
            on_revoked=_on_revoked)
        license_daemon.start(wake_interval=3600.0)
        Handler.license_daemon = license_daemon
        print("[demon] Проверка лицензии запущена (IKI_LICENSE_DAEMON).")

    gate = "вход по имени + коду доступа" if secret else "вход выключен (гейт не настроен)"
    print(f"Iki API + веб-UI: http://{host}:{port}  [{gate}]")
    print("Ctrl+C для остановки. Просроченные отчёты удаляются автоматически (48ч).")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        print("\nОстановлено.")
        if events_daemon is not None:
            events_daemon.stop()
        if integrations_daemon is not None:
            integrations_daemon.stop()
        if competitors_daemon is not None:
            competitors_daemon.stop()
        if alerts_daemon is not None:
            alerts_daemon.stop()
        if telemetry_daemon is not None:
            telemetry_daemon.stop()
        if license_daemon is not None:
            license_daemon.stop()
        httpd.shutdown()
        httpd.server_close()   # освобождает порт сразу, а не после сборки мусора
