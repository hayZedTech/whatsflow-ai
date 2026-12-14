import hashlib
import hmac
import json
from unittest.mock import patch
from fastapi.testclient import TestClient
from api import app

client = TestClient(app)


def test_health_check():
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


def test_simulate_chat_validation_error():
    # Empty message should be rejected with HTTP 422 before hitting Gemini
    res = client.post("/api/v1/chat/simulate", json={"business_id": 1, "customer_phone": "+2348011112222", "message": ""})
    assert res.status_code == 422


def test_simulate_chat_order_capture():
    mock_reply = {
        "business_id": 1,
        "customer_phone": "+2348011112222",
        "reply": "Order #10 confirmed!",
        "created_at": "2026-12-03T07:00:00+00:00",
        "order_created": {
            "order_id": 10,
            "customer_name": "Ada Obi",
            "item_summary": "1x AirPods Pro 2",
            "amount_ngn": 320000.0,
            "payment_status": "pending",
            "payment_url": None,
        },
    }
    with patch("api.handle_whatsapp_message", return_value=mock_reply):
        res = client.post(
            "/api/v1/chat/simulate",
            json={"business_id": 1, "customer_phone": "+2348011112222", "message": "I want AirPods Pro 2, my name is Ada Obi"},
        )
    assert res.status_code == 200
    body = res.json()
    assert body["order_created"]["order_id"] == 10
    assert body["order_created"]["amount_ngn"] == 320000.0


def test_whatsapp_webhook_verify_success():
    res = client.get(
        "/webhook/whatsapp",
        params={"hub.mode": "subscribe", "hub.verify_token": "whatsflow_verify_123", "hub.challenge": "987654"},
    )
    assert res.status_code == 200
    assert res.text == "987654"


def test_whatsapp_webhook_verify_invalid_token():
    res = client.get(
        "/webhook/whatsapp",
        params={"hub.mode": "subscribe", "hub.verify_token": "wrong_token", "hub.challenge": "987654"},
    )
    assert res.status_code == 403


def test_paystack_webhook_rejects_bad_signature(monkeypatch):
    monkeypatch.setenv("PAYSTACK_SECRET_KEY", "sk_test_secret_123")
    raw = json.dumps({"event": "charge.success", "data": {"metadata": {"order_id": 1}}}).encode("utf-8")
    res = client.post("/webhook/paystack", content=raw, headers={"x-paystack-signature": "invalid_sig"})
    assert res.status_code == 401


def test_paystack_webhook_marks_order_paid(monkeypatch):
    secret = "sk_test_secret_123"
    monkeypatch.setenv("PAYSTACK_SECRET_KEY", secret)
    raw = json.dumps({"event": "charge.success", "data": {"metadata": {"order_id": 2}}}).encode("utf-8")
    valid_sig = hmac.new(secret.encode("utf-8"), raw, hashlib.sha512).hexdigest()

    mock_paid = {
        "order_id": 2,
        "business_id": 1,
        "customer_phone": "+2348072178062",
        "customer_name": "John Doe",
        "item_summary": "iPhone 15 Pro 256GB",
        "amount_ngn": 1450000.0,
        "business_name": "HayZed Gadgets Lagos",
        "whatsapp_phone_id": "demo-phone-001",
    }
    with patch("api.mark_order_paid_from_paystack", return_value=mock_paid), \
         patch("api.save_message", return_value="2026-12-03T07:05:00+00:00"), \
         patch("api.send_whatsapp_cloud_reply", return_value=True):
        res = client.post(
            "/webhook/paystack",
            content=raw,
            headers={"x-paystack-signature": valid_sig, "Content-Type": "application/json"},
        )
    assert res.status_code == 200
    assert res.json() == {"status": "paid", "order_id": 2, "receipt_sent": True}


def test_twilio_webhook_returns_twiml():
    mock_reply = {
        "business_id": 1,
        "customer_phone": "+2348072178062",
        "reply": "AirPods Pro 2 is NGN 320,000 & delivery is NGN 5,000.",
        "created_at": "2026-12-03T20:00:00+00:00",
        "order_created": None,
    }
    with patch("api.handle_whatsapp_message", return_value=mock_reply):
        res = client.post(
            "/webhook/twilio",
            data={"From": "whatsapp:+2348072178062", "To": "whatsapp:+14155238886", "Body": "How much is AirPods?"},
        )
    assert res.status_code == 200
    assert "application/xml" in res.headers["content-type"]
    assert "<Message>AirPods Pro 2 is NGN 320,000 &amp; delivery is NGN 5,000.</Message>" in res.text


def test_flutterwave_webhook_rejects_bad_hash(monkeypatch):
    monkeypatch.setenv("FLUTTERWAVE_WEBHOOK_HASH", "flw_secret_hash_999")
    res = client.post(
        "/webhook/flutterwave",
        json={"event": "charge.completed", "data": {"status": "successful", "tx_ref": "WF-1-2-999"}},
        headers={"verif-hash": "wrong_hash"},
    )
    assert res.status_code == 401


def test_flutterwave_webhook_marks_order_paid(monkeypatch):
    monkeypatch.setenv("FLUTTERWAVE_WEBHOOK_HASH", "flw_secret_hash_999")
    mock_paid = {
        "order_id": 2,
        "business_id": 1,
        "customer_phone": "+2348072178062",
        "customer_name": "John Doe",
        "item_summary": "iPhone 15 Pro 256GB",
        "amount_ngn": 1450000.0,
        "business_name": "HayZed Gadgets Lagos",
        "whatsapp_phone_id": "demo-phone-001",
    }
    with patch("api.mark_order_paid_from_paystack", return_value=mock_paid), \
         patch("api.save_message", return_value="2026-12-04T22:00:00+00:00"), \
         patch("api.send_whatsapp_cloud_reply", return_value=True):
        res = client.post(
            "/webhook/flutterwave",
            json={"event": "charge.completed", "data": {"status": "successful", "tx_ref": "WF-1-2-1700000"}},
            headers={"verif-hash": "flw_secret_hash_999"},
        )
    assert res.status_code == 200
    assert res.json() == {"status": "paid", "provider": "flutterwave", "order_id": 2, "receipt_sent": True}


def test_private_mode_blocks_owner_endpoints_and_demo(monkeypatch):
    monkeypatch.setenv("OWNER_PASSCODE", "4829")
    monkeypatch.setenv("APP_MODE", "private")

    st = client.get("/api/v1/auth/status")
    assert st.status_code == 200
    assert st.json()["app_mode"] == "private"
    assert st.json()["authenticated"] is False

    for method, path in [
        ("get", "/api/v1/businesses"),
        ("get", "/api/v1/businesses/1/orders"),
        ("post", "/api/v1/chat/simulate"),
        ("delete", "/api/v1/orders/1"),
    ]:
        if method == "post":
            resp = client.post(path, json={"business_id": 1, "customer_phone": "+2348011112222", "message": "hi"})
        elif method == "delete":
            resp = client.delete(path)
        else:
            resp = client.get(path)
        assert resp.status_code == 401, f"Expected 401 on {method} {path}, got {resp.status_code}"

    demo_res = client.post("/api/v1/demo/chat", json={"message": "How much are earbuds?"})
    assert demo_res.status_code == 403


def test_owner_passcode_login_and_unlock(monkeypatch):
    import auth

    auth._login_attempts.clear()
    monkeypatch.setenv("OWNER_PASSCODE", "9042")
    monkeypatch.setenv("APP_MODE", "demo")

    bad = client.post("/api/v1/auth/login", json={"passcode": "0000"})
    assert bad.status_code == 401

    ok = client.post("/api/v1/auth/login", json={"passcode": "9042"})
    assert ok.status_code == 200
    token = ok.json()["token"]
    assert token

    st = client.get("/api/v1/auth/status", headers={"Authorization": f"Bearer {token}"})
    assert st.status_code == 200
    assert st.json()["authenticated"] is True


def test_demo_sandbox_chat_works_without_touching_owner_db(monkeypatch):
    import auth

    auth._demo_requests.clear()
    monkeypatch.setenv("OWNER_PASSCODE", "9042")
    monkeypatch.setenv("APP_MODE", "demo")

    mock_demo = {
        "reply": "Wireless Earbuds Pro is NGN 85,000 and Lagos delivery is NGN 4,000.",
        "order_created": None,
        "sandbox": True,
    }
    with patch("api.handle_demo_whatsapp_message", return_value=mock_demo):
        res = client.post("/api/v1/demo/chat", json={"message": "How much are earbuds?"})
    assert res.status_code == 200
    assert res.json()["sandbox"] is True
    assert "85,000" in res.json()["reply"]


def test_whatsapp_webhook_rejects_bad_signature(monkeypatch):
    monkeypatch.setenv("WHATSAPP_APP_SECRET", "meta_secret_abc")
    res = client.post(
        "/webhook/whatsapp",
        json={"entry": []},
        headers={"X-Hub-Signature-256": "sha256=deadbeef"},
    )
    assert res.status_code == 401


def test_twilio_webhook_rejects_bad_signature(monkeypatch):
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "twilio_secret_xyz")
    res = client.post(
        "/webhook/twilio",
        data={"From": "whatsapp:+2348072178062", "To": "whatsapp:+14155238886", "Body": "Hi"},
        headers={"X-Twilio-Signature": "bad_sig"},
    )
    assert res.status_code == 401


def test_normalize_phone_merges_plus_and_plain_digits():
    from db import normalize_phone

    assert normalize_phone("2348072178062") == "+2348072178062"
    assert normalize_phone("+234 807 217 8062") == "+2348072178062"


def test_whatsapp_voice_note_transcription_and_reply(monkeypatch):
    monkeypatch.delenv("WHATSAPP_APP_SECRET", raising=False)
    monkeypatch.delenv("META_APP_SECRET", raising=False)

    payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "metadata": {"phone_number_id": "1555260094339049"},
                            "messages": [
                                {
                                    "from": "2348072178062",
                                    "type": "audio",
                                    "audio": {"id": "media_audio_123"},
                                }
                            ],
                        }
                    }
                ]
            }
        ]
    }

    mock_reply = {
        "business_id": 1,
        "customer_phone": "+2348072178062",
        "reply": "AirPods Pro 2nd Gen is NGN 320,000.",
        "created_at": "2026-12-14T22:00:00+00:00",
        "order_created": None,
    }
    with patch("api.get_conn") as mock_conn, \
         patch("api.download_whatsapp_media", return_value=(b"OggSfake", "audio/ogg")), \
         patch("api.transcribe_whatsapp_audio", return_value="How much is AirPods Pro?"), \
         patch("api.is_chat_ai_paused", return_value=False), \
         patch("api.handle_whatsapp_message", return_value=mock_reply) as mock_handle, \
         patch("api.send_whatsapp_cloud_reply", return_value=True):
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.return_value = (1,)
        res = client.post("/webhook/whatsapp", json=payload)

    assert res.status_code == 200
    assert res.json()["status"] == "processed"
    mock_handle.assert_called_once_with(1, "+2348072178062", "[Voice Note]: How much is AirPods Pro?")


def test_whatsapp_webhook_skips_ai_when_paused(monkeypatch):
    monkeypatch.delenv("WHATSAPP_APP_SECRET", raising=False)
    monkeypatch.delenv("META_APP_SECRET", raising=False)

    payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "metadata": {"phone_number_id": "1555260094339049"},
                            "messages": [
                                {
                                    "from": "2348072178062",
                                    "type": "text",
                                    "text": {"body": "Hello boss"},
                                }
                            ],
                        }
                    }
                ]
            }
        ]
    }

    with patch("api.get_conn") as mock_conn, \
         patch("api.is_chat_ai_paused", return_value=True), \
         patch("api.save_message", return_value="2026-12-14T22:05:00+00:00") as mock_save, \
         patch("api.handle_whatsapp_message") as mock_handle:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.return_value = (1,)
        res = client.post("/webhook/whatsapp", json=payload)

    assert res.status_code == 200
    assert res.json() == {"status": "saved_ai_paused"}
    mock_save.assert_called_once_with(1, "+2348072178062", "user", "Hello boss")
    mock_handle.assert_not_called()


