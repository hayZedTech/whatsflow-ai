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
