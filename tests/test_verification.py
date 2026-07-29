"""Тесты верификации аккаунтов: Google, Telegram, Яндекс, WhatsApp (ТЗ 7.2)."""

import hashlib
import hmac
import os
import time
import unittest


def setUpModule():
    os.environ["IKI_ANALYST"] = "offline"


BOT_TOKEN = "12345:TEST_BOT_TOKEN"


def _tg_payload(bot_token=BOT_TOKEN, auth_date=None, **over):
    """Собрать корректно подписанные данные Telegram Login Widget."""
    data = {"id": "777000", "first_name": "Test", "username": "testuser",
            "auth_date": str(int(auth_date or time.time()))}
    data.update({k: str(v) for k, v in over.items()})
    check = "\n".join(f"{k}={data[k]}" for k in sorted(data))
    secret = hashlib.sha256(bot_token.encode()).digest()
    data["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return data


class TestTelegram(unittest.TestCase):

    def test_valid_signature_passes(self):
        from iki.verification import TelegramVerifier
        v = TelegramVerifier(bot_token=BOT_TOKEN)
        res = v.verify(_tg_payload())
        self.assertTrue(res.ok)
        self.assertEqual(res.provider, "telegram")
        self.assertEqual(res.subject, "testuser")

    def test_tampered_data_rejected(self):
        from iki.verification import TelegramVerifier, VerificationError
        v = TelegramVerifier(bot_token=BOT_TOKEN)
        payload = _tg_payload()
        payload["id"] = "999999"  # подмена после подписи
        with self.assertRaises(VerificationError):
            v.verify(payload)

    def test_wrong_bot_token_rejected(self):
        from iki.verification import TelegramVerifier, VerificationError
        v = TelegramVerifier(bot_token="другой:токен")
        with self.assertRaises(VerificationError):
            v.verify(_tg_payload())

    def test_stale_auth_rejected(self):
        from iki.verification import TelegramVerifier, VerificationError
        v = TelegramVerifier(bot_token=BOT_TOKEN)
        old = _tg_payload(auth_date=time.time() - 100_000)
        with self.assertRaises(VerificationError):
            v.verify(old)


class TestWhatsApp(unittest.TestCase):

    def _verifier(self):
        from iki.verification import WhatsAppVerifier
        sent = {}
        v = WhatsAppVerifier(sender=lambda phone, text: sent.update(
            {"phone": phone, "text": text}))
        return v, sent

    def test_otp_roundtrip(self):
        v, sent = self._verifier()
        v.request_code("+998901234567")
        code = "".join(c for c in sent["text"] if c.isdigit())[:6]
        res = v.verify_code("+998901234567", code)
        self.assertTrue(res.ok)
        self.assertEqual(res.provider, "whatsapp")

    def test_wrong_code_rejected(self):
        from iki.verification import VerificationError
        v, _ = self._verifier()
        v.request_code("+998901234567")
        with self.assertRaises(VerificationError):
            v.verify_code("+998901234567", "000000")

    def test_expired_code_rejected(self):
        from iki.verification import (WHATSAPP_CODE_TTL, VerificationError,
                                      WhatsAppVerifier)
        clock = [1000.0]
        sent = {}
        v = WhatsAppVerifier(sender=lambda p, t: sent.update({"t": t}),
                             now=lambda: clock[0])
        v.request_code("+998901234567")
        code = "".join(c for c in sent["t"] if c.isdigit())[:6]
        clock[0] += WHATSAPP_CODE_TTL + 1
        with self.assertRaises(VerificationError):
            v.verify_code("+998901234567", code)

    def test_attempt_limit(self):
        from iki.verification import (WHATSAPP_MAX_ATTEMPTS,
                                      VerificationError)
        v, sent = self._verifier()
        v.request_code("+998901234567")
        for _ in range(WHATSAPP_MAX_ATTEMPTS):
            try:
                v.verify_code("+998901234567", "999999")
            except VerificationError:
                pass
        code = "".join(c for c in sent["text"] if c.isdigit())[:6]
        with self.assertRaises(VerificationError):
            v.verify_code("+998901234567", code)  # лимит исчерпан


class TestOAuth(unittest.TestCase):

    def _verifier(self, provider="google"):
        from iki.verification import google_verifier, yandex_verifier
        os.environ["IKI_GOOGLE_CLIENT_ID"] = "cid"
        os.environ["IKI_GOOGLE_CLIENT_SECRET"] = "sec"
        os.environ["IKI_YANDEX_CLIENT_ID"] = "cid"
        os.environ["IKI_YANDEX_CLIENT_SECRET"] = "sec"
        calls = {}

        def post_form(url, data, timeout=10.0):
            calls["token_url"] = url
            calls["code"] = data.get("code")
            return {"access_token": "tok123"}

        def get_json(url, headers, timeout=10.0):
            calls["userinfo_url"] = url
            calls["auth"] = headers.get("Authorization")
            return ({"email": "user@gmail.com"} if provider == "google"
                    else {"default_email": "user@yandex.ru"})

        mk = google_verifier if provider == "google" else yandex_verifier
        return mk(post_form=post_form, get_json=get_json), calls

    def test_google_code_exchange(self):
        v, calls = self._verifier("google")
        res = v.verify_code("authcode", "http://localhost/cb")
        self.assertTrue(res.ok)
        self.assertEqual(res.subject, "user@gmail.com")
        self.assertIn("googleapis", calls["token_url"])
        self.assertEqual(calls["auth"], "Bearer tok123")

    def test_yandex_code_exchange(self):
        v, calls = self._verifier("yandex")
        res = v.verify_code("authcode", "http://localhost/cb")
        self.assertTrue(res.ok)
        self.assertEqual(res.subject, "user@yandex.ru")
        self.assertIn("yandex", calls["token_url"])

    def test_authorize_url(self):
        v, _ = self._verifier("google")
        url = v.authorize_url("http://localhost/cb", state="s1")
        self.assertIn("accounts.google.com", url)
        self.assertIn("client_id=cid", url)
        self.assertIn("state=s1", url)

    def test_missing_config_raises(self):
        from iki.verification import VerificationError, google_verifier
        os.environ.pop("IKI_GOOGLE_CLIENT_ID", None)
        os.environ.pop("IKI_GOOGLE_CLIENT_SECRET", None)
        with self.assertRaises(VerificationError):
            google_verifier().verify_code("c", "r")


class TestAccountIntegration(unittest.TestCase):

    def test_free_tier_unlocked_after_verification(self):
        from iki.accounts import AccountManager, check_entitlement
        from iki.verification import TelegramVerifier, VerificationService
        mgr = AccountManager()
        acc = mgr.create(tier="free", country_code="UZ")
        # до верификации free заблокирован (ТЗ 7.2)
        self.assertFalse(check_entitlement(acc).allowed)

        svc = VerificationService(telegram=TelegramVerifier(bot_token=BOT_TOKEN))
        res = svc.telegram.verify(_tg_payload())
        svc.apply(acc, res)

        self.assertTrue(acc.verified)
        self.assertEqual(acc.verified_via, "telegram")
        self.assertEqual(acc.verified_subject, "testuser")
        self.assertTrue(check_entitlement(acc).allowed)

    def test_all_four_providers_supported(self):
        from iki.verification import PROVIDERS
        self.assertEqual(set(PROVIDERS),
                         {"google", "telegram", "yandex", "whatsapp"})


if __name__ == "__main__":
    unittest.main()
