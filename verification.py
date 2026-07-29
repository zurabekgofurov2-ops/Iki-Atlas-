"""Верификация аккаунтов (ТЗ 7.2/12.2) — Google, Telegram, Яндекс, WhatsApp.

Бесплатный тариф требует верификации аккаунта — защита от бесконечных
бесплатных отчётов через новые аккаунты. Поддерживаются четыре способа:

* **Google** — OAuth 2.0 (authorization code): обмен кода на токен и чтение
  подтверждённого e-mail из userinfo;
* **Яндекс** — OAuth 2.0 (oauth.yandex.ru + login.yandex.ru/info);
* **Telegram** — Login Widget: криптографическая проверка подписи данных
  HMAC-SHA256 ключом sha256(bot_token) — полностью офлайн, сети не требует;
* **WhatsApp** — одноразовый код (OTP) на номер через WhatsApp Business API
  (отправитель подключаемый), подтверждение кода с TTL и лимитом попыток.

Секреты — из переменных окружения (IKI_GOOGLE_CLIENT_ID/SECRET,
IKI_YANDEX_CLIENT_ID/SECRET, IKI_TELEGRAM_BOT_TOKEN, IKI_WHATSAPP_TOKEN,
IKI_WHATSAPP_PHONE_ID). HTTP-транспорт инъецируется — тесты работают без сети.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional

from .accounts import Account

#: допустимая давность подписи Telegram Login (сек)
TELEGRAM_AUTH_TTL = 24 * 3600
#: время жизни WhatsApp-кода (сек) и лимит попыток
WHATSAPP_CODE_TTL = 300
WHATSAPP_MAX_ATTEMPTS = 5

PROVIDERS = ("google", "telegram", "yandex", "whatsapp")


class VerificationError(Exception):
    """Верификация не пройдена (подпись, код, токен, конфигурация)."""


@dataclass
class VerificationResult:
    ok: bool
    provider: str
    subject: str = ""  # e-mail / телефон / telegram id
    details: Dict[str, Any] = field(default_factory=dict)


def _http_post_form(url: str, data: Dict[str, str],
                    timeout: float = 10.0) -> Dict[str, Any]:
    body = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(url, data=body, headers={
        "Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _http_get_json(url: str, headers: Dict[str, str],
                   timeout: float = 10.0) -> Dict[str, Any]:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


# ==========================================================================
# OAuth 2.0: Google и Яндекс (authorization code flow)
# ==========================================================================
@dataclass
class OAuthConfig:
    provider: str
    auth_url: str
    token_url: str
    userinfo_url: str
    scope: str
    client_id_env: str
    client_secret_env: str
    email_field: str


_GOOGLE = OAuthConfig(
    provider="google",
    auth_url="https://accounts.google.com/o/oauth2/v2/auth",
    token_url="https://oauth2.googleapis.com/token",
    userinfo_url="https://openidconnect.googleapis.com/v1/userinfo",
    scope="openid email",
    client_id_env="IKI_GOOGLE_CLIENT_ID",
    client_secret_env="IKI_GOOGLE_CLIENT_SECRET",
    email_field="email",
)

_YANDEX = OAuthConfig(
    provider="yandex",
    auth_url="https://oauth.yandex.ru/authorize",
    token_url="https://oauth.yandex.ru/token",
    userinfo_url="https://login.yandex.ru/info?format=json",
    scope="login:email",
    client_id_env="IKI_YANDEX_CLIENT_ID",
    client_secret_env="IKI_YANDEX_CLIENT_SECRET",
    email_field="default_email",
)


class OAuthVerifier:
    """Верификация через OAuth-провайдера (Google/Яндекс).

    :param post_form / get_json: инъекция HTTP для тестов без сети.
    """

    def __init__(self, cfg: OAuthConfig,
                 post_form: Callable = _http_post_form,
                 get_json: Callable = _http_get_json):
        self.cfg = cfg
        self._post = post_form
        self._get = get_json

    def _client(self) -> tuple:
        cid = os.environ.get(self.cfg.client_id_env, "")
        secret = os.environ.get(self.cfg.client_secret_env, "")
        if not cid or not secret:
            raise VerificationError(
                f"{self.cfg.provider}: не настроены {self.cfg.client_id_env}/"
                f"{self.cfg.client_secret_env} (регистрация приложения у "
                f"провайдера).")
        return cid, secret

    def authorize_url(self, redirect_uri: str, state: str = "") -> str:
        """Ссылка, на которую фронтенд отправляет пользователя."""
        cid, _ = self._client()
        q = {"response_type": "code", "client_id": cid,
             "redirect_uri": redirect_uri, "scope": self.cfg.scope}
        if state:
            q["state"] = state
        return self.cfg.auth_url + "?" + urllib.parse.urlencode(q)

    def verify_code(self, code: str, redirect_uri: str) -> VerificationResult:
        """Обменять код на токен и получить подтверждённый e-mail."""
        cid, secret = self._client()
        tok = self._post(self.cfg.token_url, {
            "grant_type": "authorization_code", "code": code,
            "client_id": cid, "client_secret": secret,
            "redirect_uri": redirect_uri,
        })
        access = tok.get("access_token")
        if not access:
            raise VerificationError(
                f"{self.cfg.provider}: провайдер не вернул access_token "
                f"({tok.get('error', 'нет ответа')}).")
        info = self._get(self.cfg.userinfo_url,
                         {"Authorization": f"Bearer {access}"})
        email = info.get(self.cfg.email_field, "")
        if not email:
            raise VerificationError(
                f"{self.cfg.provider}: у аккаунта нет подтверждённого e-mail.")
        return VerificationResult(True, self.cfg.provider, subject=email,
                                  details={"email": email})


def google_verifier(**kw) -> OAuthVerifier:
    return OAuthVerifier(_GOOGLE, **kw)


def yandex_verifier(**kw) -> OAuthVerifier:
    return OAuthVerifier(_YANDEX, **kw)


# ==========================================================================
# Telegram Login Widget — офлайн-проверка подписи
# ==========================================================================
class TelegramVerifier:
    """Проверка данных Telegram Login Widget (core.telegram.org/widgets/login).

    Подпись: hash = HMAC_SHA256(data_check_string, sha256(bot_token)).
    Никакой сети — чистая криптография.
    """

    def __init__(self, bot_token: Optional[str] = None,
                 now: Callable[[], float] = time.time):
        self._token = bot_token
        self._now = now

    def _bot_token(self) -> str:
        token = self._token or os.environ.get("IKI_TELEGRAM_BOT_TOKEN", "")
        if not token:
            raise VerificationError(
                "telegram: не настроен IKI_TELEGRAM_BOT_TOKEN (токен бота).")
        return token

    def verify(self, payload: Dict[str, Any]) -> VerificationResult:
        data = {k: str(v) for k, v in payload.items() if k != "hash"}
        their_hash = str(payload.get("hash", ""))
        if not their_hash or "id" not in data:
            raise VerificationError("telegram: неполные данные виджета.")

        check_string = "\n".join(f"{k}={data[k]}" for k in sorted(data))
        secret = hashlib.sha256(self._bot_token().encode()).digest()
        expected = hmac.new(secret, check_string.encode(),
                            hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, their_hash):
            raise VerificationError("telegram: подпись данных не сходится — "
                                    "данные подделаны или битые.")

        auth_date = float(data.get("auth_date", 0) or 0)
        if self._now() - auth_date > TELEGRAM_AUTH_TTL:
            raise VerificationError("telegram: подпись устарела (>24ч) — "
                                    "войдите через виджет заново.")

        subject = data.get("username") or f"id{data['id']}"
        return VerificationResult(True, "telegram", subject=subject,
                                  details={"telegram_id": data["id"]})


# ==========================================================================
# WhatsApp — одноразовый код через WhatsApp Business API
# ==========================================================================
def _send_whatsapp_cloud(phone: str, text: str) -> None:
    """Отправка сообщения через WhatsApp Business Cloud API (Meta Graph)."""
    token = os.environ.get("IKI_WHATSAPP_TOKEN", "")
    phone_id = os.environ.get("IKI_WHATSAPP_PHONE_ID", "")
    if not token or not phone_id:
        raise VerificationError(
            "whatsapp: не настроены IKI_WHATSAPP_TOKEN/IKI_WHATSAPP_PHONE_ID "
            "(WhatsApp Business API).")
    url = f"https://graph.facebook.com/v20.0/{phone_id}/messages"
    body = json.dumps({"messaging_product": "whatsapp", "to": phone,
                       "type": "text", "text": {"body": text}}).encode()
    req = urllib.request.Request(url, data=body, headers={
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        r.read()


class WhatsAppVerifier:
    """OTP-верификация номера через WhatsApp.

    :param sender: функция отправки (phone, text) — по умолчанию Cloud API;
        в тестах подменяется, коды перехватываются.
    """

    def __init__(self, sender: Callable[[str, str], None] = _send_whatsapp_cloud,
                 now: Callable[[], float] = time.time):
        self._sender = sender
        self._now = now
        self._pending: Dict[str, Dict[str, Any]] = {}  # phone -> {code, ts, tries}

    def request_code(self, phone: str) -> None:
        phone = phone.strip()
        if not phone or len([c for c in phone if c.isdigit()]) < 9:
            raise VerificationError("whatsapp: некорректный номер телефона.")
        code = f"{secrets.randbelow(1_000_000):06d}"
        self._pending[phone] = {"code": code, "ts": self._now(), "tries": 0}
        self._sender(phone, f"Iki: код подтверждения {code}. "
                            f"Никому его не сообщайте.")

    def verify_code(self, phone: str, code: str) -> VerificationResult:
        entry = self._pending.get(phone.strip())
        if entry is None:
            raise VerificationError("whatsapp: код не запрашивался — "
                                    "запросите код сначала.")
        if self._now() - entry["ts"] > WHATSAPP_CODE_TTL:
            del self._pending[phone.strip()]
            raise VerificationError("whatsapp: код истёк — запросите новый.")
        entry["tries"] += 1
        if entry["tries"] > WHATSAPP_MAX_ATTEMPTS:
            del self._pending[phone.strip()]
            raise VerificationError("whatsapp: превышен лимит попыток — "
                                    "запросите новый код.")
        if not hmac.compare_digest(entry["code"], str(code).strip()):
            raise VerificationError("whatsapp: неверный код.")
        del self._pending[phone.strip()]
        return VerificationResult(True, "whatsapp", subject=phone.strip(),
                                  details={"phone": phone.strip()})


# ==========================================================================
# Сервис: применяет результат верификации к аккаунту
# ==========================================================================
class VerificationService:
    """Единая точка верификации аккаунтов всеми способами."""

    def __init__(self,
                 google: Optional[OAuthVerifier] = None,
                 yandex: Optional[OAuthVerifier] = None,
                 telegram: Optional[TelegramVerifier] = None,
                 whatsapp: Optional[WhatsAppVerifier] = None):
        self.google = google or google_verifier()
        self.yandex = yandex or yandex_verifier()
        self.telegram = telegram or TelegramVerifier()
        self.whatsapp = whatsapp or WhatsAppVerifier()

    def apply(self, account: Account,
              result: VerificationResult) -> Account:
        """Пометить аккаунт верифицированным (ТЗ 7.2)."""
        if not result.ok:
            raise VerificationError(f"{result.provider}: верификация не "
                                    f"пройдена.")
        account.verified = True
        account.verified_via = result.provider
        account.verified_subject = result.subject
        return account
