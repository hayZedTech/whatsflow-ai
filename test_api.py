import hashlib
import hmac
import json
from unittest.mock import patch
import pytest
from fastapi.testclient import TestClient
from api import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def _clear_owner_passcode_by_default(monkeypatch):
    monkeypatch.delenv("OWNER_PASSCODE", raising=False)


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
    with patch("api.get_conn"), \
         patch("api.is_chat_ai_paused", return_value=False), \
         patch("api.handle_whatsapp_message", return_value=mock_reply):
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
    with patch("api.get_conn"), \
         patch("api.is_chat_ai_paused", return_value=False), \
         patch("api.handle_whatsapp_message", return_value=mock_reply):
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
    assert res.json()["status"] == "accepted"
    mock_handle.assert_called_once_with(
        1,
        "+2348072178062",
        "[Voice Note]: How much is AirPods Pro?",
        media_data=b"OggSfake",
        media_mime="audio/ogg",
        media_url=None,
        media_name="whatsapp_voice.ogg",
        sender_name="",
        message_type="voice",
    )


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
    assert res.json() == {"status": "accepted"}
    mock_save.assert_called_once_with(
        1, "+2348072178062", "user", "Hello boss", media_data=None, media_mime=None, media_url=None, media_name=None, channel="whatsapp", sender_name="", message_type="text"
    )
    mock_handle.assert_not_called()


def test_handle_whatsapp_message_fresh_greeting_uses_welcome_message():
    import sales_agent

    biz = {
        "id": 3,
        "name": "Qidvent",
        "industry": "retail",
        "welcome_message": "Hello! Welcome to Qidvent.",
        "ai_tone": "friendly_lagos",
        "escalation_phone": None,
        "payment_mode": "bank_transfer",
        "bank_details": None,
        "assistant_name": "",
        "business_summary": "",
        "whatsapp_phone_id": "1555260094339049",
        "escalation_stages": "serious_buyer",
    }
    with patch("sales_agent.get_chat_context", return_value=(biz, [], [])), \
         patch("sales_agent.search_business_catalog") as mock_search, \
         patch("sales_agent.save_conversation_turn", return_value="2026-12-15T07:00:00+00:00"), \
         patch.object(sales_agent.client.models, "generate_content") as mock_gen:
        out = sales_agent.handle_whatsapp_message(3, "2348072178062", "Hey")

    assert out["reply"] == "Hello! Welcome to Qidvent."
    assert out["customer_phone"] == "+2348072178062"
    mock_search.assert_not_called()
    mock_gen.assert_not_called()


def test_demo_chat_handler_executes_without_name_error():
    from types import SimpleNamespace
    import sales_agent

    fake_resp = SimpleNamespace(text="Wireless Earbuds Pro is NGN 85,000.")
    with patch.object(sales_agent.client.models, "generate_content", return_value=fake_resp):
        out = sales_agent.handle_demo_whatsapp_message("How much is earbuds?")

    assert out["sandbox"] is True
    assert "85,000" in out["reply"]


def test_webhook_ignores_unlinked_phone_number(monkeypatch):
    monkeypatch.delenv("WHATSAPP_APP_SECRET", raising=False)
    monkeypatch.delenv("META_APP_SECRET", raising=False)
    payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "metadata": {"phone_number_id": "999999999999999"},
                            "messages": [{"from": "2348072178062", "type": "text", "text": {"body": "Hi"}}],
                        }
                    }
                ]
            }
        ]
    }
    with patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.return_value = None
        res = client.post("/webhook/whatsapp", json=payload)

    assert res.status_code == 200
    assert res.json() == {"status": "unlinked_phone_number"}


def test_dispatch_escalation_whatsapp_sends_alert():
    import api

    result = {
        "escalation_alert": {
            "stage": "serious_buyer",
            "stage_label": "Serious Buyer / Order Confirmed",
            "summary": "Customer ready to pay",
            "target_phone": "+2348072178062",
            "whatsapp_phone_id": "1555260094339049",
            "message": "[WhatsFlow Escalation Alert] Ready to pay",
        }
    }
    with patch("api.send_whatsapp_cloud_reply", return_value=True) as mock_send:
        sent = api._dispatch_escalation_whatsapp(result)

    assert sent is True
    assert result["escalation_sent"] is True
    mock_send.assert_called_once_with(
        "1555260094339049", "+2348072178062", "[WhatsFlow Escalation Alert] Ready to pay"
    )


def test_delete_last_business_succeeds():
    with patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.return_value = (3, "Qidvent")
        res = client.delete("/api/v1/businesses/3")

    assert res.status_code == 200
    assert res.json() == {"deleted_id": 3, "name": "Qidvent"}


def test_catalog_search_skips_embedding_when_empty():
    import catalog_rag

    with patch("catalog_rag.get_conn") as mock_conn, \
         patch("catalog_rag.get_embedding") as mock_embed:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.return_value = None
        rows = catalog_rag.search_business_catalog(99, "anything")

    assert rows == []
    mock_embed.assert_not_called()


def test_dashboard_voice_note_endpoint():
    mock_reply = {
        "business_id": 3,
        "customer_phone": "+2348072178062",
        "reply": "Got your voice note! Qidvent Starter plan is available.",
        "created_at": "2026-12-15T10:30:00+00:00",
        "order_created": None,
        "escalation_alert": None,
    }
    with patch("api.transcribe_whatsapp_audio", return_value="Tell me about Starter plan"), \
         patch("api.handle_whatsapp_message", return_value=mock_reply) as mock_handle:
        res = client.post(
            "/api/v1/chat/voice",
            data={"business_id": "3", "customer_phone": "2348072178062", "composer_mode": "customer_ai"},
            files={"audio": ("voicenote.webm", b"fake-audio-bytes", "audio/webm")},
        )

    assert res.status_code == 200
    body = res.json()
    assert body["transcript"] == "Tell me about Starter plan"
    assert "Starter plan" in body["reply"]
    mock_handle.assert_called_once_with(
        3,
        "+2348072178062",
        "[Voice Note]: Tell me about Starter plan",
        media_data=b"fake-audio-bytes",
        media_mime="audio/webm",
        media_url=None,
        media_name="voicenote.webm",
    )


def test_dashboard_attachment_endpoint_reads_text_file():
    mock_reply = {
        "business_id": 3,
        "customer_phone": "+2348072178062",
        "reply": "I received your order list and can confirm availability.",
        "created_at": "2026-12-15T10:31:00+00:00",
        "order_created": None,
        "escalation_alert": None,
    }
    with patch("api.handle_whatsapp_message", return_value=mock_reply) as mock_handle:
        res = client.post(
            "/api/v1/chat/attachment",
            data={"business_id": "3", "customer_phone": "+2348072178062", "caption": "Check this list"},
            files={"file": ("order.txt", b"2x Starter License", "text/plain")},
        )

    assert res.status_code == 200
    body = res.json()
    assert body["filename"] == "order.txt"
    assert "2x Starter License" in body["analyzed_text"]
    mock_handle.assert_called_once()


def test_whatsapp_webhook_handles_image_attachment(monkeypatch):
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
                                    "id": "wamid.img123",
                                    "from": "2348072178062",
                                    "type": "image",
                                    "image": {"id": "media_img_123", "caption": "My payment receipt"},
                                }
                            ],
                        }
                    }
                ]
            }
        ]
    }
    mock_reply = {
        "business_id": 3,
        "customer_phone": "+2348072178062",
        "reply": "Thank you! We received your receipt.",
        "created_at": "2026-12-15T10:32:00+00:00",
        "order_created": None,
        "escalation_alert": None,
    }
    with patch("api.get_conn") as mock_conn, \
         patch("api.download_whatsapp_media", return_value=(b"\x89PNGfake", "image/png")), \
         patch("api.analyze_whatsapp_attachment", return_value="[Attached image/png]: NGN 50,000 transfer receipt") as mock_analyze, \
         patch("api.mark_whatsapp_message_read", return_value=True) as mock_read, \
         patch("api.is_chat_ai_paused", return_value=False), \
         patch("api.handle_whatsapp_message", return_value=mock_reply), \
         patch("api.send_whatsapp_cloud_reply", return_value=True):
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.return_value = (3,)
        res = client.post("/webhook/whatsapp", json=payload)

    assert res.status_code == 200
    assert res.json()["status"] == "accepted"
    mock_analyze.assert_called_once()
    mock_read.assert_called_once_with("1555260094339049", "wamid.img123")


def test_whatsapp_webhook_deduplicates_duplicate_wamid(monkeypatch):
    import api

    monkeypatch.delenv("WHATSAPP_APP_SECRET", raising=False)
    monkeypatch.delenv("META_APP_SECRET", raising=False)
    api._SEEN_WEBHOOK_IDS.clear()

    payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "metadata": {"phone_number_id": "1555260094339049"},
                            "messages": [
                                {"id": "wamid.dup_999", "from": "2348072178062", "type": "text", "text": {"body": "Hi"}}
                            ],
                        }
                    }
                ]
            }
        ]
    }
    mock_reply = {
        "business_id": 3,
        "customer_phone": "+2348072178062",
        "reply": "Hello!",
        "created_at": "2026-12-15T10:35:00+00:00",
        "order_created": None,
        "escalation_alert": None,
    }
    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn") as mock_conn, \
         patch("api.is_chat_ai_paused", return_value=False), \
         patch("api.mark_whatsapp_message_read", return_value=True), \
         patch("api.handle_whatsapp_message", return_value=mock_reply) as mock_handle, \
         patch("api.send_whatsapp_cloud_reply", return_value=True):
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.return_value = (3,)
        mock_cur.rowcount = 1
        res1 = client.post("/webhook/whatsapp", json=payload)
        res2 = client.post("/webhook/whatsapp", json=payload)

    assert res1.json() == {"status": "accepted"}
    assert res2.json() == {"status": "duplicate_ignored"}
    mock_handle.assert_called_once()


def test_cloudinary_signed_upload_and_attachment_url(monkeypatch):
    import cloudinary_storage

    monkeypatch.setenv("CLOUDINARY_URL", "cloudinary://key123:secret456@mycloud")
    fake_res = type("Resp", (), {"status_code": 200, "json": lambda self: {"secure_url": "https://res.cloudinary.com/mycloud/image/upload/v1/receipt.png"}})()
    with patch("cloudinary_storage.httpx.post", return_value=fake_res) as mock_post:
        url = cloudinary_storage.upload_to_cloudinary(b"\x89PNG", "receipt.png", "attachments/biz_3", "auto")

    assert url == "https://res.cloudinary.com/mycloud/image/upload/v1/receipt.png"
    assert "mycloud" in mock_post.call_args[0][0]
    assert mock_post.call_args[1]["data"]["folder"] == "whatsflow-ai/attachments/biz_3"


def test_soft_delete_and_restore_customer_chat():
    with patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.rowcount = 4
        del_res = client.delete("/api/v1/businesses/3/messages?customer_phone=2348072178062")
        assert del_res.status_code == 200
        assert del_res.json() == {"customer_phone": "+2348072178062", "messages_deleted": 4, "soft_deleted": True}
        first_sql = mock_cur.execute.call_args_list[0][0][0]
        assert "UPDATE whatsflow_messages SET deleted_at = NOW()" in first_sql

        mock_cur.rowcount = 4
        restore_res = client.post("/api/v1/businesses/3/messages/restore?customer_phone=2348072178062")
        assert restore_res.status_code == 200
        assert restore_res.json() == {"customer_phone": "+2348072178062", "messages_restored": 4}
        restore_sql = mock_cur.execute.call_args_list[-1][0][0]
        assert "SET deleted_at = NULL" in restore_sql


def test_soft_delete_and_restore_order():
    with patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.return_value = (12,)
        del_res = client.delete("/api/v1/orders/12")
        assert del_res.status_code == 200
        assert del_res.json() == {"deleted_id": 12, "soft_deleted": True}
        assert "UPDATE whatsflow_orders SET deleted_at = NOW()" in mock_cur.execute.call_args_list[0][0][0]

        mock_cur.fetchone.return_value = (12,)
        restore_res = client.post("/api/v1/orders/12/restore")
        assert restore_res.status_code == 200
        assert restore_res.json() == {"restored_id": 12}
        assert "SET deleted_at = NULL" in mock_cur.execute.call_args_list[-1][0][0]


def test_escalations_list_and_resolve():
    from datetime import datetime, timezone

    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchall.return_value = [
            (
                7,
                "+2348072178062",
                "human_requested",
                "Customer Requested Human",
                "Do you offer custom enterprise SLA?",
                "Customer wants to speak with a superior about custom enterprise SLA.",
                "+2348011112222",
                True,
                False,
                datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc),
            )
        ]
        list_res = client.get("/api/v1/businesses/3/escalations")
        assert list_res.status_code == 200
        items = list_res.json()
        assert len(items) == 1
        assert items[0]["customer_phone"] == "+2348072178062"
        assert items[0]["question"] == "Do you offer custom enterprise SLA?"
        assert items[0]["resolved"] is False

        mock_cur.fetchone.return_value = (7, True)
        res_patch = client.patch("/api/v1/escalations/7/resolve")
        assert res_patch.status_code == 200
        assert res_patch.json() == {"id": 7, "resolved": True}


def test_two_step_superior_handoff_captures_original_question():
    import sales_agent

    biz = {
        "id": 3,
        "name": "Qidvent",
        "industry": "software_saas",
        "welcome_message": "Hello!",
        "ai_tone": "warm_and_friendly",
        "escalation_phone": "+2348011112222",
        "payment_mode": "bank_transfer",
        "bank_details": "",
        "assistant_name": "Lina",
        "business_summary": "POS & inventory software.",
        "whatsapp_phone_id": "1555260094339049",
        "escalation_stages": "serious_buyer,urgent_or_complaint,human_requested",
    }
    history = [
        {"role": "user", "content": "Do you support custom SAP integration?", "created_at": None},
        {"role": "assistant", "content": "I don't have that info right now. Would you like to talk to my superior?", "created_at": None},
    ]

    def fake_generate_content(*, model, contents, config):
        # Simulate Gemini calling escalate_to_owner without explicitly passing customer_question
        tool_fn = config.tools[1]
        tool_fn(stage="human_requested", summary="Customer confirmed they want to speak with superior.")
        return type("Resp", (), {"text": "You can reach my superior at +2348011112222. I have also notified them with your question."})()

    fake_client = type("FakeClient", (), {"models": type("FakeModels", (), {"generate_content": staticmethod(fake_generate_content)})()})()
    with patch("sales_agent.get_chat_context", return_value=(biz, history, [])), \
         patch("sales_agent.search_business_catalog", return_value=[]), \
         patch("sales_agent.client", fake_client), \
         patch("sales_agent.save_conversation_turn", return_value="2026-12-15T12:00:00+00:00"), \
         patch("sales_agent.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.return_value = (99,)
        result = sales_agent.handle_whatsapp_message(
            business_id=3,
            customer_phone="+2348072178062",
            incoming_text="Yes please",
        )

    alert = result["escalation_alert"]
    assert alert is not None
    assert alert["question"] == "Do you support custom SAP integration?"
    assert "Customer Phone: +2348072178062" in alert["message"]
    assert "Customer Question: Do you support custom SAP integration?" in alert["message"]


def test_soft_delete_and_restore_single_message():
    with patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.return_value = (45,)
        del_res = client.delete("/api/v1/businesses/3/messages/45")
        assert del_res.status_code == 200
        assert del_res.json() == {"deleted_id": 45, "soft_deleted": True}
        assert "UPDATE whatsflow_messages SET deleted_at = NOW()" in mock_cur.execute.call_args_list[0][0][0]

        mock_cur.fetchone.return_value = (45,)
        restore_res = client.post("/api/v1/businesses/3/messages/45/restore")
        assert restore_res.status_code == 200
        assert restore_res.json() == {"restored_id": 45}
        assert "SET deleted_at = NULL" in mock_cur.execute.call_args_list[-1][0][0]


def test_learn_from_escalation_indexes_faq_and_resolves():
    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn") as mock_conn, \
         patch("api.ingest_catalog_text", return_value={"chunks_indexed": 1}) as mock_ingest:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.return_value = (3, "Do you offer custom SAP integration?")
        res = client.post(
            "/api/v1/escalations/14/learn",
            json={"answer": "Yes, Enterprise plan supports custom SAP integration via API."},
        )
    assert res.status_code == 200
    body = res.json()
    assert body["filename"] == "learned_faq_14.txt"
    assert body["chunks_indexed"] == 1
    assert body["resolved"] is True
    mock_ingest.assert_called_once()
    args = mock_ingest.call_args[0]
    assert args[0] == 3
    assert "Do you offer custom SAP integration?" in args[1]
    assert "Enterprise plan supports custom SAP integration" in args[1]
    assert args[2] == "learned_faq_14.txt"


def test_list_trash_returns_deleted_messages_and_orders():
    from datetime import datetime, timezone

    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchall.side_effect = [
            [
                (
                    101,
                    "+2348072178062",
                    "user",
                    "Old deleted question",
                    datetime(2026, 12, 15, 10, 0, tzinfo=timezone.utc),
                    datetime(2026, 12, 15, 11, 0, tzinfo=timezone.utc),
                )
            ],
            [
                (
                    55,
                    "+2348072178062",
                    "Ada Obi",
                    "1x Starter Plan",
                    15000.0,
                    "pending",
                    datetime(2026, 12, 15, 11, 5, tzinfo=timezone.utc),
                )
            ],
        ]
        res = client.get("/api/v1/businesses/3/trash")
    assert res.status_code == 200
    body = res.json()
    assert len(body["messages"]) == 1
    assert body["messages"][0]["id"] == 101
    assert body["messages"][0]["content"] == "Old deleted question"
    assert len(body["orders"]) == 1
    assert body["orders"][0]["id"] == 55
    assert body["orders"][0]["customer_name"] == "Ada Obi"


def test_publish_business_event_broadcasts_to_subscriber():
    import asyncio
    import api

    q: asyncio.Queue[str] = asyncio.Queue(maxsize=10)
    api._EVENT_SUBSCRIBERS[42].add(q)
    try:
        api.publish_business_event(42, "inbox_update", {"customer_phone": "+2348072178062", "has_order": True})
        raw = q.get_nowait()
        payload = json.loads(raw)
        assert payload["type"] == "inbox_update"
        assert payload["business_id"] == 42
        assert payload["customer_phone"] == "+2348072178062"
        assert payload["has_order"] is True
    finally:
        api._EVENT_SUBSCRIBERS[42].discard(q)


def test_run_due_order_reminders_sends_once_and_marks_reminded():
    import api

    due_row = (
        18,
        3,
        "+2348072178062",
        "Ada Obi",
        "1x Growth Plan",
        35000.0,
        "https://paystack.com/pay/test18",
        "Qidvent",
        "1555260094339049",
        "GTBank 0123456789",
    )
    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn") as mock_conn, \
         patch("api.send_whatsapp_cloud_reply", return_value=True) as mock_send, \
         patch("api.save_message") as mock_save, \
         patch("api.publish_business_event") as mock_pub:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchall.return_value = [due_row]
        sent_count = api.run_due_order_reminders(business_id=3)

    assert sent_count == 1
    mock_send.assert_called_once()
    assert "Order #18" in mock_send.call_args[0][2]
    assert "https://paystack.com/pay/test18" in mock_send.call_args[0][2]
    mock_save.assert_called_once()
    mock_pub.assert_called_once()
    assert any("SET reminded_at = NOW()" in call[0][0] for call in mock_cur.execute.call_args_list)


def test_user_register_login_and_team_member(monkeypatch):
    import auth

    pw_hash = auth.hash_password("secret123")
    monkeypatch.setenv("ALLOW_PUBLIC_REGISTER", "true")
    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.side_effect = [
            None,
            (11, "owner@store.com", "Ada Owner", "store_owner"),
        ]
        reg_res = client.post(
            "/api/v1/auth/register",
            json={"email": "owner@store.com", "password": "secret123", "full_name": "Ada Owner", "phone": "+2348012345678"},
        )
        assert reg_res.status_code == 200
        reg_body = reg_res.json()
        assert reg_body["authenticated"] is False
        assert reg_body["email_verification_required"] is True
        assert reg_body["under_review"] is True
        assert reg_body["user"]["email"] == "owner@store.com"
        assert reg_body["user"]["status"] == "pending_review"

        mock_cur.fetchone.side_effect = [
            (11, "owner@store.com", "Ada Owner", pw_hash, "store_owner", "active", 1),
            (1, "active"),
        ]
        mock_cur.fetchall.return_value = [(3, "Ada Store", "growth", True, "active", "ADA3", 11)]
        login_res = client.post(
            "/api/v1/auth/login-email",
            json={"email": "owner@store.com", "password": "secret123"},
        )
        assert login_res.status_code == 200
        assert login_res.json()["user"]["id"] == 11

        mock_cur.fetchone.side_effect = [
            (22, "agent@store.com", "Store Agent"),
            (None,),
        ]
        mem_res = client.post(
            "/api/v1/businesses/3/members",
            json={"email": "agent@store.com", "role": "agent"},
        )
        assert mem_res.status_code == 200
        assert mem_res.json()["role"] == "agent"
        assert mem_res.json()["email"] == "agent@store.com"


def test_account_profile_multi_phone_update():
    import auth

    tok = auth.create_user_token(1, "azeez@test.com", "super_admin", "Azeez")
    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.return_value = (
            "azeez@test.com",
            "Azeez",
            "+2348012345678",
            "{}",
            "super_admin",
            '["+2348099999999"]',
        )
        res = client.patch(
            "/api/v1/account/profile",
            json={
                "full_name": "Azeez",
                "phone": "+234 801 234 5678",
                "extra_phones": ["+234 809 999 9999", "+234 801 234 5678"],
            },
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["phone"] == "+2348012345678"
        assert body["extra_phones"] == ["+2348099999999"]


def test_live_business_api_isolation_and_test_endpoint():
    import sales_agent

    biz_a = {
        "id": 3,
        "name": "Qidvent",
        "industry": "software_saas",
        "welcome_message": "Hello!",
        "ai_tone": "warm_and_friendly",
        "escalation_phone": "+2348011112222",
        "payment_mode": "bank_transfer",
        "bank_details": "",
        "assistant_name": "Lina",
        "business_summary": "POS & inventory software.",
        "whatsapp_phone_id": "1555260094339049",
        "escalation_stages": "serious_buyer,urgent_or_complaint,human_requested",
        "live_products_url": "",
        "live_sales_url": "",
        "live_api_key": "qid-secret-key",
        "live_api_sources": [
            {"name": "products", "url": "https://qidvent.com/api/ai/products", "description": "Products and prices"},
            {"name": "services", "url": "https://qidvent.com/api/ai/services", "description": "Custom services"},
        ],
    }

    fake_http_resp = type(
        "Resp",
        (),
        {
            "status_code": 200,
            "json": lambda self: {"items": [{"name": "Starter Plan", "price_ngn": 15000, "stock": 99}]},
        },
    )()

    def fake_generate_content(*, model, contents, config):
        table_tool = config.tools[2]
        p_res = table_tool(table_name="products", query="Starter")
        s_res = table_tool(table_name="services", query="onboarding")
        bad_res = table_tool(table_name="unknown_table", query="x")
        assert p_res["ok"] is True
        assert s_res["ok"] is True
        assert bad_res["ok"] is False
        assert "products" in bad_res["available_tables"]
        return type("Resp", (), {"text": "Starter Plan is NGN 15,000 and in stock."})()

    fake_client = type("FakeClient", (), {"models": type("FakeModels", (), {"generate_content": staticmethod(fake_generate_content)})()})()
    with patch("sales_agent.get_chat_context", return_value=(biz_a, [], [])), \
         patch("sales_agent.search_business_catalog", return_value=[]), \
         patch("sales_agent.client", fake_client), \
         patch("sales_agent.save_conversation_turn", return_value="2026-12-15T19:00:00+00:00"), \
         patch("sales_agent.httpx.get", return_value=fake_http_resp) as mock_get:
        result = sales_agent.handle_whatsapp_message(3, "+2348072178062", "Price of Starter Plan?")

    assert "15,000" in result["reply"]
    assert mock_get.call_args_list[0][0][0] == "https://qidvent.com/api/ai/products"
    assert mock_get.call_args_list[0][1]["headers"]["X-API-Key"] == "qid-secret-key"
    assert mock_get.call_args_list[0][1]["params"]["table"] == "products"
    assert mock_get.call_args_list[1][0][0] == "https://qidvent.com/api/ai/services"
    assert mock_get.call_args_list[1][1]["params"]["table"] == "services"

    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn") as mock_conn, \
         patch("sales_agent.httpx.get", return_value=fake_http_resp):
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.return_value = (
            "",
            "",
            "qid-secret-key",
            json.dumps([
                {"name": "products", "url": "https://qidvent.com/api/ai/products"},
                {"name": "appointments", "url": "https://qidvent.com/api/ai/appointments"},
            ]),
        )
        test_res = client.post("/api/v1/businesses/3/live-api/test")
    assert test_res.status_code == 200
    results = test_res.json()["results"]
    assert [r["name"] for r in results] == ["products", "appointments"]
    assert all(r["ok"] is True for r in results)

    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.side_effect = [
            (None,),
            (
                3,
                "qid-secret-key",
                json.dumps([{"name": "products", "url": "https://qidvent.com/api/v1/public/products", "description": "Live prices"}]),
                "",
                "",
            ),
        ]
        patch_res = client.patch(
            "/api/v1/businesses/3/live-api",
            json={
                "live_api_sources": [
                    {"name": "products", "url": "https://qidvent.com/api/v1/public/products", "description": "Live prices"}
                ],
                "live_api_key": "qid-secret-key",
            },
        )
    assert patch_res.status_code == 200
    assert patch_res.json()["has_live_api_key"] is True
    assert patch_res.json()["live_api_sources"][0]["name"] == "products"


def test_staff_crud_pins_and_developer_pin_enforcement():
    import auth

    dev_hash = auth.hash_password("9876")
    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value

        # Developer PIN required when updating live-api
        mock_cur.fetchone.return_value = (dev_hash,)
        blocked_res = client.patch(
            "/api/v1/businesses/3/live-api",
            json={"live_api_sources": [], "developer_pin": "0000"},
        )
        assert blocked_res.status_code == 403

        mock_cur.fetchone.side_effect = [
            (dev_hash,),
            (3, "qid-key", "[]", "", ""),
        ]
        ok_res = client.patch(
            "/api/v1/businesses/3/live-api",
            json={"live_api_sources": [], "developer_pin": "9876"},
        )
        assert ok_res.status_code == 200

        # Verify PIN endpoint
        mock_cur.fetchone.side_effect = None
        mock_cur.fetchone.return_value = (dev_hash,)
        verify_ok = client.post("/api/v1/businesses/3/pins/verify", json={"pin_type": "developer", "pin": "9876"})
        assert verify_ok.status_code == 200
        assert verify_ok.json()["verified"] is True

        # Add staff
        from datetime import datetime, timezone
        mock_cur.fetchone.return_value = (
            5,
            "Tunde Balogun",
            "+2348072178062",
            "manager",
            datetime(2026, 12, 15, 23, 0, tzinfo=timezone.utc),
        )
        add_res = client.post(
            "/api/v1/businesses/3/staff",
            json={"full_name": "Tunde Balogun", "phone": "2348072178062", "role": "manager"},
        )
        assert add_res.status_code == 200
        assert add_res.json()["full_name"] == "Tunde Balogun"
        assert add_res.json()["role"] == "manager"


def test_staff_vs_customer_privacy_and_role_permissions():
    import sales_agent

    base_biz = {
        "id": 3,
        "name": "Qidvent",
        "industry": "software_saas",
        "welcome_message": "Hello!",
        "ai_tone": "warm_and_friendly",
        "escalation_phone": "+2348011112222",
        "payment_mode": "bank_transfer",
        "bank_details": "",
        "assistant_name": "Lina",
        "business_summary": "POS & inventory.",
        "whatsapp_phone_id": "1555260094339049",
        "escalation_stages": "serious_buyer,urgent_or_complaint,human_requested",
        "live_api_sources": [
            {"name": "products", "url": "https://qidvent.com/api/v1/public/products"},
            {"name": "sales", "url": "https://qidvent.com/api/v1/public/sales"},
            {"name": "customers", "url": "https://qidvent.com/api/v1/public/customers"},
            {"name": "branches", "url": "https://qidvent.com/api/v1/public/branches"},
        ],
        "live_api_key": "qid-secret",
        "staff_member": None,
    }

    prod_resp = type(
        "Resp",
        (),
        {
            "status_code": 200,
            "json": lambda self: {
                "items": [
                    {
                        "name": "POS Terminal",
                        "selling_price": "50000.00",
                        "wholesale_price": "45000.00",
                        "cost_price": "35000.00",
                        "unit_profit": "15000.00",
                        "branch_stock_breakdown": "Main Store: 4",
                        "total_stock": "4",
                        "low_stock_threshold": 2,
                    }
                ]
            },
        },
    )()

    # 1) Regular customer: stock count, breakdown, cost & profit stripped; selling/wholesale prices kept
    def customer_gen(*, model, contents, config):
        tool_fn = config.tools[2]
        res = tool_fn(table_name="products", query="POS")
        assert "total_stock" not in res["items"][0]
        assert "low_stock_threshold" not in res["items"][0]
        assert "cost_price" not in res["items"][0]
        assert "unit_profit" not in res["items"][0]
        assert "branch_stock_breakdown" not in res["items"][0]
        assert res["items"][0]["selling_price"] == "50000.00"
        assert res["items"][0]["wholesale_price"] == "45000.00"
        assert "availability" not in res["items"][0]
        cust_res = tool_fn(table_name="customers")
        assert cust_res["ok"] is False
        assert "Access restricted" in cust_res["error"]
        sales_res = tool_fn(table_name="sales")
        assert sales_res["ok"] is False
        with patch(
            "sales_agent.fetch_live_business_data",
            return_value={
                "ok": True,
                "configured": True,
                "items": [
                    {
                        "id": 8,
                        "name": "Jim Marof Hose",
                        "location": "74 Idiroko Road",
                        "phone": "08107341203",
                        "type": "store",
                        "is_main": 0,
                    }
                ],
            },
        ):
            branch_res = tool_fn(table_name="branches")
        assert branch_res["items"][0] == {"name": "Jim Marof Hose", "location": "74 Idiroko Road"}
        return type("Resp", (), {"text": "POS Terminal is NGN 50,000 and currently in stock."})()

    fake_client = type("FakeClient", (), {"models": type("FakeModels", (), {"generate_content": staticmethod(customer_gen)})()})()
    with patch("sales_agent.get_chat_context", return_value=(dict(base_biz), [], [])), \
         patch("sales_agent.search_business_catalog", return_value=[]), \
         patch("sales_agent.client", fake_client), \
         patch("sales_agent.save_conversation_turn", return_value="2026-12-15T23:00:00+00:00"), \
         patch("sales_agent.httpx.get", return_value=prod_resp):
        cust_out = sales_agent.handle_whatsapp_message(3, "+2348099998888", "How many POS Terminal in stock?")
    assert "50,000" in cust_out["reply"]

    # 2) Registered cashier (no view_daily_sales): blocked from sales table
    cashier_biz = dict(base_biz)
    cashier_biz["staff_member"] = {
        "id": 5,
        "full_name": "Tunde Balogun",
        "first_name": "Tunde",
        "role": "cashier",
        "permissions": ["view_stock_counts", "view_deliveries"],
    }

    def cashier_gen(*, model, contents, config):
        tool_fn = next(t for t in config.tools if getattr(t, "__name__", "") == "lookup_live_table")
        sales_res = tool_fn(table_name="sales", query="today")
        assert sales_res["ok"] is False
        assert "does not have permission" in sales_res["error"]
        return type("Resp", (), {"text": "Sorry Tunde, your cashier role does not have access to daily sales."})()

    fake_cashier_client = type("FakeClient", (), {"models": type("FakeModels", (), {"generate_content": staticmethod(cashier_gen)})()})()
    with patch("sales_agent.get_chat_context", return_value=(cashier_biz, [], [])), \
         patch("sales_agent.search_business_catalog", return_value=[]), \
         patch("sales_agent.client", fake_cashier_client), \
         patch("sales_agent.save_conversation_turn", return_value="2026-12-15T23:00:00+00:00"):
        cashier_out = sales_agent.handle_whatsapp_message(3, "+2348072178062", "What are sales today?")
    assert "Tunde" in cashier_out["reply"]


def test_role_ai_tone_and_owner_name_awareness():
    import sales_agent

    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        save_res = client.put(
            "/api/v1/businesses/3/staff/roles",
            json={"role": "manager", "permissions": ["view_daily_sales"], "ai_tone": "formal"},
        )
        assert save_res.status_code == 200
        assert save_res.json()["ai_tone"] == "formal"

    biz = {
        "id": 3,
        "name": "Qidvent",
        "industry": "software_saas",
        "welcome_message": "Hello!",
        "ai_tone": "playful",
        "escalation_phone": "+2348011112222",
        "payment_mode": "bank_transfer",
        "bank_details": "",
        "assistant_name": "Lina",
        "owner_name": "Azeez Ololade",
        "business_summary": "POS & inventory.",
        "whatsapp_phone_id": "1555260094339049",
        "escalation_stages": "serious_buyer,urgent_or_complaint,human_requested",
        "live_api_sources": [],
        "live_api_key": "",
        "staff_member": {
            "id": 5,
            "full_name": "Azeez Ololade",
            "first_name": "Azeez",
            "role": "owner",
            "permissions": ["view_daily_sales", "view_inbox_stats"],
            "ai_tone": "concise",
        },
    }
    captured = {}

    def owner_gen(*, model, contents, config):
        captured["system"] = config.system_instruction
        captured["prompt"] = contents
        return type("Resp", (), {"text": "Hi Azeez, today's revenue is NGN 120,000."})()

    fake_client = type("FakeClient", (), {"models": type("FakeModels", (), {"generate_content": staticmethod(owner_gen)})()})()
    with patch("sales_agent.get_chat_context", return_value=(biz, [], [])), \
         patch("sales_agent.search_business_catalog", return_value=[]), \
         patch("sales_agent.client", fake_client), \
         patch("sales_agent.save_conversation_turn", return_value="2026-12-16T03:30:00+00:00"):
        out = sales_agent.handle_whatsapp_message(3, "+2348011112222", "Sales summary?")

    assert "Azeez" in out["reply"]
    assert "Azeez Ololade" in captured["system"]
    assert "concise" in captured["prompt"]


def test_required_owner_name_and_multiple_escalation_phones():
    import api
    from db import format_escalation_phones, parse_escalation_phones

    assert parse_escalation_phones("08011112222, +234 802 333 4444; +2348011112222") == [
        "+08011112222",
        "+2348023334444",
        "+2348011112222",
    ]
    assert format_escalation_phones("+2348011112222, +2348023334444") == "+2348011112222, +2348023334444"

    # Creating a business without owner_name must fail validation
    missing_res = client.post(
        "/api/v1/businesses",
        json={"name": "No Owner Biz", "industry": "retail"},
    )
    assert missing_res.status_code == 422

    # Creating with owner_name, optional owner_phone, and multiple escalation phones succeeds and auto-seeds owner staff
    created_res = client.post(
        "/api/v1/businesses",
        json={
            "name": "Temp Multi Esc Biz",
            "owner_name": "Azeez Musa",
            "owner_phone": "+2348099988877",
            "industry": "retail",
            "escalation_phone": "+2348011112222, +2348023334444",
        },
    )
    assert created_res.status_code == 200
    created_biz = created_res.json()
    assert created_biz["owner_name"] == "Azeez Musa"
    assert created_biz["escalation_phone"] == "+2348011112222, +2348023334444"
    biz_id = created_biz["id"]

    try:
        staff_res = client.get(f"/api/v1/businesses/{biz_id}/staff")
        assert staff_res.status_code == 200
        staff_rows = staff_res.json()
        assert len(staff_rows) == 1
        assert staff_rows[0]["full_name"] == "Azeez Musa"
        assert staff_rows[0]["phone"] == "+2348099988877"
        assert staff_rows[0]["role"] == "owner"

        # _dispatch_escalation_whatsapp should send to every configured escalation number
        sent_targets = []
        with patch(
            "api.send_whatsapp_cloud_reply",
            side_effect=lambda pid, phone, msg: sent_targets.append((pid, phone)) or True,
        ):
            ok = api._dispatch_escalation_whatsapp(
                {
                    "escalation_alert": {
                        "target_phone": "+2348011112222, +2348023334444",
                        "target_phones": ["+2348011112222", "+2348023334444"],
                        "whatsapp_phone_id": "12345",
                        "message": "Alert test",
                    }
                }
            )
        assert ok is True
        assert sent_targets == [("12345", "+2348011112222"), ("12345", "+2348023334444")]
    finally:
        client.delete(f"/api/v1/businesses/{biz_id}")


def test_staff_greeting_uses_first_name_not_customer_welcome():
    import sales_agent

    biz = {
        "id": 3,
        "name": "Qidvent",
        "industry": "software",
        "welcome_message": "Hello! How can I help you today?",
        "ai_tone": "friendly_lagos",
        "escalation_phone": "+2348099988877",
        "payment_mode": "bank_transfer",
        "bank_details": None,
        "assistant_name": "Lina",
        "business_summary": "",
        "escalation_stages": "human_requested",
        "live_products_url": "",
        "live_sales_url": "",
        "live_api_key": "",
        "live_api_sources": "",
        "owner_name": "Azeez Musa",
        "staff_member": {
            "id": 1,
            "full_name": "Azeez Musa",
            "first_name": "Azeez",
            "role": "owner",
            "permissions": ["view_daily_sales"],
            "ai_tone": "friendly_lagos",
        },
    }

    # 1) Fresh chat greeting from recognized staff/owner uses personalized first-name greeting
    with patch("sales_agent.get_chat_context", return_value=(biz, [], [])), \
         patch("sales_agent.save_conversation_turn", return_value="2026-12-16T04:30:00+00:00"):
        fresh = sales_agent.handle_whatsapp_message(3, "+2348099988877", "Hello")
    assert "Azeez" in fresh["reply"]
    assert fresh["reply"] != "Hello! How can I help you today?"

    # 2) Existing chat greeting from staff/owner excludes customer OWNER WELCOME GREETING from system_instruction
    captured = {}

    class _FakeResp:
        text = "Hey Azeez! How can I help you with Qidvent?"
        function_calls = None

    def _fake_generate(model, contents, config):
        captured["system"] = config.system_instruction
        captured["contents"] = contents
        captured["tool_names"] = [getattr(t, "__name__", str(t)) for t in (config.tools or [])]
        return _FakeResp()

    with patch("sales_agent.get_chat_context", return_value=(biz, [{"role": "user", "content": "hi"}], [])), \
         patch("sales_agent.search_business_catalog", return_value=[]), \
         patch("sales_agent.client.models.generate_content", side_effect=_fake_generate), \
         patch("sales_agent.save_conversation_turn", return_value="2026-12-16T04:31:00+00:00"):
        existing = sales_agent.handle_whatsapp_message(3, "+2348099988877", "Hello")

    assert "Azeez" in existing["reply"]
    assert "STAFF GREETING RULE" in captured["system"]
    assert "OWNER WELCOME GREETING" not in captured["system"]
    assert "+2348099988877" in captured["system"]
    assert "INTERNAL TEAM ASSISTANT RULES" in captured["system"]
    assert "NEVER repeating their name in consecutive replies" in captured["system"]
    assert "create_order" not in captured["tool_names"]
    assert "escalate_to_owner" not in captured["tool_names"]
    assert "LATEST OWNER MESSAGE" in captured["contents"]

    # 3) If previous assistant message already used Azeez, vocative ", Azeez" is stripped on follow-up
    class _RepeatNameResp:
        text = "You're very welcome, Azeez! Let me know if you need anything else."
        function_calls = None

    with patch("sales_agent.get_chat_context", return_value=(biz, [{"role": "assistant", "content": "Here are the sales, Azeez."}], [])), \
         patch("sales_agent.search_business_catalog", return_value=[]), \
         patch("sales_agent.client.models.generate_content", return_value=_RepeatNameResp()), \
         patch("sales_agent.save_conversation_turn", return_value="2026-12-16T08:00:00+00:00"):
        follow_up = sales_agent.handle_whatsapp_message(3, "+2348099988877", "Alright, thanks")
    assert follow_up["reply"] == "You're very welcome! Let me know if you need anything else."


def test_lookup_live_table_resolves_branch_name_and_summarizes_sales():
    import sales_agent

    owner_biz = {
        "id": 3,
        "name": "Qidvent",
        "industry": "software_saas",
        "welcome_message": "Hello!",
        "ai_tone": "friendly_lagos",
        "escalation_phone": "+2348099988877",
        "payment_mode": "bank_transfer",
        "bank_details": "",
        "assistant_name": "Lina",
        "business_summary": "",
        "whatsapp_phone_id": "1555260094339049",
        "escalation_stages": "human_requested",
        "live_api_sources": [
            {"name": "sales", "url": "https://qidvent.com/api/v1/public/sales"},
            {"name": "branches", "url": "https://qidvent.com/api/v1/public/branches"},
        ],
        "live_api_key": "qid-secret",
        "owner_name": "Azeez Musa",
        "staff_member": {
            "id": 1,
            "full_name": "Azeez Musa",
            "first_name": "Azeez",
            "role": "owner",
            "permissions": ["view_daily_sales", "view_stock_counts"],
            "ai_tone": "friendly_lagos",
        },
    }

    def fake_fetch(url, api_key, params=None, **kwargs):
        p = params or {}
        if "branches" in url:
            return {"ok": True, "configured": True, "items": [{"id": 8, "name": "Jim Marof Hose"}]}
        if p.get("branch_id") == 8:
            return {
                "ok": True,
                "configured": True,
                "items": [
                    {
                        "id": 80,
                        "receipt_number": "REC-20261215-8075",
                        "total_amount": "400.00",
                        "branch_id": 8,
                        "branch_name": "Jim Marof Hose",
                        "cashier_name": "Iya Hose",
                        "created_at": "2026-12-15T16:00:59.000Z",
                    }
                ],
            }
        if not p.get("search"):
            return {
                "ok": True,
                "configured": True,
                "items": [
                    {
                        "id": 80,
                        "receipt_number": "REC-20261215-8075",
                        "total_amount": "400.00",
                        "branch_id": 8,
                        "branch_name": "Jim Marof Hose",
                        "cashier_name": "Iya Hose",
                        "created_at": "2026-12-15T16:00:59.000Z",
                    },
                    {
                        "id": 81,
                        "receipt_number": "REC-20261215-9999",
                        "total_amount": "500.00",
                        "branch_id": 17,
                        "branch_name": "Jim Marof Ventures",
                        "cashier_name": "Other Cashier",
                        "created_at": "2026-12-15T16:10:00.000Z",
                    },
                ],
            }
        return {"ok": True, "configured": True, "items": []}

    def owner_gen(*, model, contents, config):
        tool_fn = next(t for t in config.tools if getattr(t, "__name__", "") == "lookup_live_table")
        res = tool_fn(table_name="sales", query="Jim Marof Hose")
        assert res["ok"] is True
        assert len(res["items"]) == 1
        assert res["items"][0]["receipt_number"] == "REC-20261215-8075"
        assert res["summary"]["total_count"] == 1
        assert res["summary"]["total_amount"] == 400.0
        assert res["summary"]["by_date"]["2026-12-15"]["total_amount"] == 400.0
        assert res["summary"]["by_branch"]["Jim Marof Hose"]["count"] == 1

        # Universal name-filter fallback when remote ?search= returns []
        cashier_res = tool_fn(table_name="sales", query="Iya Hose")
        assert cashier_res["ok"] is True
        assert len(cashier_res["items"]) == 1
        assert cashier_res["items"][0]["cashier_name"] == "Iya Hose"
        return type("Resp", (), {"text": "Jim Marof Hose recorded 1 walk-in sale—totaling NGN 400."})()

    fake_client = type("FakeClient", (), {"models": type("FakeModels", (), {"generate_content": staticmethod(owner_gen)})()})()
    with patch("sales_agent.get_chat_context", return_value=(owner_biz, [], [])), \
         patch("sales_agent.search_business_catalog", return_value=[]), \
         patch("sales_agent.client", fake_client), \
         patch("sales_agent.fetch_live_business_data", side_effect=fake_fetch), \
         patch("sales_agent.save_conversation_turn", return_value="2026-12-16T05:00:00+00:00"):
        out = sales_agent.handle_whatsapp_message(3, "+2348099988877", "Under Jim Marof Hose, any sales?")
    assert "400" in out["reply"]
    assert "—" not in out["reply"]
    assert "walk-in" in out["reply"]


def test_custom_permissions_crud_and_dynamic_live_table_gating():
    import sales_agent

    # 1) Custom permissions CRUD on /staff/permissions
    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.return_value = (1, "custom_view_lab_results", "View Lab Results", "Access patient labs", None)
        add_res = client.post(
            "/api/v1/businesses/3/staff/permissions",
            json={"label": "View Lab Results", "description": "Access patient labs"},
        )
        assert add_res.status_code == 200
        assert add_res.json()["perm_key"] == "custom_view_lab_results"

        mock_cur.fetchall.return_value = [(1, "custom_view_lab_results", "View Lab Results", "Access patient labs", None)]
        list_res = client.get("/api/v1/businesses/3/staff/permissions")
        assert list_res.status_code == 200
        assert list_res.json()[0]["label"] == "View Lab Results"

        mock_cur.fetchone.return_value = ("custom_view_lab_results",)
        del_res = client.delete("/api/v1/businesses/3/staff/permissions/custom_view_lab_results")
        assert del_res.status_code == 200
        assert del_res.json()["deleted_perm_key"] == "custom_view_lab_results"

    # 2) Dynamic live-table gating (e.g. hospital 'patients' table) & custom permission in system_instruction
    hospital_biz = {
        "id": 99,
        "name": "Apex Clinic",
        "industry": "healthcare",
        "welcome_message": "Welcome!",
        "ai_tone": "formal",
        "escalation_phone": "+2348011112222",
        "payment_mode": "bank_transfer",
        "bank_details": "",
        "assistant_name": "Ada",
        "business_summary": "Hospital",
        "whatsapp_phone_id": "",
        "escalation_stages": "human_requested",
        "live_api_sources": [{"name": "patients", "url": "https://clinic.example.com/api/patients"}],
        "live_api_key": "clinic-key",
        "custom_permissions": [{"perm_key": "custom_view_lab_results", "label": "View Lab Results"}],
        "staff_member": {
            "id": 2,
            "full_name": "Nurse Bola",
            "first_name": "Bola",
            "role": "receptionist",
            "permissions": ["view_inbox_stats"],
            "ai_tone": "formal",
        },
    }
    captured = {}

    def nurse_gen(*, model, contents, config):
        captured["system"] = config.system_instruction
        tool_fn = next(t for t in config.tools if getattr(t, "__name__", "") == "lookup_live_table")
        blocked = tool_fn(table_name="patients", query="Ada")
        assert blocked["ok"] is False
        assert "does not have permission" in blocked["error"]
        return type("Resp", (), {"text": "Receptionists cannot access patient records."})()

    fake_client = type("FakeClient", (), {"models": type("FakeModels", (), {"generate_content": staticmethod(nurse_gen)})()})()
    with patch("sales_agent.get_chat_context", return_value=(hospital_biz, [], [])), \
         patch("sales_agent.search_business_catalog", return_value=[]), \
         patch("sales_agent.client", fake_client), \
         patch("sales_agent.save_conversation_turn", return_value="2026-12-16T06:00:00+00:00"):
        out = sales_agent.handle_whatsapp_message(99, "+2348033334444", "Show patient Ada")
    assert "Receptionists" in out["reply"]
    assert "Restricted custom capabilities" in captured["system"]
    assert "View Lab Results" in captured["system"]


def test_live_api_schema_discovery_and_customer_field_filtering():
    import sales_agent

    # 1) /live-api/schema discovers fields from endpoint sample
    fake_resp = type(
        "Resp",
        (),
        {
            "status_code": 200,
            "json": lambda self: {"items": [{"id": 1, "name": "01 Bulb", "selling_price": "8100.00", "wholesale_price": "8050.00"}]},
        },
    )()
    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn") as mock_conn, \
         patch("sales_agent.httpx.get", return_value=fake_resp):
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.return_value = (
            "",
            "",
            "qid-key",
            json.dumps([{"name": "products", "url": "https://qidvent.com/api/v1/public/products", "description": "Catalog"}]),
        )
        schema_res = client.get("/api/v1/businesses/3/live-api/schema")
    assert schema_res.status_code == 200
    tables = schema_res.json()["tables"]
    assert len(tables) == 1
    assert tables[0]["name"] == "products"
    assert tables[0]["fields"] == ["id", "name", "selling_price", "wholesale_price"]

    # 2) Customer role with explicit field:products:name and field:products:selling_price strips wholesale_price & total_stock
    cust_biz = {
        "id": 3,
        "name": "Qidvent",
        "industry": "retail",
        "welcome_message": "Hello!",
        "ai_tone": "friendly_lagos",
        "escalation_phone": "+2348011112222",
        "payment_mode": "bank_transfer",
        "bank_details": "",
        "assistant_name": "Lina",
        "business_summary": "",
        "whatsapp_phone_id": "",
        "escalation_stages": "human_requested",
        "live_api_sources": [{"name": "products", "url": "https://qidvent.com/api/v1/public/products"}],
        "live_api_key": "qid-key",
        "staff_member": None,
        "customer_role": {
            "permissions": ["table:products", "field:products:name", "field:products:selling_price"],
            "ai_tone": "concise",
        },
    }
    prod_sample = {
        "ok": True,
        "configured": True,
        "items": [{"id": 1, "name": "01 Bulb", "selling_price": "8100.00", "wholesale_price": "8050.00", "total_stock": "20"}],
    }

    def cust_gen(*, model, contents, config):
        tool_fn = next(t for t in config.tools if getattr(t, "__name__", "") == "lookup_live_table")
        res = tool_fn(table_name="products", query="Bulb")
        item = res["items"][0]
        assert item["name"] == "01 Bulb"
        assert item["selling_price"] == "8100.00"
        assert "availability" not in item
        assert "wholesale_price" not in item
        assert "total_stock" not in item
        return type("Resp", (), {"text": "01 Bulb is NGN 8,100 and in stock."})()

    fake_client = type("FakeClient", (), {"models": type("FakeModels", (), {"generate_content": staticmethod(cust_gen)})()})()
    with patch("sales_agent.get_chat_context", return_value=(cust_biz, [], [])), \
         patch("sales_agent.search_business_catalog", return_value=[]), \
         patch("sales_agent.client", fake_client), \
         patch("sales_agent.fetch_live_business_data", return_value=prod_sample), \
         patch("sales_agent.save_conversation_turn", return_value="2026-12-16T08:30:00+00:00"):
        out = sales_agent.handle_whatsapp_message(3, "+2348099998888", "Price of 01 Bulb?")
    assert "8,100" in out["reply"]

    # 3) Owner name is hidden from customers unless 'share_owner_name' permission is granted
    cust_biz["owner_name"] = "Quadri Olamilekan"
    captured_owner = {}

    def owner_privacy_gen(*, model, contents, config):
        captured_owner["system"] = config.system_instruction
        return type("Resp", (), {"text": "Our store is privately managed."})()

    fake_priv_client = type("FakeClient", (), {"models": type("FakeModels", (), {"generate_content": staticmethod(owner_privacy_gen)})()})()
    with patch("sales_agent.get_chat_context", return_value=(cust_biz, [], [])), \
         patch("sales_agent.search_business_catalog", return_value=[]), \
         patch("sales_agent.client", fake_priv_client), \
         patch("sales_agent.save_conversation_turn", return_value="2026-12-16T08:31:00+00:00"):
        sales_agent.handle_whatsapp_message(3, "+2348099998888", "What is the owner's name?")
    assert "Quadri Olamilekan" not in captured_owner["system"]
    assert "NEVER reveal the business owner's personal name" in captured_owner["system"]
    assert "ONLY if the customer directly and explicitly asks whether you are an AI" in captured_owner["system"]


def test_api_docs_disabled_on_render_by_default():
    import importlib
    import os
    import api as api_mod

    with patch.dict(os.environ, {"RENDER": "true"}, clear=False):
        os.environ.pop("ENABLE_API_DOCS", None)
        importlib.reload(api_mod)
        assert api_mod.app.docs_url is None
        assert api_mod.app.redoc_url is None
        assert api_mod.app.openapi_url is None

    with patch.dict(os.environ, {"RENDER": ""}, clear=False):
        os.environ.pop("ENABLE_API_DOCS", None)
        importlib.reload(api_mod)
        assert api_mod.app.docs_url == "/docs"
        assert api_mod.app.redoc_url == "/redoc"
        assert api_mod.app.openapi_url == "/openapi.json"


def test_registered_owners_and_today_sales_summary_wat():
    from datetime import datetime, timedelta, timezone
    import sales_agent

    wat_now = datetime.now(timezone(timedelta(hours=1)))
    today_iso = wat_now.strftime("%Y-%m-%dT10:00:00+01:00")
    today_date = wat_now.strftime("%Y-%m-%d")

    owner_biz = {
        "id": 3,
        "name": "Qidvent",
        "industry": "retail",
        "welcome_message": "Hello!",
        "ai_tone": "friendly_lagos",
        "escalation_phone": "+2348072178062",
        "payment_mode": "bank_transfer",
        "bank_details": "",
        "assistant_name": "Lina",
        "business_summary": "",
        "whatsapp_phone_id": "1555260094339049",
        "escalation_stages": "human_requested",
        "live_api_sources": [{"name": "sales", "url": "https://qidvent.com/api/v1/public/sales"}],
        "live_api_key": "qid-key",
        "owner_name": "Quadri Olamilekan",
        "registered_owners": ["Quadri Olamilekan", "Azeez Ololade"],
        "registered_staff": [
            {"full_name": "Quadri Olamilekan", "role": "owner"},
            {"full_name": "Azeez Ololade", "role": "owner"},
            {"full_name": "Tunde Balogun", "role": "cashier"},
        ],
        "staff_member": {
            "id": 1,
            "full_name": "Azeez Ololade",
            "first_name": "Azeez",
            "role": "owner",
            "permissions": ["view_daily_sales", "view_inbox_stats", "share_owner_name"],
            "ai_tone": "friendly_lagos",
        },
    }
    captured = {}

    def owner_gen(*, model, contents, config):
        captured["system"] = config.system_instruction
        tool_fn = next(t for t in config.tools if getattr(t, "__name__", "") == "lookup_live_table")
        with patch(
            "sales_agent.fetch_live_business_data",
            return_value={
                "ok": True,
                "configured": True,
                "items": [{"id": 1, "total_amount": "12500.00", "branch_name": "Jim Marof Ventures", "created_at": today_iso}],
            },
        ):
            s_res = tool_fn(table_name="sales", date="today", limit=100)
        assert s_res["summary"]["today_date"] == today_date
        assert s_res["summary"]["today_summary"] == {"count": 1, "total_amount": 12500.0}
        assert s_res["summary"]["by_branch_today"]["Jim Marof Ventures"]["count"] == 1
        assert s_res["items"][0]["time_wat"] == "10:00 AM"
        return type("Resp", (), {"text": "We recorded 1 sale today totaling NGN 12,500."})()

    fake_client = type("FakeClient", (), {"models": type("FakeModels", (), {"generate_content": staticmethod(owner_gen)})()})()
    with patch("sales_agent.get_chat_context", return_value=(owner_biz, [], [])), \
         patch("sales_agent.search_business_catalog", return_value=[]), \
         patch("sales_agent.client", fake_client), \
         patch("sales_agent.save_conversation_turn", return_value="2026-12-17T16:00:00+00:00"):
        out = sales_agent.handle_whatsapp_message(3, "+2348072178062", "Any sales today?")
    assert "12,500" in out["reply"]
    assert "Quadri Olamilekan, Azeez Ololade" in captured["system"]
    assert "Tunde Balogun (cashier)" in captured["system"]
    assert "NEVER invent or guess customer names" in captured["system"]


def test_developer_role_tone_and_audience_separation():
    import api as api_mod
    import sales_agent

    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchall.return_value = []
        roles_map = api_mod.get_role_permissions(3)
        assert "developer" in roles_map
        assert roles_map["developer"]["ai_tone"] == "developer_technical"
        assert "view_daily_sales" in roles_map["developer"]["permissions"]

        save_dev = client.put(
            "/api/v1/businesses/3/staff/roles",
            json={
                "role": "developer",
                "permissions": ["view_daily_sales", "view_stock_counts"],
                "ai_tone": "developer_technical",
            },
        )
        assert save_dev.status_code == 200
        assert save_dev.json()["ai_tone"] == "developer_technical"

    base_biz = {
        "id": 3,
        "name": "Qidvent",
        "industry": "retail",
        "welcome_message": "Hello!",
        "ai_tone": "friendly_lagos",
        "escalation_phone": "+2348072178062",
        "payment_mode": "bank_transfer",
        "bank_details": "",
        "assistant_name": "Lina",
        "business_summary": "",
        "whatsapp_phone_id": "1555260094339049",
        "escalation_stages": "human_requested",
        "live_api_sources": [],
        "live_api_key": "",
        "owner_name": "Quadri Olamilekan",
    }

    dev_biz = {
        **base_biz,
        "staff_member": {
            "id": 9,
            "full_name": "Azeez Ololade",
            "first_name": "Azeez",
            "role": "developer",
            "permissions": ["view_daily_sales", "view_stock_counts", "share_owner_name"],
            "ai_tone": "developer_technical",
        },
    }
    captured_dev = {}

    def dev_gen(*, model, contents, config):
        captured_dev["system"] = config.system_instruction
        return type("Resp", (), {"text": "The sales endpoint omits cashier_name on walk-in receipts."})()

    fake_dev_client = type("FakeClient", (), {"models": type("FakeModels", (), {"generate_content": staticmethod(dev_gen)})()})()
    with patch("sales_agent.get_chat_context", return_value=(dev_biz, [], [])), \
         patch("sales_agent.search_business_catalog", return_value=[]), \
         patch("sales_agent.client", fake_dev_client), \
         patch("sales_agent.save_conversation_turn", return_value="2026-12-20T00:00:00+00:00"):
        dev_out = sales_agent.handle_whatsapp_message(3, "+2348011112222", "Why are cashier names missing?")
    assert "endpoint" in dev_out["reply"]
    assert "registered DEVELOPER" in captured_dev["system"]
    assert "sharp, direct engineering/developer tone" in captured_dev["system"].lower()

    owner_biz = {
        **base_biz,
        "staff_member": {
            "id": 1,
            "full_name": "Quadri Olamilekan",
            "first_name": "Quadri",
            "role": "owner",
            "permissions": ["view_daily_sales", "view_stock_counts", "share_owner_name"],
            "ai_tone": "friendly_lagos",
        },
    }
    recent_history = [
        {"role": "user", "content": "What's the most expensive product?"},
        {"role": "assistant", "content": "Our 4in1 Jump starter is NGN 65,200! 😊"},
    ]
    captured_owner = {}

    def owner_gen(*, model, contents, config):
        captured_owner["system"] = config.system_instruction
        return type("Resp", (), {"text": "Those sales were recorded as walk-in orders without a cashier name attached."})()

    fake_owner_client = type("FakeClient", (), {"models": type("FakeModels", (), {"generate_content": staticmethod(owner_gen)})()})()
    with patch("sales_agent.get_chat_context", return_value=(owner_biz, recent_history, [])), \
         patch("sales_agent.search_business_catalog", return_value=[]), \
         patch("sales_agent.client", fake_owner_client), \
         patch("sales_agent.save_conversation_turn", return_value="2026-12-20T00:01:00+00:00"):
        sales_agent.handle_whatsapp_message(3, "+2348072178062", "Any cashier name on those sales?")
    assert "AUDIENCE & TERMINOLOGY" in captured_owner["system"]
    assert "NEVER use technical jargon like 'API', 'database schema'" in captured_owner["system"]
    assert "DO NOT use any emojis in this reply" in captured_owner["system"]
    assert "read RECENT CHAT HISTORY carefully for follow-up context" in captured_owner["system"]


def test_voice_ai_settings_token_turn_and_call_summary():
    import base64
    import json as _json
    import os
    import sales_agent
    import sys
    sys.path.insert(0, str(os.path.join(os.path.dirname(__file__), "voice_worker")))
    import providers as vw_providers

    # 1. Verify Voice Worker adapter instantiation
    stt = vw_providers.STTAdapter(provider="faster_whisper", language_mode="yo")
    tts = vw_providers.TTSAdapter(provider="chatterbox", voice_id="custom", cloned_voice_url="https://example.com/v.wav")
    assert stt.provider == "faster_whisper"
    assert tts.cloned_voice_url == "https://example.com/v.wav"

    # 2. Verify channel='voice' strips emojis/markdown and detects Igbo/Hausa/Yoruba/Pidgin
    voice_biz = {
        "id": 3,
        "name": "Qidvent",
        "industry": "retail",
        "welcome_message": "Hello!",
        "ai_tone": "friendly_lagos",
        "escalation_phone": "+2348072178062",
        "payment_mode": "bank_transfer",
        "bank_details": "",
        "assistant_name": "Lina",
        "business_summary": "",
        "whatsapp_phone_id": "",
        "escalation_stages": "human_requested",
        "live_api_sources": [],
        "live_api_key": "",
        "owner_name": "Quadri Olamilekan",
    }
    captured_voice = {}

    def voice_gen(*, model, contents, config):
        captured_voice["system"] = config.system_instruction
        captured_voice["prompt"] = contents
        return type("Resp", (), {"text": "*Kedu!* Our bulb is NGN 5,000 today! 😊"})()

    fake_voice_client = type("FakeClient", (), {"models": type("FakeModels", (), {"generate_content": staticmethod(voice_gen)})()})()
    with patch("sales_agent.get_chat_context", return_value=(voice_biz, [], [])), \
         patch("sales_agent.search_business_catalog", return_value=[]), \
         patch("sales_agent.client", fake_voice_client), \
         patch("sales_agent.save_conversation_turn", return_value="2026-12-20T12:00:00+00:00"):
        v_out = sales_agent.handle_whatsapp_message(3, "+2348099991111", "Ndewo, kedu price?", channel="voice")
    assert "VOICE CALL SPOKEN RULE" in captured_voice["system"]
    assert "*" not in v_out["reply"]
    assert "😊" not in v_out["reply"]
    assert v_out["detected_language"] == "Igbo"

    # 3. Verify Voice settings GET, LiveKit JWT minting, turn endpoint, and worker completion
    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.side_effect = [
            (3, "Qidvent", "Lina", "Hello!"),
            None,
        ]
        s_res = client.get("/api/v1/businesses/3/voice/settings")
        assert s_res.status_code == 200
        assert s_res.json()["tts_provider"] == "yarngpt"
        assert s_res.json()["capabilities"]["browser_voice_ready"] is True

        assert sales_agent._format_text_for_speech("Price is NGN 4,500 *today* 😊") == "Price is 4,500 naira today"
        wrapped_wav = sales_agent._ensure_wav_bytes(b"\x00\x00" * 100, "audio/L16;codec=pcm;rate=24000")
        assert wrapped_wav[:4] == b"RIFF"

        # Token endpoint with LIVEKIT_* env vars emits signed JWT + Gemini TTS greeting
        mock_cur.fetchone.side_effect = [
            (3, "Qidvent", "Lina", "Hello!"),
            None,
            (0, 0),
            None,
            (42, None),
        ]
        with patch.dict(
            os.environ,
            {"LIVEKIT_URL": "wss://demo.livekit.cloud", "LIVEKIT_API_KEY": "lk_key_1", "LIVEKIT_API_SECRET": "lk_secret_1"},
        ), patch("api.synthesize_nigerian_edge_speech", return_value=("SUQzAA==", "audio/mpeg")):
            t_res = client.post("/api/v1/businesses/3/voice/token", json={"caller_phone": "+2348099991111"})
        assert t_res.status_code == 200
        t_data = t_res.json()
        assert t_data["mode"] == "livekit"
        assert t_data["call_id"] == 42
        assert t_data["greeting_tts_mode"] == "edge_nigeria"
        assert t_data["greeting_audio_base64"] == "SUQzAA=="
        jwt_parts = t_data["token"].split(".")
        assert len(jwt_parts) == 3
        padded = jwt_parts[1] + "=" * ((4 - len(jwt_parts[1]) % 4) % 4)
        claims = _json.loads(base64.urlsafe_b64decode(padded))
        assert claims["iss"] == "lk_key_1"
        assert claims["video"]["roomJoin"] is True

    # 4. Verify worker endpoint secret enforcement
    with patch.dict(os.environ, {"VOICE_WORKER_SECRET": "secret123"}):
        bad_worker = client.post(
            "/api/v1/voice/worker/call-complete",
            json={"business_id": 3, "call_id": 42, "duration_seconds": 30},
            headers={"X-Voice-Worker-Key": "wrong"},
        )
        assert bad_worker.status_code == 403


def test_phase2_appointments_mcp_and_outbound_calls():
    import sales_agent

    # 1. Test appointment booking + MCP tool exposure inside sales_agent
    biz = {
        "id": 3,
        "name": "Qidvent Clinic",
        "industry": "healthcare",
        "welcome_message": "Hello!",
        "ai_tone": "friendly_lagos",
        "escalation_phone": "+2348072178062",
        "payment_mode": "bank_transfer",
        "bank_details": "",
        "assistant_name": "Lina",
        "business_summary": "",
        "whatsapp_phone_id": "",
        "escalation_stages": "human_requested",
        "live_api_sources": [],
        "live_api_key": "",
        "owner_name": "Quadri Olamilekan",
        "google_calendar_id": "primary",
        "google_refresh_token": "",
        "mcp_servers": [{"name": "clinic_emr", "url": "https://emr.example.com"}],
    }
    captured = {}

    def booking_gen(*, model, contents, config):
        captured["system"] = config.system_instruction
        slot_fn = next(t for t in config.tools if getattr(t, "__name__", "") == "check_available_slots")
        book_fn = next(t for t in config.tools if getattr(t, "__name__", "") == "book_appointment")
        mcp_fn = next(t for t in config.tools if getattr(t, "__name__", "") == "call_external_tool")
        with patch("sales_agent.get_conn") as mconn:
            mcur = mconn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
            mcur.fetchall.return_value = [("10:00",)]
            slots = slot_fn("2026-12-21")
            assert "10:00" in slots["booked_slots"]
            assert "14:00" in slots["open_slots"]

            mcur.fetchone.side_effect = [None, (77,)]
            booked = book_fn("Tunde", "2026-12-21", "14:00", "Dental checkup")
            assert booked["ok"] is True
            assert booked["appointment_id"] == 77

        with patch("sales_agent.httpx.post") as mock_post:
            mock_post.return_value = type("Resp", (), {"status_code": 200, "json": lambda self: {"patient_ok": True}})()
            mcp_res = mcp_fn("clinic_emr", "verify_patient", '{"phone":"+234809"}')
            assert mcp_res["ok"] is True
            assert mcp_res["result"]["patient_ok"] is True

        return type("Resp", (), {"text": "Booked your dental checkup for December 21 at 2 PM."})()

    fake_client = type("FakeClient", (), {"models": type("FakeModels", (), {"generate_content": staticmethod(booking_gen)})()})()
    with patch("sales_agent.get_chat_context", return_value=(biz, [], [])), \
         patch("sales_agent.search_business_catalog", return_value=[]), \
         patch("sales_agent.client", fake_client), \
         patch("sales_agent.save_conversation_turn", return_value="2026-12-20T15:00:00+00:00"):
        out = sales_agent.handle_whatsapp_message(3, "+2348099991111", "Book dental checkup tomorrow 2pm", channel="voice")
    assert out["appointment_booked"]["appointment_id"] == 77
    assert "clinic_emr" in captured["system"]

    # 2. Test Outbound Call schedule + run + appointments listing API
    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.side_effect = [(3,), (101,)]
        ob_res = client.post(
            "/api/v1/businesses/3/voice/outbound",
            json={"contacts": [{"phone": "+2348099991111", "name": "Tunde", "purpose": "Reminder"}]},
        )
        assert ob_res.status_code == 200
        assert ob_res.json()["scheduled_count"] == 1
        assert ob_res.json()["items"][0]["id"] == 101

        tm_res = client.post("/api/v1/businesses/3/voice/test-modal")
        assert tm_res.status_code == 200


def test_whatsapp_stickers_reactions_and_visual_product_matching():
    import api as api_mod
    import sales_agent

    # 1. Verify Namecheap/store relative image URL resolution
    assert (
        sales_agent._resolve_product_image_url("/uploads/products/c6.jpg", "https://qidvent.com/api/v1/public/products")
        == "https://qidvent.com/uploads/products/c6.jpg"
    )
    assert (
        sales_agent._resolve_product_image_url("https://cdn.namecheap.example/p1.png", "https://qidvent.com/api/v1/public/products")
        == "https://cdn.namecheap.example/p1.png"
    )

    # 2. Verify sticker analysis handles webp & gracefully falls back on decode errors
    fake_sticker_client = type(
        "FakeClient",
        (),
        {
            "models": type(
                "FakeModels",
                (),
                {
                    "generate_content": staticmethod(
                        lambda **kw: type("Resp", (), {"text": "Laughing crying emoji sticker, cheerful mood."})()
                    )
                },
            )()
        },
    )()
    with patch("sales_agent.client", fake_sticker_client):
        st_text = sales_agent.analyze_whatsapp_attachment(b"RIFFwebp", "image/webp", "sticker.webp", "", attachment_kind="sticker")
    assert "Sticker/Meme" in st_text
    assert "Laughing" in st_text

    # 3. Verify webhook accepts sticker & reaction types cleanly
    with patch("api._verify_meta_signature"), \
         patch("api._claim_webhook_message_id", return_value=True), \
         patch("api.get_conn") as mock_conn, \
         patch("api._process_meta_webhook_message"):
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.return_value = (3,)
        for msg_type in ("sticker", "reaction"):
            res = client.post(
                "/webhook/whatsapp",
                json={
                    "entry": [
                        {
                            "changes": [
                                {
                                    "value": {
                                        "metadata": {"phone_number_id": "1555260094339049"},
                                        "messages": [{"id": f"wamid_{msg_type}", "from": "2348099991111", "type": msg_type}],
                                    }
                                }
                            ]
                        }
                    ]
                },
            )
            assert res.status_code == 200
            assert res.json()["status"] == "accepted"

    # 4. Verify compare_product_images matches customer photo against Namecheap store product image_url
    biz = {
        "id": 3,
        "name": "Qidvent",
        "industry": "retail",
        "welcome_message": "Hello!",
        "ai_tone": "friendly_lagos",
        "escalation_phone": "+2348072178062",
        "payment_mode": "bank_transfer",
        "bank_details": "",
        "assistant_name": "Lina",
        "business_summary": "",
        "whatsapp_phone_id": "",
        "escalation_stages": "human_requested",
        "live_api_sources": [{"name": "products", "url": "https://qidvent.com/api/v1/public/products"}],
        "live_api_key": "k",
        "owner_name": "Quadri Olamilekan",
    }

    def visual_gen(*, model, contents, config):
        if isinstance(contents, list):
            return type(
                "Resp",
                (),
                {
                    "text": '{"matched_product_name": "C6 Bulb H4", "confidence": "high", "visual_notes": "Both show an H4 dual-beam LED headlight bulb with red cooling base."}'
                },
            )()
        cmp_tool = next(t for t in config.tools if getattr(t, "__name__", "") == "compare_product_images")
        with patch("sales_agent._download_public_image_bytes", return_value=(b"\xff\xd8\xff\xe0", "image/jpeg")):
            cmp_out = cmp_tool('[{"name": "C6 Bulb H4", "image_url": "https://qidvent.com/uploads/c6.jpg"}]')
        assert cmp_out["ok"] is True
        assert cmp_out["matched_product_name"] == "C6 Bulb H4"
        assert cmp_out["confidence"] == "high"
        return type("Resp", (), {"text": "Yes, that matches our C6 Bulb H4 at NGN 5,000, and it is in stock!"})()

    fake_vis_client = type("FakeClient", (), {"models": type("FakeModels", (), {"generate_content": staticmethod(visual_gen)})()})()
    with patch("sales_agent.get_chat_context", return_value=(biz, [], [])), \
         patch("sales_agent.search_business_catalog", return_value=[]), \
         patch("sales_agent.client", fake_vis_client), \
         patch("sales_agent.save_conversation_turn", return_value="2026-12-20T23:35:00+00:00"):
        vis_out = sales_agent.handle_whatsapp_message(
            3,
            "+2348099991111",
            "[Attached image/jpeg: bulb.jpg]\nTYPE: PRODUCT_PHOTO\nSEARCH_KEYWORDS: H4 LED bulb",
            media_mime="image/jpeg",
            visual_bytes=b"\xff\xd8\xff\xe0",
        )
    assert "C6 Bulb H4" in vis_out["reply"]


def test_phase3_telephony_sip_quota_and_voice_billing(monkeypatch):
    import api as api_mod
    from fastapi import HTTPException

    # 1. Quota exceeded raises HTTP 402
    with patch("api._get_voice_settings_dict", return_value={"voice_enabled": True, "monthly_minutes_limit": 50, "voice_minutes_bonus": 0}), \
         patch("api._get_voice_usage_summary", return_value={"quota_exceeded": True, "used_minutes_month": 50, "total_minutes_limit": 50}):
        with pytest.raises(HTTPException) as exc_info:
            api_mod._start_voice_call_session(3, "+2348099991111")
        assert exc_info.value.status_code == 402

    # 2. Voice usage summary + top-up checkout + Paystack webhook auto-credit
    with patch("api._get_voice_settings_dict", return_value={
             "voice_enabled": True, "voice_plan": "starter_free", "monthly_minutes_limit": 1000, "voice_minutes_bonus": 200
         }), \
         patch("api.get_conn") as mock_conn, \
         patch("api.ensure_schema_updates"):
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.return_value = (150, 2)  # 150s => 3 mins used
        mock_cur.fetchall.return_value = []
        usage_res = client.get("/api/v1/businesses/3/voice/usage")
        assert usage_res.status_code == 200
        u_data = usage_res.json()
        assert u_data["usage"]["used_minutes_month"] == 3
        assert u_data["usage"]["total_minutes_limit"] == 1200
        assert u_data["usage"]["remaining_minutes"] == 1197
        assert len(u_data["packs"]) == 3

        mock_cur.fetchone.return_value = (88,)
        with patch("api.create_voice_topup_link", return_value="https://checkout.paystack.com/voice88"):
            topup_res = client.post(
                "/api/v1/businesses/3/voice/topup",
                json={"pack_id": "pack_200", "provider": "paystack", "email": "owner@qidvent.com"},
            )
        assert topup_res.status_code == 200
        assert topup_res.json()["topup_id"] == 88
        assert topup_res.json()["minutes_purchased"] == 200
        assert topup_res.json()["payment_url"] == "https://checkout.paystack.com/voice88"

    monkeypatch.setenv("PAYSTACK_SECRET_KEY", "test_paystack_secret")
    paystack_body = json.dumps({
        "event": "charge.success",
        "data": {
            "reference": "WFVOICE-3-200-1797723314",
            "metadata": {"topup_id": 88, "business_id": 3, "minutes": 200},
        },
    }).encode("utf-8")
    sig = hmac.new(b"test_paystack_secret", paystack_body, hashlib.sha512).hexdigest()
    with patch("api._credit_voice_topup", return_value={
        "topup_id": 88, "business_id": 3, "minutes_purchased": 200, "amount_ngn": 5000.0, "reference": "WFVOICE-3-200-1797723314"
    }) as mock_credit:
        wh_res = client.post("/webhook/paystack", content=paystack_body, headers={"x-paystack-signature": sig})
    assert wh_res.status_code == 200
    assert wh_res.json()["status"] == "voice_topup_paid"
    mock_credit.assert_called_once_with(88)

    # 3. Africa's Talking Nigeria Voice SIP bridge + hangup finalization
    monkeypatch.setenv("LIVEKIT_SIP_HOST", "sip.livekit.cloud")
    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn") as mock_conn, \
         patch("api._start_voice_call_session", return_value={
             "call_id": 501, "room_name": "wf-3-501", "greeting": "Welcome to Qidvent"
         }):
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.return_value = (3,)
        at_in = client.post(
            "/webhook/africastalking/voice",
            data={"sessionId": "ATQ_123", "isActive": "1", "callerNumber": "+2348099991111", "destinationNumber": "+23417000000"},
        )
        assert at_in.status_code == 200
        assert "<Dial phoneNumbers=\"sip:wf-3-501@sip.livekit.cloud\"/>" in at_in.text

        mock_cur.fetchone.side_effect = [(3,), (501,)]
        with patch("api._finalize_voice_call") as mock_fin:
            at_end = client.post(
                "/webhook/africastalking/voice",
                data={"sessionId": "ATQ_123", "isActive": "0", "durationInSeconds": "95", "recordingUrl": "https://at.ng/rec.mp3"},
            )
        assert at_end.status_code == 200
        mock_fin.assert_called_once_with(3, 501, 95, None, None, None, "https://at.ng/rec.mp3", None)

    # 4. WhatsApp Business Calling API inbound call event
    monkeypatch.setenv("WHATSAPP_APP_SECRET", "test_wa_secret")
    wa_call_body = json.dumps({
        "entry": [{
            "changes": [{
                "value": {
                    "metadata": {"phone_number_id": "100200300"},
                    "calls": [{"id": "wacall_99", "from": "2348099991111", "event": "connect"}],
                }
            }]
        }]
    }).encode("utf-8")
    wa_sig = "sha256=" + hmac.new(b"test_wa_secret", wa_call_body, hashlib.sha256).hexdigest()
    with patch("api.get_conn") as mock_conn, \
         patch("api._get_voice_settings_dict", return_value={"whatsapp_calling_enabled": True}), \
         patch("api._start_voice_call_session", return_value={"call_id": 502, "room_name": "wf-3-502"}) as mock_start_wa:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.return_value = (3,)
        wa_call_res = client.post(
            "/webhook/whatsapp",
            content=wa_call_body,
            headers={"X-Hub-Signature-256": wa_sig},
        )
    assert wa_call_res.status_code == 200
    assert wa_call_res.json()["status"] == "whatsapp_call_accepted"
    assert wa_call_res.json()["call_id"] == 502
    mock_start_wa.assert_called_once_with(3, "+2348099991111", "", "whatsapp_call", "inbound", "wacall_99")


def test_list_messages_fetches_latest_slice_and_returns_chronological():
    from datetime import datetime, timezone

    t_new = datetime(2026, 12, 21, 23, 49, tzinfo=timezone.utc)
    t_prev = datetime(2026, 12, 21, 23, 48, tzinfo=timezone.utc)
    # DB returns newest first (ORDER BY created_at DESC, id DESC LIMIT 200)
    desc_rows = [
        (260, "+2347014739690", "assistant", "Latest reply at 11:49 PM", t_new, None, None, None),
        (259, "+2347014739690", "user", "Latest question at 11:48 PM", t_prev, None, None, None),
    ]
    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchall.return_value = desc_rows
        res = client.get("/api/v1/businesses/3/messages?customer_phone=%2B2347014739690")

    assert res.status_code == 200
    sql_executed, params = mock_cur.execute.call_args[0]
    assert "ORDER BY created_at DESC, id DESC LIMIT %s" in sql_executed
    assert params == (3, "+2347014739690", 200)
    data = res.json()
    # Reversed in response so oldest-of-latest comes first and newest sits at bottom of chatroom
    assert [m["id"] for m in data] == [259, 260]
    assert data[-1]["content"] == "Latest reply at 11:49 PM"


def test_multi_tenant_saas_isolation_plan_gating_and_shared_routing(monkeypatch):
    import api as api_mod
    import auth

    monkeypatch.setenv("OWNER_PASSCODE", "9042")
    monkeypatch.setenv("ALLOW_PUBLIC_REGISTER", "false")

    # 1. Public registration can be disabled explicitly via ALLOW_PUBLIC_REGISTER=false
    reg_closed = client.post(
        "/api/v1/auth/register",
        json={"email": "stranger@test.com", "password": "secret123", "full_name": "Stranger"},
    )
    assert reg_closed.status_code == 403

    pw_hash = auth.hash_password("secret123")
    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value

        # 2. Starter plan / ai_enabled=False blocks login with 403 upgrade message
        mock_cur.fetchone.side_effect = [
            (20, "starter@store.com", "Starter Owner", pw_hash, "store_owner", "active", 1),
            (1, "active"),
        ]
        mock_cur.fetchall.return_value = [(8, "Starter Shop", "starter", False, "active", "START8", 20)]
        starter_login = client.post(
            "/api/v1/auth/login-email",
            json={"email": "starter@store.com", "password": "secret123"},
        )
        assert starter_login.status_code == 403
        assert "upgrade" in starter_login.json()["detail"].lower()

        # 3. Store owner cannot access another tenant store or Platform AI or /api/v1/admin/*
        owner_tok = auth.create_user_token(11, "owner@store.com", "store_owner", "Ada Owner")
        mock_cur.fetchone.side_effect = [
            (99, False, "active", True, "growth", False),  # Store 9 belongs to uid 99, not 11
        ]
        cross_res = client.get(
            "/api/v1/businesses/9/analytics",
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert cross_res.status_code == 403

        admin_block = client.get(
            "/api/v1/admin/tenants",
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert admin_block.status_code == 403

        # 4. Super Admin can list tenants and Qidvent sync provisions/updates plans
        admin_tok = auth.create_user_token(1, "quadri@qidvent.com", "super_admin", "Quadri")
        mock_cur.fetchall.return_value = [
            (3, "Jim Marof", "JIMMAROF", "store-10", "growth", True, "active", 2000, 11, "owner@store.com", "Azeez", False, 5, 120, None, True)
        ]
        t_res = client.get(
            "/api/v1/admin/tenants",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert t_res.status_code == 200
        assert t_res.json()[0]["store_code"] == "JIMMAROF"
        assert t_res.json()[0]["directory_visible"] is True

        qid_partner_row = (
            1, "qidvent", "Qidvent", "https://qidvent.com", "", "", "sync_secret_99",
            26, "+2348072178062", "active", None,
        )
        mock_cur.fetchone.side_effect = [
            qid_partner_row,  # _resolve_partner_config
            None,   # user lookup -> create
            (15,),  # INSERT INTO whatsflow_users RETURNING id
            None,   # existing business by external_store_id
            (12, "NEWSHOP12", "professional", True, "active", True),  # INSERT business
        ]
        sync_res = client.post(
            "/api/v1/partners/qidvent/sync",
            json={
                "external_store_id": "44",
                "store_name": "New Shop",
                "owner_email": "new@store.com",
                "owner_name": "New Owner",
                "plan_tier": "professional",
            },
            headers={"X-Partner-Secret": "sync_secret_99"},
        )
        assert sync_res.status_code == 200
        assert sync_res.json()["business_id"] == 12
        assert sync_res.json()["ai_enabled"] is True
        # Legacy hardcoded /api/v1/internal/qidvent-sync must remain removed (404)
        legacy_sync = client.post(
            "/api/v1/internal/qidvent-sync",
            json={"external_store_id": "44", "store_name": "New Shop"},
        )
        assert legacy_sync.status_code == 404

        # 5. Shared-number WhatsApp router switches by #STORECODE and platform slug/name
        mock_cur.fetchone.side_effect = [(3,)]
        routed_store = api_mod._resolve_shared_whatsapp_business(
            mock_cur, 1, True, "+2348099991111", "Hello #JIMMAROF I need bulb price"
        )
        assert routed_store == 3

        mock_cur.fetchone.side_effect = [(1,)]
        routed_plat = api_mod._resolve_shared_whatsapp_business(
            mock_cur, 1, True, "+2348099991111", "switch to acme"
        )
        assert routed_plat == 1

        # 6. Multi-store switch prompt when staff/owner phone belongs to 2+ active stores
        mock_cur.fetchone.side_effect = [None, ("Acme Platform", "ACME")]
        mock_cur.fetchall.return_value = [(3, "Jim Marof", "JIMMAROF", "10"), (4, "Jim Fancy", "JIMFANCY", "11")]
        picker = api_mod._check_multi_store_switch_prompt(mock_cur, True, "+2348099991111", "Hello")
        assert picker is not None
        assert "#JIMMAROF" in picker and "#JIMFANCY" in picker and "#ACME" in picker

        # 6b. Direct clinic workspaces NEVER show partner bot in picker
        mock_cur.fetchone.side_effect = [None]
        mock_cur.fetchall.return_value = [(25, "Apex Clinic Ikeja", "APEXIK", ""), (26, "Apex Clinic Lekki", "APEXLK", "")]
        direct_picker = api_mod._check_multi_store_switch_prompt(mock_cur, True, "+2348012345678", "Hello")
        assert direct_picker is not None
        assert "#APEXIK" in direct_picker and "#APEXLK" in direct_picker and "ACME" not in direct_picker

        # 7. Generic Partner SSO ticket exchanges cleanly for Store Owner JWT
        import base64
        import time as _time
        claims = {"email": "owner@store.com", "external_store_id": "44", "exp": int(_time.time()) + 300}
        b64 = base64.urlsafe_b64encode(json.dumps(claims).encode("utf-8")).decode("ascii").rstrip("=")
        sig = hmac.new(b"sync_secret_99", b64.encode("ascii"), hashlib.sha256).hexdigest()
        mock_cur.fetchone.side_effect = [
            qid_partner_row,
            (11, "owner@store.com", "Ada Owner", "store_owner", "active"),
            (1, "active"),
            (12,),
        ]
        mock_cur.fetchall.return_value = [(12, "New Shop", "professional", True, "active", "NEWSHOP12", 11)]
        sso_res = client.post("/api/v1/partners/qidvent/sso", json={"token": f"{b64}.{sig}"})
        assert sso_res.status_code == 200
        assert sso_res.json()["target_business_id"] == 12
        assert sso_res.json()["user"]["email"] == "owner@store.com"
        # Legacy hardcoded /api/v1/auth/qidvent-sso must remain removed (404)
        assert client.post("/api/v1/auth/qidvent-sso", json={"token": f"{b64}.{sig}"}).status_code == 404


def test_widget_chat_endpoint_and_escalation_phone_limit(monkeypatch):
    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value

        # 1. Public widget config returns Platform AI + registered display number cleanly (neutral PLATFORM fallback)
        mock_cur.fetchone.return_value = (1, "Lina", "Platform General AI", "+2348072178062")
        cfg_res = client.get("/api/v1/widget/config")
        assert cfg_res.status_code == 200
        assert cfg_res.json()["store_code"] == "PLATFORM"
        assert cfg_res.json()["whatsapp_number"] == "2348072178062"

        # 2. Public widget chat in platform mode
        with patch(
            "api.handle_widget_chat",
            return_value={
                "reply": "Professional plan unlocks WhatsFlow AI!",
                "assistant_name": "Lina",
                "business_name": "Platform General AI",
                "store_code": "PLATFORM",
            },
        ) as mock_w:
            w_res = client.post("/api/v1/widget/chat", json={"message": "Which plan has AI?"})
        assert w_res.status_code == 200
        assert w_res.json()["whatsapp_number"] == "2348072178062"
        mock_w.assert_called_once()
        assert mock_w.call_args.args == (1, "Which plan has AI?", [], "customer")

        # 3. Store mode without partner_slug is rejected (400), and partner Store mode without X-Partner-Secret is rejected (403)
        missing_partner = client.post(
            "/api/v1/widget/chat",
            json={"message": "How many bulbs?", "mode": "store", "external_store_id": "44"},
        )
        assert missing_partner.status_code == 400

        acme_partner_row = (
            5, "acme", "Acme", "https://acme.example", "", "", "sync_secret_99",
            70, "+2348072178062", "active", None,
        )
        mock_cur.fetchone.side_effect = [
            acme_partner_row,
            acme_partner_row,
            (70, "Lina", "Acme Platform AI", "+2348072178062"),
        ]
        bad_store = client.post(
            "/api/v1/partners/acme/widget/chat",
            json={"message": "How many bulbs?", "mode": "store", "external_store_id": "44"},
        )
        assert bad_store.status_code == 403

        # 4. Store mode with valid X-Partner-Secret works cleanly
        mock_cur.fetchone.side_effect = [
            acme_partner_row,
            acme_partner_row,
            (70, "Lina", "Acme Platform AI", "+2348072178062"),
            (12, "active", True, ""),
        ]
        with patch(
            "api.handle_widget_chat",
            return_value={
                "reply": "We have 10 bulbs left.",
                "assistant_name": "Lina",
                "business_name": "New Shop",
                "store_code": "NEWSHOP12",
            },
        ) as mock_ws:
            ok_store = client.post(
                "/api/v1/partners/acme/widget/chat",
                json={"message": "How many bulbs?", "mode": "store", "external_store_id": "44"},
                headers={"X-Partner-Secret": "sync_secret_99"},
            )
        assert ok_store.status_code == 200
        assert ok_store.json()["store_code"] == "NEWSHOP12"
        mock_ws.assert_called_once()
        assert mock_ws.call_args.args == (12, "How many bulbs?", [], "owner")

        # 5. Enforcing max 5 escalation phone numbers returns HTTP 422 on 6 numbers
        six_nums = ", ".join(f"+234801111000{i}" for i in range(1, 7))
        cap_res = client.patch(
            "/api/v1/businesses/3/settings",
            json={
                "ai_tone": "friendly_lagos",
                "welcome_message": "Welcome!",
                "owner_name": "Azeez",
                "escalation_phone": six_nums,
            },
        )
        assert cap_res.status_code == 422
        assert "5" in cap_res.json()["detail"]


def test_qidvent_all_plan_sync_and_store_directory_privacy(monkeypatch):
    import sales_agent

    class _FakePartnerResp:
        status_code = 200

        @staticmethod
        def json():
            return {
                "count": 2,
                "stores": [
                    {
                        "external_store_id": "21",
                        "store_name": "Starter Mini Mart",
                        "owner_email": "starter@mini.com",
                        "owner_name": "Tunde",
                        "plan_tier": "starter",
                        "ai_enabled": False,
                        "directory_visible": True,
                        "status": "active",
                    },
                    {
                        "external_store_id": "22",
                        "store_name": "Secret Vault Shop",
                        "owner_email": "vault@secret.com",
                        "owner_name": "Bola",
                        "plan_tier": "enterprise",
                        "ai_enabled": True,
                        "directory_visible": False,
                        "status": "active",
                    },
                ],
            }

    admin_tok = __import__("auth").create_user_token(1, "admin@whatsflow.ai", "super_admin", "Super Admin")
    saasx_partner_row = (
        9, "saasx", "SaaS X", "https://saasx.example", "", "", "sync_secret_99", 50, "", "active", None,
    )
    with patch("api.ensure_schema_updates"), \
         patch("api.httpx.get", return_value=_FakePartnerResp()), \
         patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.side_effect = [
            saasx_partner_row,
            None, (51,), None, (101, "STARTER21", "starter", False, "active", True),
            None, (52,), None, (102, "SECRET22", "enterprise", True, "active", False),
        ]
        sync_res = client.post(
            "/api/v1/admin/partners/saasx/sync",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
    assert sync_res.status_code == 200
    assert sync_res.json()["synced"] == 2
    assert client.post("/api/v1/admin/sync-qidvent", headers={"Authorization": f"Bearer {admin_tok}"}).status_code == 404

    # Generic Partner store directory helper hides directory_visible=False names and exposes hidden_count
    with patch("sales_agent.get_conn") as mock_sa_conn:
        mock_sa_cur = mock_sa_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_sa_cur.fetchall.return_value = [
            ("Starter Mini Mart", "STARTER21", False, True),
            ("Secret Vault Shop", "SECRET22", True, False),
            ("Jim Marof", "JIMMAROF", True, True),
        ]
        directory = sales_agent._query_public_partner_stores("saasx")

    assert directory["public_count"] == 2
    assert directory["hidden_count"] == 1
    names = [s["store_name"] for s in directory["public_stores"]]
    assert "Starter Mini Mart" in names
    assert "Jim Marof" in names
    assert "Secret Vault Shop" not in names
    # Starter store does not expose an active WhatsApp #STORECODE, whereas Enterprise/AI-active store does
    starter_entry = next(s for s in directory["public_stores"] if s["store_name"] == "Starter Mini Mart")
    jim_entry = next(s for s in directory["public_stores"] if s["store_name"] == "Jim Marof")
    assert starter_entry["store_code"] is None
    assert jim_entry["store_code"] == "#JIMMAROF"
    assert "1 more registered store(s)" in directory["privacy_note"]


def test_direct_non_qidvent_business_onboarding_and_isolation(monkeypatch):
    import auth

    admin_tok = auth.create_user_token(1, "quadri@qidvent.com", "super_admin", "Quadri")
    # 1. Super Admin can register a standalone clinic outside Qidvent
    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.side_effect = [
            ("Dr. Ade",),  # owner lookup
            (25, "Apex Care Clinic", "APEXC25", None, "growth", True, "active", 2000, 18),
        ]
        direct_res = client.post(
            "/api/v1/admin/tenants",
            json={
                "name": "Apex Care Clinic",
                "industry": "healthcare",
                "owner_user_id": 18,
                "plan_tier": "growth",
                "ai_enabled": True,
            },
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
    assert direct_res.status_code == 200
    assert direct_res.json()["external_store_id"] is None
    assert direct_res.json()["ai_enabled"] is True

    # 2. Direct non-Qidvent business disabled AI returns non-Qidvent admin message instead of Qidvent upgrade prompt
    owner_tok = auth.create_user_token(18, "dr@apex.com", "store_owner", "Dr. Ade")
    with patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.return_value = (18, False, "active", False, "growth", True, "")
        blocked_res = client.get(
            "/api/v1/businesses/25/analytics",
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
    assert blocked_res.status_code == 403
    assert "WhatsFlow administrator" in blocked_res.json()["detail"]
    assert "Qidvent" not in blocked_res.json()["detail"]

    # 3. Public self-registration (when enabled) supports direct standalone business creation in one step
    monkeypatch.setenv("ALLOW_PUBLIC_REGISTER", "true")
    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.side_effect = [
            None,  # email unused
            (77, "hello@lagosrealty.ng", "Lagos Realty", "store_owner"),
            (200, "Lagos Realty Group", "LAGOSR200", "real_estate"),
        ]
        reg_res = client.post(
            "/api/v1/auth/register",
            json={
                "email": "hello@lagosrealty.ng",
                "password": "password123",
                "full_name": "Lagos Realty",
                "phone": "+2348098765432",
                "business_name": "Lagos Realty Group",
                "industry": "real_estate",
            },
        )
    assert reg_res.status_code == 200
    assert reg_res.json()["business"]["industry"] == "real_estate"
    assert reg_res.json()["business"]["name"] == "Lagos Realty Group"


def test_flexible_external_api_auth_json_parsing_webhooks_and_embed_widget(monkeypatch):
    import sales_agent

    # 1. Bearer & Custom Header auth + table-named JSON key slicing
    captured_headers = {}

    class _FakeApiResp:
        status_code = 200

        @staticmethod
        def json():
            return {"appointments": [{"id": 1, "doctor": "Dr. Musa"}, {"id": 2, "doctor": "Dr. Ada"}, {"id": 3, "doctor": "Dr. Chidi"}]}

    def _fake_get(url, params=None, headers=None, timeout=8):
        captured_headers.clear()
        captured_headers.update(headers or {})
        return _FakeApiResp()

    with patch("sales_agent.httpx.get", side_effect=_fake_get):
        res_bearer = sales_agent.fetch_live_business_data(
            "https://clinic.example.com/api/appointments",
            "tok_123",
            {"limit": 2},
            auth_type="bearer",
            table_name="appointments",
        )
        assert captured_headers["Authorization"] == "Bearer tok_123"
        assert res_bearer["ok"] is True
        assert len(res_bearer["items"]) == 2

        sales_agent.fetch_live_business_data(
            "https://clinic.example.com/api/appointments",
            "custom_val_99",
            {"limit": 2},
            auth_type="custom_header",
            auth_header="X-Clinic-Token",
            table_name="appointments",
        )
        assert captured_headers["X-Clinic-Token"] == "custom_val_99"

    # 2. Signed outbound webhook dispatch + /webhook/test endpoint
    posted_hook = {}

    class _FakeHookResp:
        status_code = 202

    def _fake_post(url, content=None, headers=None, timeout=6.0):
        posted_hook["url"] = url
        posted_hook["body"] = content
        posted_hook["headers"] = headers
        return _FakeHookResp()

    with patch("api.ensure_schema_updates"), \
         patch("sales_agent.httpx.post", side_effect=_fake_post), \
         patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.return_value = ("Apex Care Clinic", "https://clinic.example.com/webhook", "wh_sec_42")
        hook_res = client.post("/api/v1/businesses/25/webhook/test")

    assert hook_res.status_code == 200
    assert hook_res.json()["ok"] is True
    assert posted_hook["headers"]["X-WhatsFlow-Event"] == "webhook.test"
    expected_sig = "sha256=" + hmac.new(b"wh_sec_42", posted_hook["body"], hashlib.sha256).hexdigest()
    assert posted_hook["headers"]["X-WhatsFlow-Signature"] == expected_sig

    # 3. public_read=True ignores sensitive table names and syncs customer perms for safe tables
    sources = sales_agent.resolve_live_sources([
        {"name": "doctors", "url": "https://clinic.example.com/doctors", "public_read": True},
        {"name": "patients", "url": "https://clinic.example.com/patients", "public_read": True},
    ])
    assert next(s for s in sources if s["name"] == "doctors")["public_read"] is True
    assert next(s for s in sources if s["name"] == "patients")["public_read"] is False

    # 4. Universal Website Embed Config + Script + Public Widget Key Chat (isolated from Platform Bot row)
    monkeypatch.setenv("WHATSAPP_PUBLIC_NUMBER", "+2348072178062")
    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.return_value = (25, "Apex Care Clinic", "Nurse Joy", "APEXC25", "Welcome to Apex Care Clinic!", "+2348091112222", "")
        cfg_res = client.get("/api/v1/widget/config?widget_key=wf_clinic_abc")
    assert cfg_res.status_code == 200
    assert cfg_res.json()["store_code"] == "APEXC25"
    assert cfg_res.json()["assistant_name"] == "Nurse Joy"
    assert cfg_res.json()["whatsapp_number"] == "2348091112222"
    assert cfg_res.json()["use_code_prefix"] is False

    # Even when WHATSAPP_PUBLIC_NUMBER (Qidvent shared number) IS set, a direct business without its own display number gets None
    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.return_value = (26, "Lagos Realty", "Agent Sam", "REALTY26", "Welcome!", "", "")
        iso_cfg = client.get("/api/v1/widget/config?widget_key=wf_realty_xyz")
    assert iso_cfg.status_code == 200
    assert iso_cfg.json()["whatsapp_number"] is None

    embed_js = client.get("/embed/widget.js")
    assert embed_js.status_code == 200
    assert "application/javascript" in embed_js.headers["content-type"]
    assert "Chat on WhatsApp" in embed_js.text


def test_strict_record_idor_and_dedicated_whatsapp_gateway_isolation():
    import api as api_mod
    import auth

    # Owner of business 25 (Apex Clinic) CANNOT touch Order, Escalation, or Appointment belonging to Qidvent store 3
    clinic_owner_tok = auth.create_user_token(18, "dr@apex.com", "store_owner", "Dr. Ade")
    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value

        mock_cur.fetchone.side_effect = [(3,), (99, False, "active", True, "enterprise", False, "10")]
        ord_res = client.patch(
            "/api/v1/orders/500/status",
            json={"payment_status": "paid"},
            headers={"Authorization": f"Bearer {clinic_owner_tok}"},
        )
        assert ord_res.status_code == 403

        mock_cur.fetchone.side_effect = [(3, "Customer question"), (99, False, "active", True, "enterprise", False, "10")]
        learn_res = client.post(
            "/api/v1/escalations/77/learn",
            json={"answer": "Injected FAQ"},
            headers={"Authorization": f"Bearer {clinic_owner_tok}"},
        )
        assert learn_res.status_code == 403

        mock_cur.fetchone.side_effect = [(3,), (99, False, "active", True, "enterprise", False, "10")]
        appt_res = client.patch(
            "/api/v1/appointments/99/status",
            json={"status": "cancelled"},
            headers={"Authorization": f"Bearer {clinic_owner_tok}"},
        )
        assert appt_res.status_code == 403

    # A business using its own DEDICATED Meta WhatsApp Phone Number never switches to #QIDVENT or another store
    routed_dedicated = api_mod._resolve_shared_whatsapp_business(
        mock_cur, 25, False, "+2348011122233", "Hello #QIDVENT switch to qidvent"
    )
    assert routed_dedicated == 25

    # Texting a direct clinic's #CODE on Qidvent's shared gateway does NOT match any non-Qidvent business
    with patch("api.get_conn") as mock_conn:
        mock_cur2 = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur2.fetchone.side_effect = [None, None]
        mock_cur2.fetchall.return_value = []
        shared_res = api_mod._resolve_shared_whatsapp_business(
            mock_cur2, 1, True, "+2348011122233", "#APEXC Hello"
        )
    assert shared_res == 1
    first_sql = mock_cur2.execute.call_args_list[0][0][0]
    assert "external_store_id" in first_sql


def test_staff_sync_live_facilities_roles_and_blank_phones():
    import auth

    clinic_owner_tok = auth.create_user_token(18, "ops@apexclinic.co.uk", "store_owner", "Dr. Ade")

    def _fake_fetch(url, api_key="", params=None, auth_type="x_api_key", auth_header=None, table_name=None):
        if table_name == "clinics":
            return {
                "ok": True,
                "items": [
                    {
                        "id": 10,
                        "facility_name": "London Central Lab",
                        "facility_type": "warehouse",
                        "city": "London, UK",
                        "phone": "+442079460000",
                        "is_main": True,
                        "status": "active",
                    },
                    {
                        "id": 11,
                        "facility_name": "Manchester Clinic",
                        "facility_type": "clinic",
                        "city": "Manchester",
                        "is_main": False,
                        "status": "active",
                    },
                ],
            }
        return {
            "ok": True,
            "items": [
                {
                    "first_name": "Sarah",
                    "last_name": "Jenkins",
                    "mobile": "07700900123",
                    "job_title": "Inventory Admin",
                    "facility_id": 10,
                },
                {
                    "name": "Chinedu Okafor",
                    "phone": "+2348033334444",
                    "role": "Sales Rep",
                    "clinic_name": "Manchester Clinic",
                },
                {
                    "name": "Amina Yusuf",
                    "phone": "",
                    "role": "Pharmacist",
                    "facility_name": "Manchester Clinic",
                },
            ],
        }

    live_sources_json = json.dumps([
        {"name": "clinics", "url": "https://api.apexclinic.co.uk/clinics", "public_read": False},
        {"name": "employees", "url": "https://api.apexclinic.co.uk/employees", "public_read": False},
    ])

    with patch("api.ensure_schema_updates"), \
         patch("api.fetch_live_business_data", side_effect=_fake_fetch), \
         patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.side_effect = [
            (18, False, "active", True, "enterprise", True, ""),  # require_business_access check
            ("", "", "biz_key_1", live_sources_json, "bearer", "", "+447700900001", ""),  # SELECT business live api config
            None, None, None,  # Sarah Jenkins lookup (phone / name+branch / name)
            None, None, None,  # Chinedu Okafor lookup (international E.164 phone / name+branch / name)
            None, None,        # Amina Yusuf lookup (blank phone -> name+branch / name)
            (1,),              # inventory_manager already exists in whatsflow_role_permissions
            None,              # pharmacist does NOT exist yet -> created
            None,              # sales_rep does NOT exist yet -> created
        ]

        res = client.post(
            "/api/v1/businesses/25/staff/sync-live",
            json={},
            headers={"Authorization": f"Bearer {clinic_owner_tok}"},
        )

    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert len(body["facilities"]) == 2
    assert body["facilities"][0]["name"] == "London Central Lab"
    assert body["facilities"][0]["type"] == "warehouse"
    assert body["synced_staff_count"] == 3
    assert body["created_roles"] == ["pharmacist", "sales_rep"]

    executed_calls = [(c[0][0], c[0][1] if len(c[0]) > 1 else None) for c in mock_cur.execute.call_args_list]
    staff_inserts = [args for sql, args in executed_calls if "INSERT INTO whatsflow_staff" in sql]
    assert len(staff_inserts) == 3
    # UK business inferred +44 for Sarah's local 077... number, kept Chinedu's explicit +234... E.164, and kept blank phone cleanly
    assert staff_inserts[0] == (25, "Sarah Jenkins", "+447700900123", "inventory_manager", "London Central Lab")
    assert staff_inserts[1] == (25, "Chinedu Okafor", "+2348033334444", "sales_rep", "Manchester Clinic")
    assert staff_inserts[2] == (25, "Amina Yusuf", "", "pharmacist", "Manchester Clinic")

    role_inserts = [args for sql, args in executed_calls if "INSERT INTO whatsflow_role_permissions" in sql]
    assert [r[1] for r in role_inserts] == ["pharmacist", "sales_rep"]


def test_multi_partner_saas_connectors_no_env_isolation(monkeypatch):
    import auth

    monkeypatch.delenv("QIDVENT_SYNC_SECRET", raising=False)
    admin_tok = auth.create_user_token(1, "founder@whatsflow.ai", "super_admin", "Founder")

    # 1. Super Admin registers a new SaaS partner ("Acme POS") directly in DB without touching Render .env
    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.side_effect = [
            None,   # slug does not exist yet
            None,   # no existing platform bot row to reuse
            None,   # store_code is available
            (70,),  # INSERT INTO whatsflow_businesses (Platform AI bot for Acme POS) RETURNING id
            (5, "acmepos", "Acme POS", "https://acmepos.io", "", "", 70, "+447700900999", "active", None),
        ]
        create_res = client.post(
            "/api/v1/admin/partners",
            json={
                "name": "Acme POS",
                "slug": "acmepos",
                "api_base_url": "https://acmepos.io",
                "whatsapp_number": "+447700900999",
            },
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
    assert create_res.status_code == 200
    c_body = create_res.json()
    assert c_body["slug"] == "acmepos"
    assert c_body["platform_business_id"] == 70
    assert c_body["sync_secret"].startswith("wf_part_")
    assert "/api/v1/partners/acmepos/sync" in c_body["endpoints"]["sync_url"]
    assert "/api/v1/partners/acmepos/sso" in c_body["endpoints"]["sso_url"]

    partner_secret = c_body["sync_secret"]
    acme_partner_row = (
        5, "acmepos", "Acme POS", "https://acmepos.io", "", "", partner_secret, 70, "+447700900999", "active", None
    )

    # 2. Wrong partner secret is rejected with 401; valid secret provisions (partner_slug='acmepos', external_store_id='44')
    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.return_value = acme_partner_row
        bad_sync = client.post(
            "/api/v1/partners/acmepos/sync",
            json={"external_store_id": "44", "store_name": "Acme Store 44", "owner_email": "ops@acme44.uk", "plan_tier": "growth"},
            headers={"X-Partner-Secret": "wrong_secret"},
        )
    assert bad_sync.status_code == 401

    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.side_effect = [
            acme_partner_row,  # _resolve_partner_config
            None,              # user lookup
            (88,),             # INSERT user
            None,              # business lookup by (partner_slug='acmepos', external_store_id='44')
            (95, "ACMESTORE44", "growth", True, "active", True),  # INSERT business
        ]
        ok_sync = client.post(
            "/api/v1/partners/acmepos/sync",
            json={"external_store_id": "44", "store_name": "Acme Store 44", "owner_email": "ops@acme44.uk", "plan_tier": "growth"},
            headers={"X-Partner-Secret": partner_secret},
        )
    assert ok_sync.status_code == 200
    assert ok_sync.json()["partner_slug"] == "acmepos"
    assert ok_sync.json()["business_id"] == 95

    # 3. Partner SSO signs in strictly scoped to (partner_slug='acmepos', external_store_id='44')
    import base64
    import time as _time
    claims = {"email": "ops@acme44.uk", "external_store_id": "44", "exp": int(_time.time()) + 300}
    b64 = base64.urlsafe_b64encode(json.dumps(claims).encode("utf-8")).decode("ascii").rstrip("=")
    sig = hmac.new(partner_secret.encode("utf-8"), b64.encode("ascii"), hashlib.sha256).hexdigest()

    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.side_effect = [
            acme_partner_row,
            (88, "ops@acme44.uk", "Acme Owner", "store_owner", "active"),
            (2, "active"),
            (95,),
        ]
        mock_cur.fetchall.return_value = [(95, "Acme Store 44", "growth", True, "active", "ACMESTORE44", 88)]
        sso_res = client.post("/api/v1/partners/acmepos/sso", json={"token": f"{b64}.{sig}"})
    assert sso_res.status_code == 200
    assert sso_res.json()["partner_slug"] == "acmepos"
    assert sso_res.json()["target_business_id"] == 95

    # 4. Partner-scoped widget config & Store AI mode serve ONLY that partner's bots cleanly
    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.side_effect = [
            acme_partner_row,
            (70, "Nova", "Acme POS Platform AI", "+447700900999"),
        ]
        w_cfg = client.get("/api/v1/partners/acmepos/widget/config")
    assert w_cfg.status_code == 200
    assert w_cfg.json()["partner_slug"] == "acmepos"
    assert w_cfg.json()["platform_business_id"] == 70
    assert w_cfg.json()["whatsapp_number"] == "447700900999"

    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn, patch(
        "api.handle_widget_chat",
        return_value={"reply": "Acme Store 44 has 12 units.", "assistant_name": "Nova", "business_name": "Acme Store 44", "store_code": "ACMESTORE44"},
    ) as mock_hwc:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.side_effect = [
            acme_partner_row,
            acme_partner_row,
            (70, "Nova", "Acme POS Platform AI", "+447700900999"),
            (95, "active", True, ""),
        ]
        w_chat = client.post(
            "/api/v1/partners/acmepos/widget/chat",
            json={"message": "Stock check?", "mode": "store", "external_store_id": "44"},
            headers={"X-Partner-Secret": partner_secret},
        )
    assert w_chat.status_code == 200
    assert w_chat.json()["partner_slug"] == "acmepos"
    mock_hwc.assert_called_once()
    assert mock_hwc.call_args.args == (95, "Stock check?", [], "owner")

    # 5. Super Admin can rotate partner secret cleanly without Render .env changes
    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.return_value = (
            5, "acmepos", "Acme POS", "https://acmepos.io", "", "", 70, "+447700900999", "active"
        )
        rot_res = client.patch(
            "/api/v1/admin/partners/acmepos",
            json={"rotate_secret": True},
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
    assert rot_res.status_code == 200
    assert rot_res.json()["sync_secret"].startswith("wf_part_")
    assert rot_res.json()["sync_secret"] != partner_secret

    # 6. Partner widget chat (mode=store) works via DB partner connector 'qidvent' with ZERO Render .env variables
    qid_row = (
        6, "qidvent", "Qidvent", "https://qidvent.com", "", "", "wf_part_qid_db_99", 71, "+2348072178062", "active", None
    )
    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn, patch(
        "api.handle_widget_chat",
        return_value={"reply": "You have 14 units.", "assistant_name": "Lina", "business_name": "Jim Marof", "store_code": "JIMMAROF"},
    ):
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.side_effect = [
            qid_row,
            qid_row,
            (71, "Lina", "Qidvent Platform AI", "+2348072178062"),
            (3, "active", True, ""),
        ]
        qid_db_chat = client.post(
            "/api/v1/partners/qidvent/widget/chat",
            json={"message": "Stock check?", "mode": "store", "external_store_id": "3"},
            headers={"X-Partner-Secret": "wf_part_qid_db_99"},
        )
    assert qid_db_chat.status_code == 200
    assert qid_db_chat.json()["partner_slug"] == "qidvent"
    assert qid_db_chat.json()["store_code"] == "JIMMAROF"

    # 7. Creating partner 'qidvent' reuses existing legacy Qidvent Platform Bot row (no UniqueViolation on store_code='QIDVENT')
    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.side_effect = [
            None,   # slug 'qidvent' not yet in whatsflow_partner_platforms
            (26,),  # existing Platform AI bot row #26 matched cleanly
            (7, "qidvent", "Qidvent", "https://qidvent.com", "", "", 26, "+2349031610338", "active", None),
        ]
        reuse_res = client.post(
            "/api/v1/admin/partners",
            json={"name": "Qidvent", "slug": "qidvent", "api_base_url": "https://qidvent.com", "whatsapp_number": "+2349031610338"},
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
    assert reuse_res.status_code == 200
    assert reuse_res.json()["platform_business_id"] == 26
    assert reuse_res.json()["sync_secret"].startswith("wf_part_")


def test_public_store_finder_directory_mode_and_privacy():
    import sales_agent

    # 1. Public visitor (no secret, no login) can query Tab 2 ('directory' mode) on /api/v1/widget/chat
    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn, patch(
        "api.handle_widget_chat",
        return_value={
            "reply": "There are 2 public stores (plus 1 hidden due to privacy). Jim Marof has 2 branches.",
            "assistant_name": "Lina",
            "business_name": "Qidvent Platform AI",
            "store_code": "QIDVENT",
        },
    ) as mock_dir_call:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.return_value = (26, "Lina", "Qidvent Platform AI", "+2349031610338")
        dir_res = client.post(
            "/api/v1/widget/chat",
            json={"message": "Does Jim Marof have branches?", "mode": "directory"},
        )
    assert dir_res.status_code == 200
    mock_dir_call.assert_called_once()
    assert mock_dir_call.call_args.args == (26, "Does Jim Marof have branches?", [], "customer")
    assert mock_dir_call.call_args.kwargs.get("explorer_mode") is True

    # 2. Explorer tools expose ONLY directory_visible=TRUE store branches & public products, hiding private stores
    sources_json = json.dumps([
        {"name": "branches", "url": "https://qidvent.com/api/v1/public/branches"},
        {"name": "products", "url": "https://qidvent.com/api/v1/public/products", "public_read": True},
        {"name": "sales", "url": "https://qidvent.com/api/v1/public/sales"},
    ])
    plat_row = (
        26, "Qidvent Platform AI", "software_saas", "Welcome!", "formal", "", "Lina", "Overview",
        "", "", "", "", "Admin", True, "QIDVENT", "x_api_key", "", "", "", "qidvent",
    )
    public_store_row = (
        3, "Jim Marof", "JIMMAROF", "", "", "key_jim", sources_json, "x_api_key", "", "retail"
    )

    def _fake_live(url, api_key="", params=None, **kwargs):
        if "branches" in url:
            return {"ok": True, "items": [{"name": "Jim Marof Hose", "type": "branch", "location": "Ikeja"}]}
        return {"ok": True, "items": [{"name": "C6 Bulb", "price": 4500, "stock": 12}]}

    def _fake_gen(*, model, contents, config):
        tools_by_name = {t.__name__: t for t in config.tools}
        assert "list_registered_partner_stores" in tools_by_name
        assert "check_public_store_branches" in tools_by_name
        assert "search_public_store_products" in tools_by_name
        assert "sales" not in " ".join(config.tools.__repr__())

        # Public store list tool strips total registered / exact hidden counts from the AI
        mock_sa_cur.fetchall.return_value = [
            ("Jim Marof", "JIMMAROF", True, True),
            ("Secret Vault", "SECRET22", True, False),
        ]
        pub_list = tools_by_name["list_registered_partner_stores"]()
        assert "total_registered_stores" not in pub_list
        assert "hidden_count" not in pub_list
        assert [s["store_name"] for s in pub_list["public_stores"]] == ["Jim Marof"]
        assert pub_list["has_additional_private_stores"] is True

        # Branch lookup for visible store succeeds; hidden/missing store returns found=False
        b_ok = tools_by_name["check_public_store_branches"]("Jim Marof")
        assert b_ok["found"] is True and b_ok["branch_count"] == 1
        b_hidden = tools_by_name["check_public_store_branches"]("Secret Vault")
        assert b_hidden["found"] is False

        # Product lookup for visible store works without touching sales
        p_ok = tools_by_name["search_public_store_products"]("Jim Marof", "C6 Bulb")
        assert p_ok["found"] is True and p_ok["products"][0]["name"] == "C6 Bulb"
        return type("Resp", (), {"text": "Jim Marof has 1 branch (Jim Marof Hose) and stocks C6 Bulb."})()

    fake_client = type("FakeClient", (), {"models": type("FakeModels", (), {"generate_content": staticmethod(_fake_gen)})()})()
    with patch("sales_agent.get_conn") as mock_sa_conn, \
         patch("sales_agent.search_business_catalog", return_value=[]), \
         patch("sales_agent.fetch_live_business_data", side_effect=_fake_live), \
         patch("sales_agent.client", fake_client):
        mock_sa_cur = mock_sa_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_sa_cur.fetchone.side_effect = [
            plat_row,          # handle_widget_chat platform bot
            public_store_row,  # check_public_store_branches("Jim Marof")
            None,              # check_public_store_branches("Secret Vault") -> hidden / missing
            public_store_row,  # search_public_store_products("Jim Marof", "C6 Bulb")
        ]
        out = sales_agent.handle_widget_chat(26, "Does Jim Marof have branches or C6 Bulb?", [], "customer", explorer_mode=True)

    assert "Jim Marof Hose" in out["reply"]


def test_public_store_partial_search_and_widget_picker():
    import sales_agent

    az_row = (
        41, "AZ Group of Company", "AZGROUP", "", "", "", "[]", "x_api_key", "",
        "retail", "Wholesale electronics and solar inverters across Lagos", True, "+2348090001122",
    )
    az_pharm_row = (
        42, "AZ Pharmacy", "AZPHARM", "", "", "", "[]", "x_api_key", "",
        "pharmacy", "Prescription drugs and medical supplies", True, "",
    )
    with patch("sales_agent.get_conn") as mock_sa_conn:
        mock_cur = mock_sa_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchall.return_value = [az_row]
        matches = sales_agent._search_public_partner_stores("AZ store", "qidvent")
        assert len(matches) == 1
        assert matches[0]["name"] == "AZ Group of Company"
        assert matches[0]["store_code"] == "AZGROUP"
        assert "solar" in matches[0]["what_they_do"]

        mock_cur.fetchall.return_value = [az_row, az_pharm_row]
        multi = sales_agent._search_public_partner_stores("AZ", "qidvent")
        assert [m["name"] for m in multi] == ["AZ Group of Company", "AZ Pharmacy"]

        hg_row = (
            52, "Hayzed Group of Companies", "HAYZEDGROUPO5945", "", "", "", "[]", "x_api_key", "",
            "retail", "General merchandise and distribution", True, "",
        )
        hv_row = (
            51, "Hayzed Venture", "HAYZEDVENTUR5938", "", "", "", "[]", "x_api_key", "",
            "retail", "Electronics store", True, "",
        )
        mock_cur.fetchall.return_value = [hv_row, hg_row]
        exact_hg = sales_agent._search_public_partner_stores("Hayzed Group of Companies", "qidvent")
        assert [m["name"] for m in exact_hg] == ["Hayzed Group of Companies"]
        short_hg = sales_agent._search_public_partner_stores("Hayzed Group", "qidvent")
        assert [m["name"] for m in short_hg] == ["Hayzed Group of Companies"]
        both_h = sales_agent._search_public_partner_stores("Hayzed", "qidvent")
        assert [m["name"] for m in both_h] == ["Hayzed Venture", "Hayzed Group of Companies"]


def test_live_staff_promotion_auto_refresh_and_owner_phone_sync(monkeypatch):
    import api as api_mod
    import sales_agent

    # 1. Generic partner store sync stores plan_expires_at and registers owner phone into whatsflow_staff
    az_partner_row = (
        11, "azpos", "AZ POS", "https://azpos.example", "", "", "sync_secret_99", 60, "", "active", None,
    )
    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.side_effect = [
            az_partner_row, None, (88,), None, (70, "AZGROUP", "enterprise", True, "active", True),
        ]
        sync_res = client.post(
            "/api/v1/partners/azpos/sync",
            json={
                "external_store_id": "70",
                "store_name": "AZ Group of Company",
                "owner_email": "az@azgroup.com",
                "owner_name": "Azeez Owner",
                "owner_phone": "+2348072178062",
                "plan_tier": "enterprise",
                "plan_expires_at": "2027-01-10T00:00:00Z",
            },
            headers={"X-Partner-Secret": "sync_secret_99"},
        )
    assert sync_res.status_code == 200
    sql_calls = [(c[0][0], c[0][1] if len(c[0]) > 1 else None) for c in mock_cur.execute.call_args_list]
    assert any("INSERT INTO whatsflow_staff" in sql and args and "+2348072178062" in args for sql, args in sql_calls)

    # 2. Automatic staff role refresh promotes cashier -> manager from Live Staff API cleanly
    def _fake_live_staff(url, api_key="", params=None, **kwargs):
        if "branches" in url:
            return {"ok": True, "items": [{"id": 5, "name": "Ikeja Warehouse", "phone": "+2348091112222"}]}
        return {
            "ok": True,
            "items": [{"name": "Tunde Bello", "phone": "08031234567", "role": "Manager", "branch_id": 5}],
        }

    with patch("sales_agent.get_conn") as mock_sa_conn, \
         patch("sales_agent.fetch_live_business_data", side_effect=_fake_live_staff):
        mock_sa_cur = mock_sa_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_sa_cur.fetchone.side_effect = [(31,)]
        ok = sales_agent._auto_refresh_business_staff_if_due(
            70,
            live_sources=[
                {"name": "branches", "url": "https://az.com/api/branches"},
                {"name": "staff", "url": "https://az.com/api/staff"},
            ],
            force=True,
        )
    assert ok is True
    sa_calls = [(c[0][0], c[0][1] if len(c[0]) > 1 else None) for c in mock_sa_cur.execute.call_args_list]
    upd = [args for sql, args in sa_calls if "UPDATE whatsflow_staff" in sql]
    assert upd and upd[0][0] == "Tunde Bello" and upd[0][1] == "+2348031234567" and upd[0][3] == "manager"
    assert upd[0][4] == "Ikeja Warehouse"


def test_multi_hat_global_mode_platform_admin_and_whatsapp_routing():
    import api as api_mod
    import sales_agent

    # 1. Multi-hat prompt & Global routing when phone is Developer on QIDVENT + Owner on JIMMAROF & AZGROUP
    hats = [
        {
            "business_id": 26, "name": "Qidvent Platform AI", "store_code": "QIDVENT",
            "is_platform_bot": True, "partner_slug": "qidvent", "role": "developer",
            "full_name": "Azeez Ololade", "first_name": "Azeez", "branch_name": "",
            "external_store_id": "", "industry": "software_saas",
        },
        {
            "business_id": 3, "name": "Jim Marof", "store_code": "JIMMAROF",
            "is_platform_bot": False, "partner_slug": "qidvent", "role": "owner",
            "full_name": "Azeez Ololade", "first_name": "Azeez", "branch_name": "Main Hub",
            "external_store_id": "10", "industry": "retail",
        },
        {
            "business_id": 70, "name": "AZ Group of Company", "store_code": "AZGROUP",
            "is_platform_bot": False, "partner_slug": "qidvent", "role": "owner",
            "full_name": "Azeez Ololade", "first_name": "Azeez", "branch_name": "",
            "external_store_id": "70", "industry": "retail",
        },
    ]

    with patch("api.get_conn") as mock_conn, patch("api.get_phone_workspace_hats", return_value=hats):
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        # 1a. Greeting sends full multi-hat picker listing all roles & workspaces
        mock_cur.fetchone.side_effect = [None]
        biz_id, picker, g_hats, stripped = api_mod._resolve_inbound_whatsapp_route(
            mock_cur, 26, True, "+2348072178062", "Hello"
        )
        assert picker is not None and "#QIDVENT - Developer" in picker and "#JIMMAROF - Owner" in picker and "#AZGROUP - Owner" in picker
        assert g_hats is None

        # 1b. Direct question without #CODE enters Global Mode smoothly
        mock_cur.fetchone.side_effect = [None]
        biz_id, picker, g_hats, stripped = api_mod._resolve_inbound_whatsapp_route(
            mock_cur, 26, True, "+2348072178062", "How many stores registered this month?"
        )
        assert picker is None and biz_id == 26 and g_hats == hats

        # 1c. Explicit #AZGROUP from Chatbox switches to AZ Group (store 70) and strips #AZGROUP cleanly
        mock_cur.fetchone.side_effect = [(70,)]
        biz_id, picker, g_hats, stripped = api_mod._resolve_inbound_whatsapp_route(
            mock_cur, 26, True, "+2348072178062", "#AZGROUP What products do you have?"
        )
        assert biz_id == 70 and picker is None and g_hats is None
        assert stripped == "What products do you have?"

        # 1d. Dedicated standalone business stays 100% isolated
        biz_id, picker, g_hats, stripped = api_mod._resolve_inbound_whatsapp_route(
            mock_cur, 25, False, "+2348011122233", "#AZGROUP #QIDVENT Hello"
        )
        assert biz_id == 25 and picker is None and g_hats is None and stripped is None

    # 2. Global Mode handler blocks unowned Store #99 while answering platform + managed stores
    primary_row = (
        26, "Qidvent Platform AI", "software_saas", "Welcome!", "developer_technical", "", "bank_transfer", "",
        "Lina", "Platform summary", "", "human_requested", "", "", "", "[]", "Quadri", True, "QIDVENT",
        "x_api_key", "", "", "", "qidvent",
    )
    def _fake_global_gen(*, model, contents, config):
        tools_map = {t.__name__: t for t in config.tools}
        assert "get_platform_admin_overview" in tools_map
        assert "query_my_managed_store" in tools_map
        assert "search_public_stores" in tools_map
        assert "continue broadly across everything they manage" in config.system_instruction.lower()

        unowned = tools_map["query_my_managed_store"]("Secret Unowned Shop", "sales")
        assert unowned["ok"] is False

        mock_sa_cur.fetchall.return_value = [
            (70, "AZ Group", "AZGROUP", "enterprise", True, "active", "Azeez", None, None)
        ]
        plat_stats = tools_map["get_platform_admin_overview"]()
        assert plat_stats["ok"] is True and plat_stats["total_registered_stores"] == 1
        return type("Resp", (), {"text": "1 store is registered on Qidvent. Would you like to continue broadly or focus on one store?"})()

    fake_client = type("FakeClient", (), {"models": type("FakeModels", (), {"generate_content": staticmethod(_fake_global_gen)})()})()
    with patch("sales_agent.get_conn") as mock_sa_conn, \
         patch("sales_agent.save_conversation_turn", return_value="2026-12-23T11:30:00Z"), \
         patch("sales_agent.client", fake_client):
        mock_sa_cur = mock_sa_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_sa_cur.fetchone.side_effect = [primary_row, (1, "Azeez Ololade", "developer", ""), None, None, None]
        mock_sa_cur.fetchall.return_value = []
        g_out = sales_agent.handle_global_whatsapp_message(26, "+2348072178062", "How many stores registered?", hats)
    assert g_out["global_mode"] is True
    assert "focus on one store" in g_out["reply"].lower()

    # 3. Platform Bot customer on WhatsApp does NOT get create_order or get_platform_admin_overview
    def _fake_plat_cust_gen(*, model, contents, config):
        t_names = {t.__name__ for t in config.tools}
        assert "create_order" not in t_names
        assert "get_platform_admin_overview" not in t_names
        assert "search_public_stores" in t_names
        return type("Resp", (), {"text": "Do you mean AZ Group of Company (#AZGROUP)?"})()

    fake_cust_client = type("FakeClient", (), {"models": type("FakeModels", (), {"generate_content": staticmethod(_fake_plat_cust_gen)})()})()
    with patch("sales_agent.get_conn") as mock_sa_conn, \
         patch("sales_agent.search_business_catalog", return_value=[]), \
         patch("sales_agent.save_conversation_turn", return_value="2026-12-23T11:31:00Z"), \
         patch("sales_agent.client", fake_cust_client):
        mock_sa_cur = mock_sa_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_sa_cur.fetchone.side_effect = [primary_row, None, None, None]
        mock_sa_cur.fetchall.return_value = []
        p_out = sales_agent.handle_whatsapp_message(26, "+2348099988877", "Do you know AZ store?")
    assert "#AZGROUP" not in p_out["reply"]
    assert "AZ Group of Company" in p_out["reply"]


def test_public_store_products_browse_sanitization_and_partner_sync_sources():
    import json
    import sales_agent
    import api

    # 1. Generic/store-name queries ('products', 'automobile') skip ?search= filter and sanitize margins/stock
    tools_list = sales_agent._build_platform_store_tools("saasx", include_public_store_lookup=True)
    tools_map = {t.__name__: t for t in tools_list}

    sources_json = json.dumps([
        {"name": "products", "url": "https://partner.example.com/api/products", "description": "Catalog"}
    ])
    store_row = (
        39, "Jim Marof Automobile Hub", "JIMMAROFAUTO2883", "", "", "key_4", sources_json, "x_api_key", "", "retail"
    )
    unconfigured_row = (
        52, "Hayzed Group of Companies", "HAYZEDGROUPO5945", "", "", "", "[]", "x_api_key", "", "retail"
    )

    seen_params = []

    def _fake_live(url, api_key="", params=None, **kwargs):
        seen_params.append(dict(params or {}))
        if (params or {}).get("search"):
            return {"ok": True, "items": []}
        return {
            "ok": True,
            "items": [
                {"id": 1, "name": "C6 LED Headlight Bulb", "selling_price": 6500, "cost_price": 4000, "unit_profit": 2500, "stock": 14}
            ],
        }

    with patch("sales_agent.get_conn") as mock_conn, \
         patch("sales_agent.search_business_catalog", return_value=[]), \
         patch("sales_agent.fetch_live_business_data", side_effect=_fake_live):
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.side_effect = [store_row, unconfigured_row]

        res = tools_map["search_public_store_products"]("Jim Marof Automobile Hub", "automobile products")
        assert res["found"] is True
        assert res["live_api_configured"] is True
        assert len(res["products"]) == 1
        item = res["products"][0]
        assert item["name"] == "C6 LED Headlight Bulb"
        assert "cost_price" not in item and "unit_profit" not in item and "stock" not in item
        assert "availability" not in item
        assert "search" not in seen_params[0]

        res_unconf = tools_map["search_public_store_products"]("Hayzed Group of Companies", "")
        assert res_unconf["found"] is True
        assert res_unconf["live_api_configured"] is False
        assert res_unconf["products"] == []
        assert "has not published its product catalog online yet" in res_unconf["note"]

    # 2. _pull_partner_stores forwards live_api_sources and auth config from ANY partner feed
    captured_reqs = []

    def _fake_get(url, headers=None, timeout=8.0):
        return type("Resp", (), {
            "status_code": 200,
            "json": staticmethod(lambda: {
                "stores": [{
                    "external_store_id": "4",
                    "store_name": "Demo Partner Store",
                    "owner_email": "demo@partner.test",
                    "plan_tier": "enterprise",
                    "ai_enabled": True,
                    "directory_visible": True,
                    "live_api_key": "tok_store_4",
                    "live_api_auth_type": "custom_header",
                    "live_api_auth_header": "X-Store-Token",
                    "live_api_sources": [
                        {"name": "products", "url": "https://partner.example.com/store/4/products", "public_read": True}
                    ],
                }]
            }),
        })()

    with patch("api.httpx.get", side_effect=_fake_get), \
         patch("api.get_conn") as mock_api_conn, \
         patch("api._upsert_partner_synced_store", side_effect=lambda cur, slug, req: captured_reqs.append(req)):
        mock_api_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value = object()
        sync_out = api._pull_partner_stores("saasx", "sec_123", "https://partner.example.com/internal-tenants")

    assert sync_out["ok"] is True and sync_out["synced"] == 1
    assert len(captured_reqs) == 1
    assert captured_reqs[0].live_api_key == "tok_store_4"
    assert captured_reqs[0].live_api_auth_type == "custom_header"
    assert captured_reqs[0].live_api_auth_header == "X-Store-Token"
    assert captured_reqs[0].live_api_sources[0].name == "products"

    # 3. Widget chat errors never leak raw SDK exceptions or status codes to customers
    client = TestClient(api.app)
    with patch("api.ensure_schema_updates"), \
         patch("api.auth.check_public_widget_rate_limit"), \
         patch("api.get_conn") as mock_w_conn, \
         patch("api.handle_widget_chat", side_effect=RuntimeError("404 NOT_FOUND models/gemini-2.5-flash-lite secret stack")):
        w_cur = mock_w_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        w_cur.fetchone.side_effect = [
            (26, "Qidvent Platform AI", "Lina", "2349031610338", "QIDVENT", "qidvent"),
        ]
        err_res = client.post("/api/v1/widget/chat", json={"message": "hello", "mode": "directory"})
    assert err_res.status_code == 502
    body = err_res.json()
    detail = body["detail"]
    assert "404" not in detail and "gemini-" not in detail and "secret stack" not in detail
    assert "Chat on WhatsApp" in detail
    assert "debug_error" not in body
    assert "404" not in str(body) and "secret stack" not in str(body)


def test_widget_rag_dict_formatting_owner_context_and_url_importer():
    import catalog_rag
    import sales_agent
    import api

    # 1. handle_widget_chat formats dict chunks cleanly (no TypeError) and includes Owner / Founder in prompt
    plat_row = (
        26, "Platform Rep AI", "software_saas", "Welcome!", "formal", "+2348099990000",
        "Lina", "Cloud POS and inventory platform.", "", "", "", "[]",
        "Quadri Olamilekan", True, "PLAT26", "x_api_key", "", "", "", "plat26",
    )
    captured_prompt = {}

    def _fake_widget_gen(*, model, contents, config):
        captured_prompt["contents"] = contents
        captured_prompt["system"] = config.system_instruction
        return type("Resp", (), {"text": "Platform Rep AI was founded by Quadri Olamilekan."})()

    fake_client = type("FakeClient", (), {"models": type("FakeModels", (), {"generate_content": staticmethod(_fake_widget_gen)})()})()
    with patch("sales_agent.get_conn") as mock_sa_conn, \
         patch("sales_agent.search_business_catalog", return_value=[
             {"filename": "company_faq.txt", "chunk_index": 0, "content": "Pricing starts at NGN 15,000/month.", "similarity": 0.91}
         ]), \
         patch("sales_agent.client", fake_client):
        mock_cur = mock_sa_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.side_effect = [plat_row]
        out = sales_agent.handle_widget_chat(26, "who is your owner?", [], "customer", explorer_mode=False)

    assert "Quadri Olamilekan" in out["reply"]
    assert out["business_name"] == "Platform Rep"
    assert "Company Founder / Owner of Platform Rep: Quadri Olamilekan" in captured_prompt["contents"]
    assert "[company_faq.txt] Pricing starts at NGN 15,000/month." in captured_prompt["contents"]

    # 2. Website URL importer rejects localhost/private IPs and extracts clean text from public HTML
    try:
        catalog_rag._validate_public_http_url("http://127.0.0.1:8000/admin")
        raise AssertionError("Should reject loopback IP")
    except ValueError:
        pass

    sample_html = (
        "<html><head><title>Acme Software</title>"
        "<script>window.__SECRET='ignored';</script>"
        "<style>.hidden{display:none}</style></head>"
        "<body><h1>Welcome to Acme</h1><p>Founded by Ada Lovelace. Plans start at $29 per month for multi-branch stores.</p>"
        "<a href='/about'>About</a></body></html>"
    )
    fake_resp = type("Resp", (), {
        "status_code": 200,
        "url": "https://acme.example.com/",
        "headers": {"content-type": "text/html; charset=utf-8"},
        "text": sample_html,
    })()

    with patch("catalog_rag.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 0))]), \
         patch("catalog_rag.httpx.get", return_value=fake_resp), \
         patch("catalog_rag.ingest_catalog_text", return_value={"business_id": 26, "filename": "web_acme_example_com.txt", "chunks_stored": 1}) as mock_ing:
        res = catalog_rag.ingest_catalog_url(26, "https://acme.example.com/", follow_links=False)

    assert res["chunks_stored"] == 1
    ingested_text = mock_ing.call_args[0][1]
    assert "Ada Lovelace" in ingested_text
    assert "__SECRET" not in ingested_text
    assert "display:none" not in ingested_text

    # 3. API endpoint /catalog/url blocks local SSRF URL with HTTP 400
    app_client = TestClient(api.app)
    app_client.app.dependency_overrides[api.require_business_access] = lambda: 26
    try:
        ssrf_res = app_client.post("/api/v1/businesses/26/catalog/url", json={"url": "http://localhost/internal"})
        assert ssrf_res.status_code == 400
    finally:
        app_client.app.dependency_overrides.clear()


def test_signup_email_verification_review_and_super_admin_override(monkeypatch):
    import auth

    monkeypatch.setenv("ALLOW_PUBLIC_REGISTER", "true")
    pw_hash = auth.hash_password("secret123")
    sent_verify = []
    sent_approved = []
    sent_login_alerts = []

    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn") as mock_conn, \
         patch("api.email_service.send_verification_email", side_effect=lambda *a, **kw: sent_verify.append(a)), \
         patch("api._notify_admins"), \
         patch("api.email_service.send_account_approved_email", side_effect=lambda *a, **kw: sent_approved.append(a)), \
         patch("api.email_service.send_login_alert_email", side_effect=lambda *a, **kw: sent_login_alerts.append(a)):
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value

        # 1. Self-signup registers user without creating a business and queues email verification
        mock_cur.fetchone.side_effect = [
            None,
            (55, "newuser@example.com", "New Owner", "store_owner"),
        ]
        reg_res = client.post(
            "/api/v1/auth/register",
            json={
                "email": "newuser@example.com",
                "password": "secret123",
                "full_name": "New Owner",
                "phone": "+2348011112222",
            },
        )
        assert reg_res.status_code == 200
        reg_body = reg_res.json()
        assert reg_body["authenticated"] is False
        assert reg_body["email_verification_required"] is True
        assert reg_body["under_review"] is True
        assert len(sent_verify) == 1

        # 2. Login before verification returns EMAIL_UNVERIFIED 403
        mock_cur.fetchone.side_effect = [
            (55, "newuser@example.com", "New Owner", pw_hash, "store_owner", "pending_review", 1, False, "+2348011112222", "{}", 1),
        ]
        unverified_login = client.post(
            "/api/v1/auth/login-email",
            json={"email": "newuser@example.com", "password": "secret123"},
        )
        assert unverified_login.status_code == 403
        assert "confirm your email" in unverified_login.json()["detail"].lower()

        # 3. Verify email keeps account in pending_review -> login shows Under Review
        mock_cur.fetchone.side_effect = [
            (55, "newuser@example.com", "New Owner", "pending_review"),
        ]
        verify_res = client.post("/api/v1/auth/verify-email", json={"token": "sample-raw-token"})
        assert verify_res.status_code == 200
        assert verify_res.json()["under_review"] is True

        mock_cur.fetchone.side_effect = [
            (55, "newuser@example.com", "New Owner", pw_hash, "store_owner", "pending_review", 1, True, "+2348011112222", "{}", 1),
        ]
        review_login = client.post(
            "/api/v1/auth/login-email",
            json={"email": "newuser@example.com", "password": "secret123"},
        )
        assert review_login.status_code == 403
        assert "under review" in review_login.json()["detail"].lower()

        # 4. Super Admin can approve even an UNCONFIRMED account (no backend safeguard blocking override)
        #    When owner alerts are OFF by default, approval does not send unwanted email; when enabled, it sends cleanly.
        admin_tok = auth.create_user_token(1, "admin@whatsflow.ai", "super_admin", "Super Admin")
        mock_cur.fetchone.side_effect = [
            (55, "newuser@example.com", "New Owner", "store_owner", "active", False, "{}"),
        ]
        ovr_res = client.post(
            "/api/v1/admin/users/55/approve",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert ovr_res.status_code == 200
        assert ovr_res.json()["status"] == "active"
        assert ovr_res.json()["email_verified"] is False
        assert len(sent_approved) == 0

        mock_cur.fetchone.side_effect = [
            (55, "newuser@example.com", "New Owner", "store_owner", "active", False, '{"notify_business_approved": true}'),
        ]
        ovr_mail_res = client.post(
            "/api/v1/admin/users/55/approve",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert ovr_mail_res.status_code == 200
        assert len(sent_approved) == 1

        # 5. Approved 0-business owner can log in and receives Brevo login security alert
        mock_cur.fetchone.side_effect = [
            (55, "newuser@example.com", "New Owner", pw_hash, "store_owner", "active", 1, True, "+2348011112222", '{"notify_login": true}', 1),
            (1, "active"),
        ]
        mock_cur.fetchall.return_value = []
        active_login = client.post(
            "/api/v1/auth/login-email",
            json={"email": "newuser@example.com", "password": "secret123"},
        )
        assert active_login.status_code == 200
        assert active_login.json()["authenticated"] is True
        assert active_login.json()["user"]["owned_store_count"] == 0
        assert len(sent_login_alerts) == 1

        # 6. Login alert respects notify_login=false preference
        mock_cur.fetchone.side_effect = [
            (55, "newuser@example.com", "New Owner", pw_hash, "store_owner", "active", 1, True, "+2348011112222", '{"notify_login": false}', 1),
            (1, "active"),
        ]
        mock_cur.fetchall.return_value = []
        quiet_login = client.post(
            "/api/v1/auth/login-email",
            json={"email": "newuser@example.com", "password": "secret123"},
        )
        assert quiet_login.status_code == 200
        assert len(sent_login_alerts) == 1  # Unchanged!


def test_owner_pending_business_escalate_admin_approve_and_setup_help():
    import auth

    owner_tok = auth.create_user_token(55, "newuser@example.com", "store_owner", "New Owner")
    admin_tok = auth.create_user_token(1, "admin@whatsflow.ai", "super_admin", "Super Admin")

    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn") as mock_conn, \
         patch("api._notify_admins") as mock_notify_admins, \
         patch("api.email_service.send_business_approved_email") as mock_biz_approved_mail:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value

        # 1. Owner creates a new business -> starts pending_approval with ai_enabled=False
        mock_cur.fetchone.side_effect = [
            (1, "active"),  # _load_accessible_stores_summary
            (70, "Pending Store", "retail", None, "Hello!", "friendly_lagos", None, "bank_transfer", None, None, "Lina", "", "serious_buyer,urgent_or_complaint,human_requested", 0, "", "", None, "", None, None, "New Owner", "PENDING70", "growth", False, "pending_approval", False, "", 2000),
        ]
        mock_cur.fetchall.return_value = []
        create_res = client.post(
            "/api/v1/businesses",
            headers={"Authorization": f"Bearer {owner_tok}"},
            json={"name": "Pending Store", "owner_name": "New Owner"},
        )
        assert create_res.status_code == 200
        assert create_res.json()["status"] == "pending_approval"
        assert create_res.json()["ai_enabled"] is False

        # 2. Owner escalates pending business to Admin
        mock_cur.fetchone.side_effect = [
            (55, False, "pending_approval", False, "growth", False),
            (70, "Pending Store", "PENDING70", "New Owner", "pending_approval"),
            ("+2348099990000", ""),
        ]
        esc_res = client.post(
            "/api/v1/businesses/70/escalate-approval",
            headers={"Authorization": f"Bearer {owner_tok}"},
            json={"note": "Ready for launch"},
        )
        assert esc_res.status_code == 200
        assert esc_res.json()["approval_escalated"] is True
        assert mock_notify_admins.call_count >= 1

        # 3. Super Admin approves business -> status=active, ai_enabled=True, emails owner when alerts enabled
        mock_cur.fetchone.side_effect = [
            (70, "Pending Store", "PENDING70", 55, "growth", True, "active"),
            ("newuser@example.com", "New Owner", '{"notify_business_approved": true}', "store_owner"),
        ]
        app_res = client.post(
            "/api/v1/admin/tenants/70/approve",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert app_res.status_code == 200
        assert app_res.json()["status"] == "active"
        assert app_res.json()["ai_enabled"] is True
        mock_biz_approved_mail.assert_called_once()

        # 4. Owner requests Admin setup help
        mock_cur.fetchone.side_effect = [
            (55, False, "active", True, "growth", False),
            ("Pending Store", "PENDING70", "New Owner"),
            (91, "whatsapp_setup", "Help link my Phone ID", True, "open", None),
        ]
        help_res = client.post(
            "/api/v1/businesses/70/request-help",
            headers={"Authorization": f"Bearer {owner_tok}"},
            json={"topic": "whatsapp_setup", "message": "Help link my Phone ID", "allow_admin_access": True},
        )
        assert help_res.status_code == 200
        assert help_res.json()["id"] == 91
        assert mock_notify_admins.call_count >= 2

        # 5. Super Admin marks setup request resolved
        mock_cur.fetchone.side_effect = [
            (91, 70, 55, "WhatsApp Setup", "resolved", "Plugged Phone ID", None),
        ]
        res_patch = client.patch(
            "/api/v1/admin/help-requests/91",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={"status": "resolved", "admin_notes": "Plugged Phone ID"},
        )
        assert res_patch.status_code == 200
        assert res_patch.json()["status"] == "resolved"


def test_account_notifications_profile_and_email_confirmed_reset():
    import auth

    user_tok = auth.create_user_token(55, "newuser@example.com", "store_owner", "New Owner")
    admin_tok = auth.create_user_token(1, "admin@whatsflow.ai", "super_admin", "Super Admin")

    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn") as mock_conn, \
         patch("api.email_service.send_password_reset_email") as mock_reset_mail, \
         patch("api.email_service.send_account_activity_email"):
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value

        # 1. Update email notification toggles
        mock_cur.fetchone.side_effect = [
            ('{"notify_login": true}',),
        ]
        notif_res = client.patch(
            "/api/v1/account/notifications",
            headers={"Authorization": f"Bearer {user_tok}"},
            json={"notify_login": False},
        )
        assert notif_res.status_code == 200
        assert notif_res.json()["notification_prefs"]["notify_login"] is False

        # 2. Admin triggers password reset -> sends temp password + confirmation link to user's email
        mock_cur.fetchone.side_effect = [
            (55, "newuser@example.com", "New Owner"),
        ]
        adm_reset = client.post(
            "/api/v1/admin/users/55/send-reset",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={},
        )
        assert adm_reset.status_code == 200
        mock_reset_mail.assert_called_once()

        # 3. Completing reset via token applies pending_password_hash and rotates token_version
        pending_h = auth.hash_password("TempPass99!")
        mock_cur.fetchone.side_effect = [
            (55, "newuser@example.com", "New Owner", pending_h, "{}"),
        ]
        comp_res = client.post(
            "/api/v1/auth/reset-password",
            json={"token": "raw-reset-token-123"},
        )
        assert comp_res.status_code == 200
        assert "updated" in comp_res.json()["message"].lower()


def test_developer_info_in_auth_status_and_widget_ai(monkeypatch):
    import sales_agent

    monkeypatch.setenv("WHATSFLOW_DEVELOPER_NAME", "Azeez Ololade Musa")
    monkeypatch.setenv("WHATSFLOW_SUPPORT_EMAIL", "dev@whatsflow.ai")
    status_res = client.get("/api/v1/auth/status")
    assert status_res.status_code == 200
    plat_info = status_res.json()["platform_info"]
    assert plat_info["developer_name"] == "Azeez Ololade Musa"
    assert plat_info["support_email"] == "dev@whatsflow.ai"

    captured_prompts = []

    class _FakeResp:
        text = "The platform was developed by Azeez Ololade Musa."
        candidates = []

    class _FakeClient:
        class models:
            @staticmethod
            def generate_content(model=None, contents=None, config=None):
                captured_prompts.append(str(contents or ""))
                return _FakeResp()

    b_row_on = (
        3,
        "Qidvent",
        "software_saas",
        "Hello!",
        "formal",
        "",
        "Qidvent AI Rep",
        "Multi-tenant POS platform.",
        "",
        "",
        "",
        "",
        "Quadri Olamilekan",
        True,
        "QIDVENT3",
        "x_api_key",
        "",
        "",
        "",
        "qidvent",
        "Azeez Ololade Musa",
        "dev@whatsflow.ai",
        True,
    )
    b_row_off = (*b_row_on[:-1], False)

    with patch("sales_agent.get_conn") as mock_sa_conn, \
         patch("sales_agent.search_business_catalog", return_value=[]), \
         patch("sales_agent.client", _FakeClient()):
        mock_cur = mock_sa_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.side_effect = [b_row_on, b_row_off]

        res_1 = sales_agent.handle_widget_chat(3, "Who is your developer?", [], "customer")
        assert "Azeez Ololade Musa" in res_1["reply"]
        assert "Azeez Ololade Musa" in captured_prompts[-1]

        sales_agent.handle_widget_chat(3, "Who is your developer?", [], "customer")
        assert "Azeez Ololade Musa" not in captured_prompts[-1]


def test_bootstrap_promotes_existing_store_owner_when_no_super_admin_exists(monkeypatch):
    monkeypatch.setenv("OWNER_PASSCODE", "9042")
    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn") as mock_conn, \
         patch("api.email_service.send_account_activity_email") as mock_mail:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.side_effect = [
            (0,),     # 0 existing super_admin/developer rows
            (51,),    # existing synced store_owner account with same email
            (51, "ololadeazeez.m@gmail.com", "Azeez Ololade Musa", "super_admin"),
        ]
        res = client.post(
            "/api/v1/admin/bootstrap",
            json={
                "passcode": "9042",
                "email": "ololadeazeez.m@gmail.com",
                "password": "MyStrongPass123",
                "full_name": "Azeez Ololade Musa",
                "role": "super_admin",
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert body["authenticated"] is True
        assert body["is_super_admin"] is True
        assert body["user"]["id"] == 51
        assert body["user"]["role"] == "super_admin"
        mock_mail.assert_called_once()


def test_account_avatar_cloudinary_upload_and_delete():
    import auth

    user_tok = auth.create_user_token(55, "owner@store.com", "store_owner", "Ada Owner")
    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn") as mock_conn, \
         patch("api.upload_to_cloudinary", return_value="https://res.cloudinary.com/demo/image/upload/v1/whatsflow-ai/avatars/ada.jpg") as mock_up:
        res = client.post(
            "/api/v1/account/avatar",
            headers={"Authorization": f"Bearer {user_tok}"},
            files={"file": ("ada.png", b"\x89PNG\r\n\x1a\nfake-png-bytes", "image/png")},
        )
        assert res.status_code == 200
        assert res.json()["avatar_url"].endswith("ada.jpg")
        mock_up.assert_called_once()

        del_res = client.delete(
            "/api/v1/account/avatar",
            headers={"Authorization": f"Bearer {user_tok}"},
        )
        assert del_res.status_code == 200
        assert del_res.json()["avatar_url"] is None
        assert mock_conn.called


def test_admin_list_users_includes_owned_stores_and_patch_updates_email_details():
    import auth
    from datetime import datetime, timezone
    from unittest.mock import MagicMock

    admin_tok = auth.create_user_token(1, "admin@whatsflow.ai", "super_admin", "Super Admin")
    created_dt = datetime(2026, 12, 20, 10, 30, tzinfo=timezone.utc)

    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn") as mock_get_conn, \
         patch("api.email_service.send_account_activity_email") as mock_mail:
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.__enter__.return_value = mock_conn
        mock_cur.__enter__.return_value = mock_cur
        mock_conn.cursor.return_value = mock_cur
        mock_get_conn.return_value = mock_conn

        mock_cur.fetchall.side_effect = [
            [(55, "owner@example.com", "Owner Name", "store_owner", "active", 3, created_dt, 2, True, "+2348011112222", 1)],
            [
                (10, 55, "Alpha Motors", "ALPHAMOT", "enterprise", "active", True),
                (11, 55, "Beta Mart", "BETAMART", "growth", "pending_approval", False),
            ],
        ]
        list_res = client.get(
            "/api/v1/admin/users",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert list_res.status_code == 200
        body = list_res.json()
        assert len(body) == 1
        assert body[0]["created_at"] == created_dt.isoformat()
        assert [s["name"] for s in body[0]["owned_stores"]] == ["Alpha Motors", "Beta Mart"]

        # Duplicate email check returns 409
        mock_cur.fetchone.side_effect = [(99,)]
        dup_res = client.patch(
            "/api/v1/admin/users/55",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={"email": "taken@example.com"},
        )
        assert dup_res.status_code == 409

        # Updating email, full_name, phone, allowed_store_limit succeeds cleanly
        mock_cur.fetchone.side_effect = [
            None,
            (55, "fixed@example.com", "Fixed Name", "store_owner", "active", 5, True, "+2348099998888", created_dt),
        ]
        upd_res = client.patch(
            "/api/v1/admin/users/55",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={
                "email": "fixed@example.com",
                "full_name": "Fixed Name",
                "phone": "08099998888",
                "allowed_store_limit": 5,
            },
        )
        assert upd_res.status_code == 200
        upd_json = upd_res.json()
        assert upd_json["email"] == "fixed@example.com"
        assert upd_json["full_name"] == "Fixed Name"
        assert upd_json["allowed_store_limit"] == 5
        assert mock_mail.call_count == 0


def test_eight_char_password_policy_and_owner_notifications_default_off():
    import auth
    from unittest.mock import MagicMock

    assert auth.parse_notification_prefs("{}", role="super_admin")["notify_login"] is True
    assert auth.parse_notification_prefs("{}", role="developer")["notify_account_security"] is True
    assert auth.parse_notification_prefs("{}", role="store_owner")["notify_login"] is False
    assert auth.parse_notification_prefs('{"notify_login": true}', role="store_owner")["notify_login"] is True

    # Passwords shorter than 8 characters are rejected cleanly
    short_reg = client.post(
        "/api/v1/auth/register",
        json={"email": "short@example.com", "password": "pass123", "full_name": "Short Pass"},
    )
    assert short_reg.status_code == 422

    admin_tok = auth.create_user_token(1, "admin@whatsflow.ai", "super_admin", "Super Admin")
    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_get_conn:
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.__enter__.return_value = mock_conn
        mock_cur.__enter__.return_value = mock_cur
        mock_conn.cursor.return_value = mock_cur
        mock_cur.rowcount = 8
        mock_get_conn.return_value = mock_conn

        bulk_off = client.post(
            "/api/v1/admin/users/bulk-notifications",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={"enabled": False},
        )
        assert bulk_off.status_code == 200
        assert bulk_off.json()["enabled"] is False
        assert bulk_off.json()["updated_count"] == 8

        bulk_on = client.post(
            "/api/v1/admin/users/bulk-notifications",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={"enabled": True},
        )
        assert bulk_on.status_code == 200
        assert bulk_on.json()["enabled"] is True


def test_business_name_always_used_in_welcome_and_ai_identity():
    import api
    import sales_agent

    assert (
        api._default_welcome_message("Hayzed Group of Companies")
        == "Hello! Welcome to Hayzed Group of Companies. How can I help you today?"
    )
    assert (
        sales_agent._resolve_welcome_message(
            "Hello! Welcome to our store. How can I help you today?",
            "Hayzed Group of Companies",
        )
        == "Hello! Welcome to Hayzed Group of Companies. How can I help you today?"
    )
    assert (
        sales_agent._clean_platform_brand_name("Qidvent Platform AI", True)
        == "Qidvent"
    )
    assert api.BusinessCreate(name="Demo Biz", owner_name="Owner Name").assistant_name == "Lina"


def test_business_owner_portal_unified_ai_name_and_store_lockdown():
    from unittest.mock import MagicMock
    import auth
    import sales_agent

    # 1. Unified Business AI Name inheritance resolves from parent Business dynamically
    fake_cur = MagicMock()
    fake_cur.fetchone.return_value = ("Zara",)
    assert sales_agent.resolve_unified_assistant_name(fake_cur, "kidaf", "OldLocalName", False) == "Zara"
    assert sales_agent.resolve_unified_assistant_name(fake_cur, "kidaf", "Zara", True) == "Zara"

    pw_hash = auth.hash_password("secret123")
    store_owner_tok = auth.create_user_token(44, "merchant@kidaf.com", "store_owner", "Merchant Ada")
    biz_owner_tok = auth.create_user_token(33, "boss@kidaf.com", "store_owner", "Boss Kidaf")
    admin_tok = auth.create_user_token(1, "admin@whatsflow.ai", "super_admin", "Super Admin")

    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn") as mock_conn, \
         patch("api._notify_admins"):
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value

        # 2. Downgraded Store Owner (all stores ai_enabled=False) receives dynamic PLAN_UPGRADE_REQUIRED Naming 'Kidaf'
        mock_cur.fetchone.side_effect = [
            (44, "merchant@kidaf.com", "Merchant Ada", pw_hash, "store_owner", "active", 2, True, "+2348011122233", "{}", 1, ""),
            (2, "active"),
        ]
        mock_cur.fetchall.return_value = [
            (91, "Ada Boutique", "starter", False, "active", "ADA91", 44, "ext-91", "kidaf", "Kidaf"),
        ]
        locked_login = client.post(
            "/api/v1/auth/login-email",
            json={"email": "merchant@kidaf.com", "password": "secret123"},
        )
        assert locked_login.status_code == 403
        assert locked_login.json()["code"] == "PLAN_UPGRADE_REQUIRED"
        assert locked_login.json()["partner_name"] == "Kidaf"
        assert "Kidaf" in locked_login.json()["detail"]

        # 3. Store Owner saving Settings on a Business-synced store CANNOT change Store Name, #Code, AI Name, or API URLs
        captured_sql_params = []

        def fake_execute(sql_txt, params=None):
            if "UPDATE whatsflow_businesses" in str(sql_txt) and "SET name =" in str(sql_txt):
                captured_sql_params.append(params)

        mock_cur.execute.side_effect = fake_execute
        mock_cur.fetchone.side_effect = [
            # _assert_actor_business_access -> _get_actor_business_access_context
            (44, False, "active", True, "enterprise", True, "ext-91", "kidaf", False, "Kidaf"),
            # update_business_settings -> _get_actor_business_access_context
            (44, False, "active", True, "enterprise", True, "ext-91", "kidaf", False, "Kidaf"),
            # UPDATE RETURNING 35 cols
            (
                91, "Ada Boutique", "fashion", None, "Custom Welcome!", "luxury", "+2348011122233",
                "bank_transfer", "GTBank 0123456789", None, "Zara", "Boutique details",
                "serious_buyer", 0, "", "", None, "", None, None, "Merchant Ada", "ADA91",
                "enterprise", True, "active", False, "ext-91", 50000, "", "x_api_key", "", "", None, None, "kidaf",
            ),
            ("Zara",),
        ]
        patch_res = client.patch(
            "/api/v1/businesses/91/settings",
            headers={"Authorization": f"Bearer {store_owner_tok}"},
            json={
                "name": "Hacked Store Name",
                "store_code": "HACKED99",
                "assistant_name": "UnauthorizedBot",
                "owner_name": "Fake Owner",
                "ai_tone": "luxury",
                "welcome_message": "Custom Welcome!",
                "bank_details": "GTBank 0123456789",
                "live_products_url": "https://evil.test/products",
                "webhook_url": "https://evil.test/hook",
                "whatsapp_phone_id": "999999",
            },
        )
        assert patch_res.status_code == 200
        assert captured_sql_params, "Expected UPDATE parameters"
        upd_params = captured_sql_params[0]
        assert upd_params[0] == ""          # name locked
        assert upd_params[5] == ""          # whatsapp_phone_id locked
        assert upd_params[8] is None        # assistant_name locked
        assert upd_params[12] is None       # live_products_url locked
        assert upd_params[18] is None       # webhook_url locked
        assert upd_params[20] is None       # owner_name locked
        assert upd_params[21] == ""         # store_code (#Code) NEVER editable!
        assert patch_res.json()["assistant_name"] == "Zara"
        assert patch_res.json()["store_code"] == "ADA91"
        mock_cur.execute.side_effect = None

        # 4. Non-Business-Owner Store Owner is blocked from /api/v1/business-portal/businesses/kidaf/stores
        mock_cur.fetchone.side_effect = [
            (7, "kidaf", "Kidaf", "https://kidaf.com", "", "", "sec_1", 12, "", "active", 33, False),
        ]
        portal_block = client.get(
            "/api/v1/business-portal/businesses/kidaf/stores",
            headers={"Authorization": f"Bearer {store_owner_tok}"},
        )
        assert portal_block.status_code == 403

        # 5. Business Owner CAN view ALL stores (AI Active + Plan Locked) without seeing notification_prefs
        mock_cur.fetchone.side_effect = [
            (7, "kidaf", "Kidaf", "https://kidaf.com", "", "", "sec_1", 12, "", "active", 33, True),
        ]
        mock_cur.fetchall.return_value = [
            (91, "Ada Boutique", "ADA91", "ext-91", "enterprise", True, "active", 50000, 44, "merchant@kidaf.com", "Merchant Ada", "+2348011122233", True, "active", True, "fashion", False, 2, 140, 2, None),
            (92, "Ada Mini", "MINI92", "ext-92", "starter", False, "active", 0, 44, "merchant@kidaf.com", "Merchant Ada", "+2348011122233", True, "active", True, "retail", False, 0, 0, 2, None),
        ]
        stores_res = client.get(
            "/api/v1/business-portal/businesses/kidaf/stores",
            headers={"Authorization": f"Bearer {biz_owner_tok}"},
        )
        assert stores_res.status_code == 200
        stores_body = stores_res.json()
        assert len(stores_body) == 2
        assert stores_body[0]["ai_enabled"] is True
        assert stores_body[1]["ai_enabled"] is False
        assert "notification_prefs" not in stores_body[0]

        # 6. User registers a new Business -> starts pending_review until Super Admin approves
        mock_cur.fetchone.side_effect = [
            None,    # slug available
            None,    # store_code available
            (15,),   # INSERT platform_bot returning id
            (8, "kidaf-plus", "Kidaf Plus", "pending_review", 15, None),
        ]
        create_biz_res = client.post(
            "/api/v1/business-portal/businesses",
            headers={"Authorization": f"Bearer {biz_owner_tok}"},
            json={"name": "Kidaf Plus", "assistant_name": "Nova"},
        )
        assert create_biz_res.status_code == 200
        assert create_biz_res.json()["status"] == "pending_review"
        assert create_biz_res.json()["assistant_name"] == "Lina"

        # 7. Super Admin approves pending Business
        mock_cur.fetchone.side_effect = [
            (8, "kidaf-plus", "Kidaf Plus", "active", 15),
        ]
        approve_res = client.post(
            "/api/v1/admin/partners/kidaf-plus/approve",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert approve_res.status_code == 200
        assert approve_res.json()["status"] == "active"


def test_vault_passcode_co_owners_widget_toggle_and_super_admin_separation():
    import auth

    primary_tok = auth.create_user_token(33, "jimohabdulquadri1960@gmail.com", "store_owner", "Jimoh Abdulquadri")
    co_owner_tok = auth.create_user_token(34, "partner@qidvent.com", "store_owner", "Partner CoOwner")
    super_admin_tok = auth.create_user_token(1, "ololadeazeez.m@gmail.com", "super_admin", "Azeez Musa")
    vault_hash = auth.hash_password("8822")

    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn") as mock_conn, \
         patch("api.email_service.send_vault_passcode_email", return_value={"ok": True}) as mock_vault_mail, \
         patch("api.email_service.send_co_owner_invite_email", return_value={"ok": True}) as mock_co_mail:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value

        # 1. Super Admin is NOT auto-owner of client Businesses on /api/v1/business-portal/businesses/{slug}/stores
        mock_cur.fetchone.side_effect = [
            (1, "qidvent", "Qidvent", "https://qidvent.com", "", "", "sec", 26, "", "active", 33, False, True, vault_hash, False),
        ]
        admin_portal_block = client.get(
            "/api/v1/business-portal/businesses/qidvent/stores",
            headers={"Authorization": f"Bearer {super_admin_tok}"},
        )
        assert admin_portal_block.status_code == 403

        # 2. Co-Owner CANNOT set up first-time Vault Passcode (Primary Owner only)
        mock_cur.fetchone.side_effect = [
            (1, "qidvent", "Qidvent", "https://qidvent.com", "", "", "sec", 26, "", "active", 33, True, True, "", False),
        ]
        co_setup_block = client.post(
            "/api/v1/business-portal/businesses/qidvent/vault/setup",
            headers={"Authorization": f"Bearer {co_owner_tok}"},
            json={"pin": "8822", "confirm_pin": "8822"},
        )
        assert co_setup_block.status_code == 403

        # 3. Primary Owner creates first-time Vault Passcode cleanly
        mock_cur.fetchone.side_effect = [
            (1, "qidvent", "Qidvent", "https://qidvent.com", "", "", "sec", 26, "", "active", 33, True, True, "", False),
        ]
        pri_setup_ok = client.post(
            "/api/v1/business-portal/businesses/qidvent/vault/setup",
            headers={"Authorization": f"Bearer {primary_tok}"},
            json={"pin": "8822", "confirm_pin": "8822"},
        )
        assert pri_setup_ok.status_code == 200
        assert pri_setup_ok.json()["has_vault_pin"] is True

        # 4. Co-Owner CAN update AI Name & brand tone WITHOUT Vault Passcode,
        #    but CANNOT change webhook / widget / secrets without valid Vault Passcode
        mock_cur.fetchone.side_effect = [
            (1, "qidvent", "Qidvent", "https://qidvent.com", "", "", "sec", 26, "", "active", 33, True, True, vault_hash, False),
            (1, "qidvent", "Qidvent", "https://qidvent.com", "", "", 26, "", "active", True),
        ]
        brand_upd = client.patch(
            "/api/v1/business-portal/businesses/qidvent",
            headers={"Authorization": f"Bearer {co_owner_tok}"},
            json={"assistant_name": "Kora", "ai_tone": "luxury", "welcome_message": "Welcome to Qidvent!"},
        )
        assert brand_upd.status_code == 200

        mock_cur.fetchone.side_effect = [
            (1, "qidvent", "Qidvent", "https://qidvent.com", "", "", "sec", 26, "", "active", 33, True, True, vault_hash, False),
        ]
        vault_block = client.patch(
            "/api/v1/business-portal/businesses/qidvent",
            headers={"Authorization": f"Bearer {co_owner_tok}"},
            json={"enable_public_widget": False},
        )
        assert vault_block.status_code == 403

        # 5. Primary Owner disables Website Widget using Vault Passcode -> widget endpoints return 403
        mock_cur.fetchone.side_effect = [
            (1, "qidvent", "Qidvent", "https://qidvent.com", "", "", "sec", 26, "", "active", 33, True, True, vault_hash, False),
            (1, "qidvent", "Qidvent", "https://qidvent.com", "", "", 26, "", "active", False),
        ]
        disable_w = client.patch(
            "/api/v1/business-portal/businesses/qidvent",
            headers={"Authorization": f"Bearer {primary_tok}"},
            json={"enable_public_widget": False, "vault_pin": "8822"},
        )
        assert disable_w.status_code == 200
        assert disable_w.json()["widget_enabled"] is False

        mock_cur.fetchone.side_effect = [
            (1, "qidvent", "Qidvent", "https://qidvent.com", "", "", "sec", 26, "", "active", None, False),
        ]
        disabled_cfg = client.get("/api/v1/partners/qidvent/widget/config")
        assert disabled_cfg.status_code == 403

        mock_cur.fetchone.side_effect = [
            (26, "Lina", "Qidvent Platform AI", "+2349031610338", "QIDVENT", "qidvent", False),
        ]
        disabled_pub_cfg = client.get("/api/v1/widget/config")
        assert disabled_pub_cfg.status_code == 403

        # 6. Primary Owner adds & removes Co-Owner; Primary Owner cannot be removed
        mock_cur.fetchone.side_effect = [
            (1, "qidvent", "Qidvent", "https://qidvent.com", "", "", "sec", 26, "", "active", 33, True, True, vault_hash, False),
            (34, "partner@qidvent.com", "Partner CoOwner"),
        ]
        add_co = client.post(
            "/api/v1/business-portal/businesses/qidvent/co-owners",
            headers={"Authorization": f"Bearer {primary_tok}"},
            json={"email": "partner@qidvent.com"},
        )
        assert add_co.status_code == 200
        assert mock_co_mail.call_count == 1

        mock_cur.fetchone.side_effect = [
            (1, "qidvent", "Qidvent", "https://qidvent.com", "", "", "sec", 26, "", "active", 33, True, True, vault_hash, False),
        ]
        rm_primary_block = client.delete(
            "/api/v1/business-portal/businesses/qidvent/co-owners/33",
            headers={"Authorization": f"Bearer {primary_tok}"},
        )
        assert rm_primary_block.status_code == 400

        # 7. Super Admin can update Primary Owner Gmail & email a new Vault Passcode strictly to Primary Owner Gmail
        mock_cur.fetchone.side_effect = [
            (1, "Qidvent", 33),
            None,
            (33, "newjimoh@gmail.com", "Jimoh Abdulquadri"),
        ]
        upd_gmail = client.patch(
            "/api/v1/admin/partners/qidvent/primary-owner",
            headers={"Authorization": f"Bearer {super_admin_tok}"},
            json={"email": "newjimoh@gmail.com", "update_existing_email": True},
        )
        assert upd_gmail.status_code == 200
        assert upd_gmail.json()["email"] == "newjimoh@gmail.com"

        mock_cur.fetchone.side_effect = [
            (1, "Qidvent", 33, "newjimoh@gmail.com", "Jimoh Abdulquadri"),
        ]
        reset_pin = client.post(
            "/api/v1/admin/partners/qidvent/reset-vault-passcode",
            headers={"Authorization": f"Bearer {super_admin_tok}"},
        )
        assert reset_pin.status_code == 200
        assert reset_pin.json()["sent_to"] == "newjimoh@gmail.com"
        assert mock_vault_mail.call_count == 1


def test_vault_locked_public_knowledge_and_live_hook_in_ai_chat(monkeypatch):
    """AI Brain (Live Public Knowledge Hook, PDF/FAQ) is Vault-locked and equips Platform AI with live links & plans."""
    from unittest.mock import MagicMock
    import auth as auth_mod
    import sales_agent as sa

    vault_hash = auth_mod.hash_password("8822")
    co_owner_tok = auth_mod.create_user_token(34, "co@qidvent.com", "store_owner", "Partner CoOwner")

    mock_cur = MagicMock()
    mock_conn = MagicMock()
    mock_conn.__enter__ = MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = MagicMock(return_value=False)
    mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cur)
    mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)

    monkeypatch.setenv("ALLOW_TEST_RESET", "true")
    with patch("api.get_conn", return_value=mock_conn), \
         patch("api.ensure_schema_updates"), \
         patch("api.ingest_catalog_text", return_value={"business_id": 26, "filename": "pricing.txt", "chunks_stored": 2}) as mock_ing, \
         patch("api.fetch_platform_public_knowledge_feed", return_value={"ok": True, "url": "https://qidvent.com/api/v1/whatsflow-widget/public-knowledge", "content_type": "application/json", "data": {"plans": [{"name": "Enterprise", "monthly": 30000}], "public_links": {"register_account": "https://qidvent.com/register"}}}) as mock_hook:
        # 1. Co-Owner WITHOUT Vault Passcode is blocked from reading or adding AI Brain knowledge
        mock_cur.fetchone.side_effect = [
            (1, "qidvent", "Qidvent", "https://qidvent.com", "", "", "sec", 26, "", "active", 33, True, True, vault_hash, False, ""),
        ]
        locked_get = client.get(
            "/api/v1/business-portal/businesses/qidvent/knowledge",
            headers={"Authorization": f"Bearer {co_owner_tok}"},
        )
        assert locked_get.status_code == 403

        mock_cur.fetchone.side_effect = [
            (1, "qidvent", "Qidvent", "https://qidvent.com", "", "", "sec", 26, "", "active", 33, True, True, vault_hash, False, ""),
        ]
        locked_patch = client.patch(
            "/api/v1/business-portal/businesses/qidvent",
            headers={"Authorization": f"Bearer {co_owner_tok}"},
            json={"public_knowledge_api_url": "https://qidvent.com/api/v1/whatsflow-widget/public-knowledge"},
        )
        assert locked_patch.status_code == 403

        # 2. Direct /businesses/{plat_id}/catalog bypass is also blocked for non-super-admin partner owners
        mock_cur.fetchone.side_effect = [
            (33, True, "active", "active", True, False, "", "qidvent", True),
        ]
        bypass_res = client.get(
            "/api/v1/businesses/26/catalog",
            headers={"Authorization": f"Bearer {co_owner_tok}"},
        )
        assert bypass_res.status_code == 403

        # 3. With valid X-Vault-Pin, Knowledge read, hook test, FAQ upload, and hook save all succeed
        mock_cur.fetchone.side_effect = [
            (1, "qidvent", "Qidvent", "https://qidvent.com", "", "", "sec", 26, "", "active", 33, True, True, vault_hash, False, "https://qidvent.com/api/v1/whatsflow-widget/public-knowledge"),
        ]
        mock_cur.fetchall.side_effect = [
            [("Qidvent_Public_Knowledge.pdf", 8, None, "Plans & registration guide", None)],
        ]
        ok_get = client.get(
            "/api/v1/business-portal/businesses/qidvent/knowledge",
            headers={"Authorization": f"Bearer {co_owner_tok}", "X-Vault-Pin": "8822"},
        )
        assert ok_get.status_code == 200
        assert ok_get.json()["sources"][0]["filename"] == "Qidvent_Public_Knowledge.pdf"

        mock_cur.fetchone.side_effect = [
            (1, "qidvent", "Qidvent", "https://qidvent.com", "", "", "sec", 26, "", "active", 33, True, True, vault_hash, False, ""),
        ]
        ok_hook = client.post(
            "/api/v1/business-portal/businesses/qidvent/knowledge/test-hook",
            headers={"Authorization": f"Bearer {co_owner_tok}"},
            json={"url": "https://qidvent.com/api/v1/whatsflow-widget/public-knowledge", "vault_pin": "8822"},
        )
        assert ok_hook.status_code == 200
        assert "plans" in ok_hook.json()["sections"]
        assert mock_hook.call_count == 1

        mock_cur.fetchone.side_effect = [
            (1, "qidvent", "Qidvent", "https://qidvent.com", "", "", "sec", 26, "", "active", 33, True, True, vault_hash, False, ""),
        ]
        ok_faq = client.post(
            "/api/v1/business-portal/businesses/qidvent/knowledge/text",
            headers={"Authorization": f"Bearer {co_owner_tok}"},
            json={"filename": "pricing.txt", "raw_text": "Starter, Growth, Professional and Enterprise plans.", "vault_pin": "8822"},
        )
        assert ok_faq.status_code == 200
        assert mock_ing.call_count == 1

    # 4. handle_widget_chat injects Website URL + Live Public Knowledge Hook + fetch_platform_public_knowledge tool
    captured_calls = []

    class FakeResp:
        text = "You can view plans at https://qidvent.com/#software-plans and register at https://qidvent.com/register. How many branches does your store have so I can recommend the right plan?"

    def fake_generate_content(**kwargs):
        captured_calls.append(kwargs)
        return FakeResp()

    sa_cur = MagicMock()
    sa_conn = MagicMock()
    sa_conn.__enter__ = MagicMock(return_value=sa_conn)
    sa_conn.__exit__ = MagicMock(return_value=False)
    sa_conn.cursor.return_value.__enter__ = MagicMock(return_value=sa_cur)
    sa_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
    sa_cur.fetchone.side_effect = [
        (26, "Qidvent Platform AI", "software_saas", "Hello", "formal", "", "Lina", "Multi-branch POS & Inventory", "", "", "", "", "Quadri Olamilekan", True, "QIDVENT", "x_api_key", "", "", "", "qidvent", "", "", True),
    ]

    with patch.object(sa, "get_conn", return_value=sa_conn), \
         patch.object(sa, "_load_partner_public_profile", return_value={"api_base_url": "https://qidvent.com", "public_directory_url": "", "public_knowledge_api_url": "https://qidvent.com/api/v1/whatsflow-widget/public-knowledge", "sync_secret": "sec"}), \
         patch.object(sa, "search_business_catalog", return_value=[]), \
         patch.object(sa, "fetch_platform_public_knowledge_feed", return_value={"ok": True, "url": "https://qidvent.com/api/v1/whatsflow-widget/public-knowledge", "content_type": "application/json", "data": {"public_links": {"register_account": "https://qidvent.com/register"}, "plans": [{"name": "Starter", "monthly": 5000}]}}), \
         patch.object(sa.client.models, "generate_content", side_effect=fake_generate_content):
        out = sa.handle_widget_chat(26, "what are plan?", history=[{"role": "user", "content": "any link to Qidvent pricing?"}])

    assert "https://qidvent.com/register" in out["reply"]
    assert out["chatbox_display_name"] == "Qidvent Desk"
    assert out["brand_initials"] == "QD"
    assert isinstance(out["suggestions"], list) and 2 <= len(out["suggestions"]) <= 3
    assert len(captured_calls) == 1
    prompt_sent = captured_calls[0]["contents"]
    assert "Official Website / Portal URL: https://qidvent.com" in prompt_sent
    assert "LIVE PUBLIC KNOWLEDGE HOOK:" in prompt_sent
    tool_names = [fn.__name__ for fn in (captured_calls[0]["config"].tools or [])]
    assert "fetch_platform_public_knowledge" in tool_names


def test_business_chatbox_branding_desk_fallback_logo_and_suggestions():
    """Verify '<FirstWord> Desk' fallback, initials, Logo upload, and escalation suggestion pills."""
    from unittest.mock import MagicMock
    import auth as auth_mod
    import sales_agent as sa

    assert sa.build_chatbox_display_name("Jim Marof Automobile Hub", "", False) == "Jim Desk"
    assert sa.build_chatbox_display_name("Qidvent Platform AI", "", True) == "Qidvent Desk"
    assert sa.build_chatbox_display_name("Qidvent Platform AI", "Qidvent Concierge", True) == "Qidvent Concierge"
    assert sa.build_brand_initials("Qidvent Platform AI", True) == "QI"
    assert sa.build_brand_initials("Jim Marof Automobile Hub", False) == "JM"

    _rep, esc_pills = sa._extract_and_build_widget_suggestions(
        "you're not helping at all",
        "Sorry about that!",
        False,
        True,
    )
    assert len(esc_pills) <= 3
    assert "Talk to Support on WhatsApp" in esc_pills

    owner_tok = auth_mod.create_user_token(33, "jimohabdulquadri1960@gmail.com", "store_owner", "Jimoh")
    mock_cur = MagicMock()
    mock_conn = MagicMock()
    mock_conn.__enter__ = MagicMock(return_value=mock_conn)
    mock_conn.__exit__ = MagicMock(return_value=False)
    mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cur)
    mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
    mock_cur.fetchone.side_effect = [
        (1, "qidvent", "Qidvent", "https://qidvent.com", "", "", "sec", 26, "", "active", 33, True, True, "", False, ""),
        ("",),
    ]
    with patch("api.get_conn", return_value=mock_conn), \
         patch("api.ensure_schema_updates"), \
         patch("api.upload_to_cloudinary", return_value="https://res.cloudinary.com/demo/image/upload/qidvent-logo.png"):
        res = client.post(
            "/api/v1/business-portal/businesses/qidvent/logo",
            headers={"Authorization": f"Bearer {owner_tok}"},
            files={"file": ("logo.png", b"fake-png-bytes", "image/png")},
        )
    assert res.status_code == 200
    assert res.json()["logo_url"] == "https://res.cloudinary.com/demo/image/upload/qidvent-logo.png"


def test_role_separation_numbered_picker_topic_suggestions_and_wa_cta():
    """Verify Super Admin + Store Owner role separation, numbered picker, breakout, topic-following pills, and clean WA CTA."""
    from unittest.mock import MagicMock
    import api as api_mod
    import sales_agent as sa

    # 1. Super Admin + Store Owner of Hayzed Venture (NOT in whatsflow_partner_owners)
    cur = MagicMock()
    cur.fetchall.side_effect = [
        [(1, "Azeez Ololade Musa", "+2348072178062", "super_admin", "approved")],  # whatsflow_users
        [],  # whatsflow_partner_owners (removed from Qidvent Business Owners)
        [(39, "Hayzed Venture", "HAYZEDVENTUR5938", "qidvent", "owner", "9", "retail")],  # whatsflow_business_members
        [],  # whatsflow_staff on non-platform stores (none on Jim Marof)
    ]
    cur.fetchone.side_effect = [
        (26, "Qidvent Platform AI", "QIDVENT", "qidvent"),  # default platform bot
    ]
    hats = sa.get_phone_workspace_hats(cur, "+2348072178062", scoped_gateway_biz_id=26)
    assert len(hats) == 2
    assert hats[0]["role"] == "super_admin" and hats[0]["store_code"] == "SUPERADMIN"
    assert hats[1]["name"] == "Hayzed Venture" and hats[1]["role"] == "owner"
    assert not any(h.get("role") == "business_owner" for h in hats)

    picker = sa.build_multi_hat_picker_message(hats)
    assert "1. #SUPERADMIN - Developer / Super Admin" in picker
    assert "2. #HAYZEDVENTUR5938 - Owner (Hayzed Venture)" in picker
    assert "3. #GENERAL - Ask a general question" in picker

    # 2. Sticky store breakout on greeting/identity/cross-store questions + numeric picker selection
    with patch("api.get_phone_workspace_hats", return_value=hats):
        # 2a. Greeting while previously sticky on store -> re-prompts numbered picker
        r_cur = MagicMock()
        r_cur.fetchone.return_value = (99, "store", None)
        biz_id, prompt_out, g_hats, _ = api_mod._resolve_inbound_whatsapp_route(
            r_cur, 26, True, "+2348072178062", "Hi"
        )
        assert prompt_out is not None and "3. #GENERAL" in prompt_out and g_hats is None

        # 2b. Selecting '2' while in picker mode locks to Hayzed Venture cleanly
        r_cur.fetchone.return_value = (26, "picker", None)
        biz_id, prompt_out, g_hats, _ = api_mod._resolve_inbound_whatsapp_route(
            r_cur, 26, True, "+2348072178062", "2"
        )
        assert biz_id == 39 and "Hayzed Venture" in (prompt_out or "")

        # 2c. Selecting '3' while in picker mode switches to General Question mode
        r_cur.fetchone.return_value = (26, "picker", None)
        biz_id, prompt_out, g_hats, _ = api_mod._resolve_inbound_whatsapp_route(
            r_cur, 26, True, "+2348072178062", "3"
        )
        assert biz_id == 26 and "General Question" in (prompt_out or "")

        # 2d. Identity/Qidvent-store question breaks out of sticky store into Global Mode
        r_cur.fetchone.return_value = (39, "store", None)
        biz_id, prompt_out, g_hats, _ = api_mod._resolve_inbound_whatsapp_route(
            r_cur, 26, True, "+2348072178062", "list out the stores in qidvent"
        )
        assert prompt_out is None and g_hats == hats

    # 3. Single Store Staff does NOT get a picker on greeting
    staff_hat = [{
        "business_id": 39, "name": "Hayzed Venture", "store_code": "HAYZEDVENTUR5938",
        "is_platform_bot": False, "is_super_admin": False, "is_business_owner": False,
        "partner_slug": "qidvent", "role": "cashier", "full_name": "Tunde Bello",
        "first_name": "Tunde", "branch_name": "Ikeja", "external_store_id": "9", "industry": "retail",
    }]
    with patch("api.get_phone_workspace_hats", return_value=staff_hat):
        s_cur = MagicMock()
        biz_id, prompt_out, g_hats, _ = api_mod._resolve_inbound_whatsapp_route(
            s_cur, 26, True, "+2348031234567", "Hello"
        )
        assert biz_id == 39 and prompt_out is None and g_hats is None

    # 4. Dynamic topic-following widget suggestions override starting tab on real questions
    _, store_pills_from_about_tab = sa._extract_and_build_widget_suggestions(
        "Does Jim Marof store have branches?",
        "Yes, they have 5 locations.",
        explorer_mode=False,
        is_platform_bot=True,
        brand_name="Qidvent",
    )
    assert any("branch" in p.lower() or "product" in p.lower() or "store" in p.lower() for p in store_pills_from_about_tab)

    _, plan_pills_from_store_tab = sa._extract_and_build_widget_suggestions(
        "What are your pricing plans?",
        "We offer Starter, Growth, Professional, and Enterprise.",
        explorer_mode=True,
        is_platform_bot=True,
        brand_name="Qidvent",
    )
    assert "Compare Plan Limits" in plan_pills_from_store_tab

    # 5. Central embed widget has clean Chat on WhatsApp button without internal admin copy
    embed_resp = api_mod.serve_universal_widget_script(MagicMock(base_url="https://api.example.com/"))
    body = embed_resp.body.decode("utf-8")
    assert "WhatsApp chat is not available at the moment. Please try again later." in body
    assert "Set WhatsApp number in Admin" not in body


def test_business_portal_roles_permissions_and_ai_deflection():
    """Verify Business Owner Roles & Permissions endpoints, JSON hook scrubbing, and confident Support deflection."""
    from unittest.mock import MagicMock
    import auth as auth_mod
    import sales_agent as sa

    owner_tok = auth_mod.create_user_token(33, "jimohabdulquadri1960@gmail.com", "business_owner", "Jimoh")

    # 1. GET & PUT Business Portal Roles & Custom Rules
    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.__enter__.return_value = mock_conn
    mock_conn.__exit__.return_value = False
    mock_conn.cursor.return_value.__enter__.return_value = mock_cur
    mock_conn.cursor.return_value.__exit__.return_value = False

    # First call: _require_partner_owner_access -> platform row + primary check, then roles + custom rules
    mock_cur.fetchone.side_effect = [
        (1, "kedaf", "Kedaf", "https://kedaf.com", "", "", "sec", 40, "", "active", 33, True, True, "", False, ""),
        (1, "kedaf", "Kedaf", "https://kedaf.com", "", "", "sec", 40, "", "active", 33, True, True, "", False, ""),
        (1, "kedaf", "Kedaf", "https://kedaf.com", "", "", "sec", 40, "", "active", 33, True, True, "", False, ""),
    ]
    mock_cur.fetchall.side_effect = [
        [("customer", "share_public_stores,share_support_contact", "formal")],  # whatsflow_role_permissions
        [(7, "custom_office_address", "Head Office Address", "Control HQ address visibility", None)],  # custom_permissions
    ]
    with patch("api.get_conn", return_value=mock_conn), patch("api.ensure_schema_updates"):
        get_res = client.get(
            "/api/v1/business-portal/businesses/kedaf/roles",
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert get_res.status_code == 200
        g_json = get_res.json()
        assert any(c["key"] == "share_owner_name" for c in g_json["catalog"])
        assert g_json["roles"]["customer"]["permissions"] == ["share_public_stores", "share_support_contact"]
        assert g_json["custom_permissions"][0]["perm_key"] == "custom_office_address"

        put_res = client.put(
            "/api/v1/business-portal/businesses/kedaf/roles",
            headers={"Authorization": f"Bearer {owner_tok}"},
            json={"role": "customer", "permissions": ["share_public_stores"], "ai_tone": "concise"},
        )
        assert put_res.status_code == 200
        assert put_res.json()["permissions"] == ["share_public_stores"]

        # Default role deletion must fail cleanly with 400
        del_def = client.delete(
            "/api/v1/business-portal/businesses/kedaf/roles/customer",
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert del_def.status_code == 400

    # 2. _filter_public_hook_data_by_perms strips disabled owner/pricing/link sections cleanly
    sample_hook = {
        "founder": {"name": "Hidden Founder Name"},
        "plans": [{"name": "Enterprise", "monthly": 50000}],
        "public_links": {"register": "https://kedaf.com/register"},
        "features": ["POS", "Inventory"],
    }
    scrubbed = sa._filter_public_hook_data_by_perms(sample_hook, {"share_public_stores"})
    assert "founder" not in scrubbed and "plans" not in scrubbed and "public_links" not in scrubbed
    assert scrubbed["features"] == ["POS", "Inventory"]

    # 3. handle_widget_chat with restricted Business policy omits hidden owner name & adds Support deflection rule
    restricted_policy = {
        "role": "customer",
        "allowed_perms": {"share_pricing_plans"},  # owner, developer, public stores, contact, links all OFF
        "hidden_rules": [
            {"key": "share_owner_name", "label": "Business Owner / Founder Name", "desc": ""},
            {"key": "share_public_stores", "label": "Public Partner Stores Directory", "desc": ""},
        ],
        "ai_tone": "formal",
    }
    plat_row = (
        40, "Kedaf Platform AI", "software_saas", "Hello!", "formal", "+2348012345678",
        "Lina", "Enterprise Commerce Suite.", "", "", "", "", "Hidden Boss Name", True,
        "KEDAF", "x_api_key", "", "", "", "kedaf", "Hidden Dev Name", "priv@kedaf.com", True, "", "Kedaf Desk",
    )
    captured = {}

    def _fake_gen(*, model, contents, config):
        captured["contents"] = str(contents or "")
        captured["sys"] = str(config.system_instruction or "")
        captured["tools"] = [t.__name__ for t in (config.tools or [])]
        return type("Resp", (), {"text": "Those founder details are private per company policy. Would you like to contact Support on WhatsApp for more information?\n[SUGGESTIONS: Talk to Support on WhatsApp | What does Kedaf offer?]"})()

    fake_client = type("FakeClient", (), {"models": type("FakeModels", (), {"generate_content": staticmethod(_fake_gen)})()})()
    with patch("sales_agent.get_conn") as mock_sa_conn, \
         patch("sales_agent.search_business_catalog", return_value=[]), \
         patch("sales_agent._load_platform_bot_policy", return_value=restricted_policy), \
         patch("sales_agent.client", fake_client):
        mock_sa_cur = mock_sa_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_sa_cur.fetchone.return_value = plat_row
        res = sa.handle_widget_chat(40, "Who is your owner?", [], "customer")

    assert "Hidden Boss Name" not in captured["contents"]
    assert "Hidden Dev Name" not in captured["contents"]
    assert "priv@kedaf.com" not in captured["contents"]
    assert "list_registered_partner_stores" not in captured["tools"]
    assert "OWNER PRIVACY & DISCLOSURE POLICY" in captured["sys"]
    assert "contact Support or the Admin" in captured["sys"]
    assert "WhatsApp" in res["reply"]

    # 4. Standalone central /embed/widget.js includes dismissible launcher, 2-tab explorer, store picker & no admin text
    embed_resp = client.get("/embed/widget.js")
    assert embed_resp.status_code == 200
    ejs = embed_resp.text
    assert "Hide chat button" in ejs
    assert "Hide until page refresh" in ejs
    assert "Ask About a Store" in ejs
    assert "Search store name or #CODE..." in ejs
    assert "WhatsApp chat is not available at the moment. Please try again later." in ejs
    assert "Set WhatsApp number in Admin" not in ejs
    assert "var PREF_STORAGE_KEY = 'wf_widget_prefs_v1';" in ejs


def test_public_widget_rate_limit_and_ip_extraction():
    from fastapi import HTTPException
    import auth

    req_xff = type("Req", (), {"headers": {"x-forwarded-for": "197.210.55.12, 10.0.0.1"}, "client": type("C", (), {"host": "10.0.0.1"})()})()
    assert auth.extract_client_ip(req_xff) == "197.210.55.12"

    test_ip = "203.0.113.99"
    auth._widget_requests.pop(test_ip, None)
    try:
        # Must comfortably allow > 15 messages (up to PUBLIC_WIDGET_RATE_LIMIT_PER_HOUR = 120)
        for _ in range(30):
            auth.check_public_widget_rate_limit(test_ip)
        for _ in range(auth.PUBLIC_WIDGET_RATE_LIMIT_PER_HOUR - 30):
            auth.check_public_widget_rate_limit(test_ip)
        try:
            auth.check_public_widget_rate_limit(test_ip)
            assert False, "Expected 429 once limit exceeded"
        except HTTPException as exc:
            assert exc.status_code == 429
            detail = exc.detail
            assert "Public demo" not in detail
            assert "Unlock Owner Mode" not in detail
            assert "Chat on WhatsApp" in detail
    finally:
        auth._widget_requests.pop(test_ip, None)


def test_public_knowledge_feed_high_cap_and_widget_rule():
    import sales_agent

    large_payload = {
        "plans": [
            {
                "tier": "starter",
                "name": "Core Plan",
                "includes_whatsflow_ai": False,
                "features": ["POS Checkout"],
                "locked_features": ["WhatsFlow AI Assistant & Automation"],
            }
        ],
        "faqs": [{"question": f"Q{i}", "answer": "X" * 200} for i in range(90)],
    }
    raw_len = len(json.dumps(large_payload))
    assert raw_len > 15000

    fake_resp = type(
        "FakeResp",
        (),
        {
            "status_code": 200,
            "headers": {"content-type": "application/json"},
            "json": staticmethod(lambda: large_payload),
            "text": json.dumps(large_payload),
        },
    )()
    with patch("sales_agent._validate_public_http_url", return_value="https://partner.example.com/public-knowledge"), \
         patch("sales_agent.httpx.get", return_value=fake_resp):
        feed = sales_agent.fetch_platform_public_knowledge_feed(
            "https://partner.example.com/public-knowledge",
            force_refresh=True,
        )
    assert feed["ok"] is True
    assert "summary_truncated" not in feed["data"]
    assert feed["data"]["plans"][0]["locked_features"] == ["WhatsFlow AI Assistant & Automation"]


def test_account_ai_tone_and_plain_english_rule():
    import auth
    import sales_agent

    assert "RBAC" in sales_agent.PLAIN_ENGLISH_NON_DEV_RULE
    assert "custom staff roles" in sales_agent.PLAIN_ENGLISH_NON_DEV_RULE
    assert "developer_technical" in sales_agent.TONE_INSTRUCTIONS

    admin_tok = auth.create_user_token(1, "admin@test.com", "super_admin", "Dev")
    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn") as mock_conn:
        cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        res = client.patch(
            "/api/v1/account/ai-tone",
            json={"preferred_ai_tone": "friendly_lagos"},
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
    assert res.status_code == 200
    assert res.json()["preferred_ai_tone"] == "friendly_lagos"
    assert any("preferred_ai_tone" in str(call[0][0]) for call in cur.execute.call_args_list)


def test_widget_chat_prioritizes_live_hook_contact_over_escalation_phone():
    import sales_agent

    plat_row = (
        26, "Partner Platform AI", "software_saas", "Welcome!", "formal", "+2349031610338",
        "Lina", "Cloud SaaS overview.", "", "", "", "[]",
        "Owner Name", True, "PLAT26", "x_api_key", "", "", "", "partnerx",
        "Dev Name", "old@fallback.example", True, "", "",
    )
    captured = {}

    def _fake_gen(*, model, contents, config):
        captured["contents"] = contents
        captured["system"] = config.system_instruction
        return type("Resp", (), {"text": "Reach support at 08107341203 or support@partnerx.com."})()

    fake_client = type("FakeClient", (), {"models": type("FakeModels", (), {"generate_content": staticmethod(_fake_gen)})()})()
    hook_payload = {
        "ok": True,
        "data": {
            "contact": {"whatsapp_phone": "08107341203", "sales_email": "support@partnerx.com"},
            "plans": [],
        },
    }
    with patch("sales_agent.get_conn") as mock_conn, \
         patch("sales_agent.search_business_catalog", return_value=[]), \
         patch("sales_agent._load_partner_public_profile", return_value={"public_knowledge_api_url": "https://partnerx.example/hook", "sync_secret": "sec"}), \
         patch("sales_agent.fetch_platform_public_knowledge_feed", return_value=hook_payload), \
         patch("sales_agent.client", fake_client):
        cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        cur.fetchone.return_value = plat_row
        out = sales_agent.handle_widget_chat(26, "What is your support number and email?", [], "customer")

    assert "08107341203" in out["reply"]
    assert "08107341203" in captured["contents"]
    assert "support@partnerx.com" in captured["contents"]
    assert "+2349031610338" not in captured["contents"]
    assert "old@fallback.example" not in captured["contents"]


def test_business_portal_stores_sql_params_and_cors_500_safeguard():
    import re
    import auth

    tok = auth.create_user_token(1, "owner@acme.example", "store_owner", "Acme Owner")
    executed: list[tuple[str, tuple]] = []

    def _fake_exec(sql, params=()):
        s = str(sql)
        executed.append((s, tuple(params) if isinstance(params, (list, tuple)) else (params,)))

    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn") as mock_conn:
        cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        cur.execute.side_effect = _fake_exec
        cur.fetchone.return_value = (
            1, "acme", "Acme", "https://acme.example", "", "", "sec", 26,
            "+2349031610338", "active", 1, True, True, "", False, "",
        )
        cur.fetchall.return_value = []
        res = client.get(
            "/api/v1/business-portal/businesses/acme/stores",
            headers={"Authorization": f"Bearer {tok}", "Origin": "https://whatsflow-ai-auto.vercel.app"},
        )

    assert res.status_code == 200
    assert res.json() == []
    stores_queries = [(sql, params) for sql, params in executed if "FROM whatsflow_businesses b" in sql]
    assert len(stores_queries) == 1
    sql_text, sql_params = stores_queries[0]
    assert len(re.findall(r"(?<!%)%s", sql_text)) == len(sql_params) == 5

    # Unhandled backend errors must still pass through CORSMiddleware with JSON detail (no opaque NetworkError).
    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn", side_effect=RuntimeError("db hiccup")):
        err_res = client.get(
            "/api/v1/business-portal/businesses/acme/stores",
            headers={"Authorization": f"Bearer {tok}", "Origin": "https://whatsflow-ai-auto.vercel.app"},
        )
    assert err_res.status_code == 500
    assert err_res.headers.get("access-control-allow-origin") == "*"
    assert "Something went wrong" in err_res.json().get("detail", "")
    assert "RuntimeError" not in err_res.text


def test_phase1_to_3_security_rag_global_multi_turn_and_widget_hardening(monkeypatch):
    """Regression coverage for Phase 1-3 fixes: global multi-turn KeyError, SSRF/PDF guards, webhook fail-closed, GCal HMAC state & widget disclosure."""
    import auth as auth_mod
    import catalog_rag
    import sales_agent as sa

    # 1. Global Mode 2nd+ turn reads m['content'] without crashing with KeyError('text')
    global_hats = [
        {
            "business_id": 70,
            "name": "Acme Platform AI",
            "store_code": "ACME",
            "is_platform_bot": True,
            "is_super_admin": True,
            "is_business_owner": False,
            "partner_slug": "acme",
            "role": "super_admin",
            "preferred_ai_tone": "developer_technical",
            "full_name": "Ada Dev",
            "first_name": "Ada",
            "branch_name": "",
            "external_store_id": "",
            "industry": "software_saas",
        }
    ]
    fake_client = type(
        "FakeClient",
        (),
        {
            "models": type(
                "FakeModels",
                (),
                {"generate_content": staticmethod(lambda **kw: type("R", (), {"text": "Turn 2 reply ready."})())},
            )()
        },
    )()
    fake_primary_biz = {"id": 70, "name": "Acme Platform AI", "industry": "software_saas"}
    with patch("sales_agent.get_chat_context", return_value=(fake_primary_biz, [{"role": "user", "content": "Hi"}, {"role": "assistant", "content": "Hello Ada"}], [])), \
         patch("sales_agent.client", fake_client), \
         patch("sales_agent.save_conversation_turn", return_value="2026-12-27T10:00:00+00:00"):
        g_out = sa.handle_global_whatsapp_message(70, "+2348012345678", "Show overview", global_hats)
    assert g_out["global_mode"] is True
    assert "Turn 2 reply ready." in g_out["reply"]

    # 2. SSRF DNS rebinding protection rejects host resolving to loopback/metadata IPs
    with patch("catalog_rag.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("169.254.169.254", 0))]):
        with pytest.raises(ValueError, match="private"):
            catalog_rag._validate_public_http_url("https://metadata.attacker.com/latest")

    # 3. Signed OAuth state & public voice call_token tampering rejected
    signed = auth_mod.create_signed_state("gcal_oauth", {"business_id": 25}, ttl_seconds=600)
    assert auth_mod.verify_signed_state(signed, "gcal_oauth") == {"business_id": 25}
    assert auth_mod.verify_signed_state(signed, "wrong_purpose") is None
    assert auth_mod.verify_signed_state(signed + "tamper", "gcal_oauth") is None

    # 4. Fail-closed Twilio & Voice Worker webhooks when secrets are unset and not mocked inside request check
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "")
    monkeypatch.setenv("VOICE_WORKER_SECRET", "")
    # Under PYTEST_CURRENT_TEST clear env bypass check via direct signature helper only when unset
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    tw_blocked = client.post("/webhook/twilio", data={"From": "+2348011112222", "Body": "Hi"})
    assert tw_blocked.status_code == 503
    vw_blocked = client.post("/api/v1/voice/worker/call-complete", json={"business_id": 1, "call_id": 1})
    assert vw_blocked.status_code == 503
    monkeypatch.setenv("VOICE_WORKER_SECRET", "worker_secret_99")
    vw_bad = client.post(
        "/api/v1/voice/worker/call-complete",
        json={"business_id": 1, "call_id": 1},
        headers={"X-Voice-Worker-Key": "wrong_secret"},
    )
    assert vw_bad.status_code == 403

    # 5. Widget config hides public_stores and whatsapp_number when disclosure policy disables them
    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn") as mock_conn, \
         patch("api._load_platform_bot_policy", return_value={"allowed_perms": {"share_onboarding_links"}, "hidden_rules": [], "ai_tone": "formal"}):
        cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        cur.fetchone.side_effect = [
            (1, "Lina", "Acme Platform AI", "+2348012345678", "ACME", "acme"),
            ("", "", "Acme Platform AI", ""),
        ]
        cfg_hidden = client.get("/api/v1/widget/config")
    assert cfg_hidden.status_code == 200
    assert cfg_hidden.json()["public_stores"] == []
    assert cfg_hidden.json()["whatsapp_number"] is None
    assert cfg_hidden.json()["can_share_plans"] is False
    assert cfg_hidden.json()["can_share_links"] is True

    # 6. /embed/widget.js mounts safely on DOMContentLoaded and uses DOM APIs instead of innerHTML for WA picker
    embed_body = client.get("/embed/widget.js").text
    assert "aMain.innerHTML" not in embed_body
    assert "DOMContentLoaded" in embed_body
    assert "sendingByTab" in embed_body
    assert "AbortController" in embed_body
    assert 'data.widget_enabled === false' in embed_body


def test_widget_developer_inquiry_lead_escalation():
    import sales_agent as sa

    # 1. Invalid phone rejected cleanly
    bad = sa._create_developer_lead_escalation("Qidvent Desk", "123", "Wants to contact developer")
    assert bad["ok"] is False

    # 2. Valid visitor phone builds alert for standalone WhatsFlow Platform AI / developer without leaking
    with patch("sales_agent.get_conn") as mock_sa_conn:
        cur = mock_sa_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        cur.fetchone.side_effect = [
            (138, "1555260094339049", "+2348072178062"),
            (555,),
        ]
        good = sa._create_developer_lead_escalation(
            "Qidvent Desk",
            "08091112233",
            "Asked about the developer and requested callback",
            visitor_name="Tunde",
        )
    assert good["ok"] is True
    assert good["forwarded_to_developer"] is True
    assert good["visitor_phone"] == "08091112233"
    assert good["escalation_alert"]["target_phones"] == ["+2348072178062"]
    assert good["escalation_alert"]["whatsapp_phone_id"] == "1555260094339049"

    # 3. Widget HTTP endpoint dispatches escalation alert via WhatsApp and strips escalation_alert from response JSON
    fake_out = {
        "reply": "Thank you. Your request and contact details have been forwarded to our development team, and a member of the team will reach out to you shortly.",
        "assistant_name": "Lina",
        "business_name": "Qidvent",
        "chatbox_display_name": "Qidvent Desk",
        "logo_url": None,
        "brand_initials": "QD",
        "suggestions": ["Explore Qidvent plans"],
        "store_code": "QIDVENT",
        "escalation_alert": good["escalation_alert"],
    }
    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn") as mock_conn, \
         patch("api._resolve_partner_config", return_value={"status": "active", "sync_secret": "s", "widget_enabled": True}), \
         patch("api._resolve_partner_widget_bot", return_value=(26, "Lina", "Qidvent Platform AI", "2349031610338")), \
         patch("api.handle_widget_chat", return_value=dict(fake_out)), \
         patch("api.send_whatsapp_cloud_reply", return_value=True) as mock_wa:
        _ = mock_conn
        res = client.post(
            "/api/v1/widget/chat",
            json={
                "partner_slug": "qidvent",
                "mode": "platform",
                "message": "08091112233",
                "history": [
                    {"role": "user", "content": "who is the developer?"},
                    {"role": "assistant", "content": "Azeez Ololade Musa built the AI software. Would you like to contact the development team?"},
                    {"role": "user", "content": "Yes"},
                    {"role": "assistant", "content": "Please drop your phone number and our development team will get back to you as soon as possible."},
                ],
            },
        )
    assert res.status_code == 200
    body = res.json()
    assert "escalation_alert" not in body
    assert "forwarded to our development team" in body["reply"]
    mock_wa.assert_called_once()
    assert mock_wa.call_args[0][0] == "1555260094339049"
    assert mock_wa.call_args[0][1] == "+2348072178062"
    assert "8091112233" in mock_wa.call_args[0][2]

    # 4. Asking visitor to drop their phone/WhatsApp or email returns empty suggestions,
    # while normal developer intro keeps suggestions
    txt_no_pills, pills_empty = sa._extract_and_build_widget_suggestions(
        "Yes, contact developer",
        "Please drop your phone/WhatsApp number or email address, and our development team will get back to you as soon as possible.\n[SUGGESTIONS: Enter my phone number | Contact support]",
        True,
        True,
        "Qidvent",
    )
    assert pills_empty == []
    assert "[SUGGESTIONS:" not in txt_no_pills

    # 5. Email-only visitor inquiry also escalates cleanly to developer WhatsApp
    with patch("sales_agent.get_conn") as mock_sa_conn2:
        cur2 = mock_sa_conn2.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        cur2.fetchone.side_effect = [
            (138, "1555260094339049", "+2348072178062"),
            (556,),
        ]
        email_lead = sa._create_developer_lead_escalation(
            "Qidvent Desk",
            reason_summary="Company partnership inquiry",
            visitor_email="ceo@company.com",
        )
    assert email_lead["ok"] is True
    assert email_lead["visitor_email"] == "ceo@company.com"
    assert "ceo@company.com" in email_lead["escalation_alert"]["message"]

    # 6. Standalone WhatsFlow Platform AI tools include lookup_registered_business and return parent_business
    with patch("sales_agent.get_conn") as mock_biz_conn:
        cur_b = mock_biz_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        cur_b.fetchall.side_effect = [
            [("qidvent", "Qidvent", "Multi-branch POS & inventory SaaS", "", "+2349031610338")],
            [(51, "Hayzed Venture", "HAYZEDVENTUR5938", True, True, "retail", "", "", "Qidvent")],
        ]
        tools = sa._build_platform_store_tools("")
        lookup_tool = next((t for t in tools if getattr(t, "__name__", "") == "lookup_registered_business"), None)
        assert lookup_tool is not None
        b_out = lookup_tool("qidvent")
    assert b_out["ok"] is True
    assert b_out["matched_businesses"][0]["business_name"] == "Qidvent"
    assert b_out["matched_businesses"][0]["public_stores_under_business"] == ["Hayzed Venture"]

    txt_with_pills, pills_dev = sa._extract_and_build_widget_suggestions(
        "who is the developer?",
        "Azeez Ololade Musa built the AI software. Would you like to contact the development team?\n[SUGGESTIONS: Yes, contact developer | Explore Qidvent plans]",
        True,
        True,
        "Qidvent",
    )
    assert pills_dev == ["Yes, contact developer", "Explore Qidvent plans"]
    assert "Azeez Ololade Musa" in txt_with_pills












































def test_automation_settings_missed_demands_quick_replies_and_retention_policy():
    from unittest.mock import MagicMock
    import api
    import auth

    class _FakeCursor:
        def __init__(self):
            self._one = None
            self._all = []

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            s = " ".join(str(sql).split()).lower()
            if "update whatsflow_businesses" in s and "returning" in s:
                self._one = (False, "weekly", False, 12, "#2563eb")
            elif "update whatsflow_missed_demands" in s and "returning" in s:
                self._one = (7,)
            elif "from whatsflow_businesses" in s and "digest_enabled" in s:
                self._one = (True, "daily", True, 6, "#059669")
            elif "from whatsflow_businesses" in s and "quick_replies" in s:
                self._one = (json.dumps(["Pickup is open 9am-6pm"]),)
            elif "from whatsflow_missed_demands" in s:
                self._all = [(7, "Solar Inverter 5kVA", "Do you sell Solar Inverter 5kVA?", "whatsapp", 3, None)]
            elif "from whatsflow_platform_settings" in s:
                self._one = ("30",)
            else:
                self._one = None
                self._all = []

        def fetchone(self):
            return self._one

        def fetchall(self):
            return self._all

    class _FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return _FakeCursor()

        def commit(self):
            return None

    app.dependency_overrides[api.require_business_access] = lambda: None
    app.dependency_overrides[api.require_business_owner] = lambda: None
    app.dependency_overrides[auth.require_super_admin] = lambda: {"role": "super_admin", "user_id": 1}
    try:
        with patch("api.ensure_schema_updates"), patch("api.get_conn", return_value=_FakeConn()):
            r1 = client.get("/api/v1/businesses/1/automation-settings")
            assert r1.status_code == 200
            assert r1.json()["digest_enabled"] is True
            assert r1.json()["widget_brand_color"] == "#059669"

            r2 = client.put(
                "/api/v1/businesses/1/automation-settings",
                json={
                    "digest_enabled": False,
                    "digest_frequency": "weekly",
                    "demand_tracker_enabled": False,
                    "auto_remind_hours": 12,
                    "widget_brand_color": "#2563eb",
                },
            )
            assert r2.status_code == 200
            assert r2.json()["digest_enabled"] is False
            assert r2.json()["widget_brand_color"] == "#2563eb"

            r3 = client.get("/api/v1/businesses/1/missed-demands")
            assert r3.status_code == 200
            assert r3.json()["items"][0]["item_query"] == "Solar Inverter 5kVA"

            r4 = client.post("/api/v1/businesses/1/missed-demands/7/resolve")
            assert r4.status_code == 200
            assert r4.json()["ok"] is True

            r5 = client.get("/api/v1/businesses/1/quick-replies")
            assert r5.status_code == 200
            assert r5.json()["quick_replies"] == ["Pickup is open 9am-6pm"]

            r6 = client.put(
                "/api/v1/businesses/1/quick-replies",
                json={"quick_replies": ["Delivery takes 24h", "Payment confirmed"]},
            )
            assert r6.status_code == 200
            assert len(r6.json()["quick_replies"]) == 2

            r7 = client.get("/api/v1/admin/retention-policy")
            assert r7.status_code == 200
            assert r7.json()["retention_days"] == 30

            r8 = client.put("/api/v1/admin/retention-policy", json={"retention_days": 50})
            assert r8.status_code == 200
            assert r8.json()["retention_days"] == 50
    finally:
        app.dependency_overrides.clear()


def test_widget_jfif_webp_upload_cross_store_search_and_ui_controls():
    import api
    import sales_agent as sa

    raw_b, clean_mime, is_img = api._normalize_widget_image(b"fake-jfif", "application/octet-stream", "bulb2.jfif")
    assert is_img is True and clean_mime == "image/jpeg" and raw_b == b"fake-jfif"

    raw_w, clean_w_mime, is_w = api._normalize_widget_image(b"fake-webp", "image/webp", "lamp.webp")
    assert is_w is True and clean_w_mime == "image/webp" and raw_w == b"fake-webp"

    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn") as mock_conn, \
         patch("api.upload_to_cloudinary", return_value="https://res.cloudinary.com/demo/image/upload/bulb2.jpg"), \
         patch(
             "api.handle_widget_chat",
             return_value={
                 "reply": "Jim Marof Automobile Hub carries 04 Bulb (9,100 NGN).",
                 "assistant_name": "Lina",
                 "business_name": "Qidvent Desk",
                 "store_code": "QIDVENT",
             },
         ) as mock_hwc:
        mock_cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_cur.fetchone.return_value = (26, "Lina", "Qidvent Platform AI", "+2349031610338")
        up_res = client.post(
            "/api/v1/widget/upload",
            data={"caption": "Do you have this product?", "mode": "directory"},
            files={"file": ("bulb2.jfif", b"fake-jfif-bytes", "application/octet-stream")},
        )
    assert up_res.status_code == 200
    assert mock_hwc.call_args.kwargs.get("visual_bytes") == b"fake-jfif-bytes"
    assert mock_hwc.call_args.kwargs.get("media_mime") == "image/jpeg"

    tools = sa._build_platform_store_tools("qidvent", visual_bytes=b"fake-img", visual_mime="image/jpeg")
    cross_tool = next((t for t in tools if getattr(t, "__name__", "") == "search_all_public_stores_products"), None)
    assert cross_tool is not None

    with patch(
        "sales_agent._search_public_partner_stores",
        return_value=[{
            "id": 3,
            "name": "Jim Marof Automobile Hub",
            "store_code": "JIMMAROFAUTO2883",
            "live_api_key": "",
            "live_api_auth_type": "x_api_key",
            "live_api_auth_header": "",
            "live_api_sources": [{"name": "products", "url": "https://qidvent.com/api/products", "public_read": True}],
        }],
    ), patch(
        "sales_agent.fetch_live_business_data",
        return_value={
            "ok": True,
            "items": [
                {"name": "04 Bulb", "price": 9100, "stock": 0, "image_url": "https://cdn.example/bulb.jpg"},
                {"name": "5W Bulb", "price": 4500, "stock": 10, "image_url": "https://cdn.example/bulb5.jpg"},
            ],
        },
    ), patch(
        "sales_agent._visual_compare_product_candidates",
        return_value={"ok": True, "matched_product_name": "04 Bulb @ Jim Marof Automobile Hub (9100 NGN)", "confidence": "high"},
    ), patch("sales_agent.search_business_catalog", return_value=[]):
        out = cross_tool("Smartvolt 12W LED Bulb")
    assert out["found"] is True
    assert out["matched_stores"][0]["store_name"] == "Jim Marof Automobile Hub"
    assert out["matched_stores"][0]["products"][0]["name"] == "04 Bulb"
    assert out["variety_count"] == 2
    assert out["price_range"] == {"count": 2, "min_price": 4500.0, "max_price": 9100.0, "avg_price": 6800.0}
    assert out["visual_match"]["matched_product_name"] == "04 Bulb @ Jim Marof Automobile Hub (9100 NGN)"

    wjs = client.get("/embed/widget.js")
    assert wjs.status_code == 200
    assert "wf-stage-bar" in wjs.text
    assert "Do you have this product?" in wjs.text
    assert "Show text" in wjs.text

    bad_img = client.post(
        "/api/v1/widget/upload",
        data={"caption": "Check this", "mode": "directory"},
        files={"file": ("logo.svg", b"<svg></svg>", "image/svg+xml")},
    )
    assert bad_img.status_code == 415
    assert "Unsupported image format" in bad_img.json()["detail"]

    from unittest.mock import MagicMock
    mock_sa_cur = MagicMock()
    mock_sa_conn = MagicMock()
    mock_sa_conn.__enter__ = MagicMock(return_value=mock_sa_conn)
    mock_sa_conn.__exit__ = MagicMock(return_value=False)
    mock_sa_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_sa_cur)
    mock_sa_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
    mock_sa_cur.fetchall.return_value = [
        (3, "Jim Marof Automobile Hub", "JIMMAROFAUTO2883", "https://qidvent.com/api/products", "", "", "", "x_api_key", "", "retail", "Auto parts & bulbs", True, "2348011112222"),
    ]
    with patch("sales_agent.get_conn", return_value=mock_sa_conn):
        listed = sa._search_public_partner_stores("", "qidvent", require_ai_active=True, list_all=True)
        assert len(listed) == 1
        assert listed[0]["name"] == "Jim Marof Automobile Hub"
        assert sa._search_public_partner_stores("", "qidvent", require_ai_active=True) == []

    # Download helper normalizes .jfif and inline data URIs cleanly
    with patch("sales_agent.safe_public_http_get", return_value=(200, {"content-type": "image/jfif"}, b"imgbytes", "https://cdn.example/a.jfif")):
        dl_res = sa._download_public_image_bytes("https://cdn.example/a.jfif")
        assert dl_res == (b"imgbytes", "image/jpeg")

    # search_public_store_products also runs visual comparison for named stores
    with patch(
        "sales_agent._lookup_public_partner_store",
        return_value={
            "id": 3,
            "name": "Jim Marof Automobile Hub",
            "store_code": "JIMMAROFAUTO2883",
            "live_api_key": "",
            "live_api_auth_type": "x_api_key",
            "live_api_auth_header": "",
            "live_api_sources": [{"name": "products", "url": "https://qidvent.com/api/products", "public_read": True}],
        },
    ), patch(
        "sales_agent.fetch_live_business_data",
        side_effect=[
            {"ok": True, "items": []},
            {"ok": True, "items": [{"name": "04 Bulb", "selling_price": 9100, "image_url": "/api/v1/public/products/1/image"}]},
        ],
    ), patch(
        "sales_agent._visual_compare_product_candidates",
        return_value={"ok": True, "matched_product_name": "04 Bulb (9100 NGN)", "confidence": "high"},
    ), patch("sales_agent.search_business_catalog", return_value=[]):
        named_out = next(t for t in tools if getattr(t, "__name__", "") == "search_public_store_products")("Jim Marof", "Smartvolt 12W LED Bulb")
    assert named_out["found"] is True
    assert named_out["visual_match"]["matched_product_name"] == "04 Bulb (9100 NGN)"

    # Store #CODES are hidden by default unless user explicitly asks for store code / connect
    with patch(
        "sales_agent._query_public_partner_stores",
        return_value={
            "public_stores": [{"store_name": "Hayzed Venture", "store_code": "#HAYZEDVENTUR5938"}],
            "hidden_count": 0,
        },
    ):
        hidden_list = next(
            t for t in sa._build_platform_store_tools("qidvent", include_store_codes=False)
            if getattr(t, "__name__", "") == "list_registered_partner_stores"
        )()
        assert "store_code" not in hidden_list["public_stores"][0]
        shown_list = next(
            t for t in sa._build_platform_store_tools("qidvent", include_store_codes=True)
            if getattr(t, "__name__", "") == "list_registered_partner_stores"
        )()
        assert shown_list["public_stores"][0]["store_code"] == "#HAYZEDVENTUR5938"
    assert (
        sa._strip_unrequested_store_codes("* Hayzed Venture (#HAYZEDVENTUR5938)", "What stores are on Qidvent?")
        == "* Hayzed Venture"
    )
    assert "#HAYZEDVENTUR5938" in sa._strip_unrequested_store_codes(
        "Hayzed Venture (#HAYZEDVENTUR5938)", "What is Hayzed Venture store code?"
    )

    captured_asr: dict = {}

    def _fake_asr(*, model, contents, config):
        captured_asr["model"] = model
        captured_asr["prompt"] = contents[1]
        return type("Resp", (), {"text": "Do you sell hose (H-O-S-E)? Do you understand me at all?"})()

    fake_asr_client = type("FakeClient", (), {"models": type("FakeModels", (), {"generate_content": staticmethod(_fake_asr)})()})()
    with patch("sales_agent.client", fake_asr_client):
        tr = sa.transcribe_whatsapp_audio(b"fake-audio", "audio/webm")
    assert captured_asr["model"] == sa.GEN_MODEL
    for bad_bait in ("Yoruba", "Igbo", "Hausa", "Pidgin"):
        assert bad_bait not in captured_asr["prompt"]
    assert "hose (H-O-S-E)" in tr
    assert sa._clean_asr_transcript("Do you sell HOS? Foo Foo Foo ni mi o") == "Do you sell HOS? Foo ni mi o"

    compacted = sa._compact_catalog_items_for_cache(
        [{"name": "04 Bulb", "category": "Lighting", "selling_price": 9100, "cost_price": 8000, "stock": 5, "image_url": "/img/1.jpg"}],
        "https://qidvent.com/api/v1/public/products",
    )
    assert len(compacted) == 1
    assert compacted[0]["name"] == "04 Bulb"
    assert compacted[0]["selling_price"] == 9100
    assert compacted[0]["image_url"] == "https://qidvent.com/img/1.jpg"
    assert "cost_price" not in compacted[0] and "stock" not in compacted[0]


def test_visual_mismatch_gating_and_lighting_category_search():
    """Verify non-matching uploaded photos do not claim false availability and category follow-ups find items."""
    from unittest.mock import patch
    import sales_agent as sa

    assert sa._extract_search_tokens("View lighting options") == (["lighting"], False)
    assert sa._extract_search_tokens("List all products") == ([], True)

    sample_catalog = [
        {"name": "04 Bulb", "category": "Automobile Interior & Exterior", "selling_price": 9100, "image_url": "https://cdn.example/04bulb.jpg"},
        {"name": "2 eye Led Light", "category": "Automobile Interior & Exterior", "selling_price": 2200},
        {"name": "20 Led Fog Light", "category": "Automobile Interior & Exterior", "selling_price": 3700},
        {"name": "Black Hose", "category": "Auto Spare Parts", "selling_price": 550},
    ]
    lighting_hits = sa._rank_catalog_rows_by_tokens(sample_catalog, ["lighting"], require_all=True)
    assert {item["name"] for item in lighting_hits} == {"04 Bulb", "2 eye Led Light", "20 Led Fog Light"}

    store_stub = [{
        "id": 39,
        "name": "Jim Marof Automobile Hub",
        "store_code": "JIMMAROFAUTO2883",
        "live_api_key": "",
        "live_api_auth_type": "x_api_key",
        "live_api_auth_header": "",
        "live_api_sources": [{"name": "products", "url": "https://qidvent.com/api/products", "public_read": True}],
    }]

    captured_candidates: list[dict] = []

    def _fake_vis_no_match(img_bytes, img_mime, candidates):
        captured_candidates.clear()
        captured_candidates.extend(candidates)
        return {"ok": True, "compared_count": len(candidates), "matched_product_name": None, "confidence": "high"}

    vis_tools = sa._build_platform_store_tools("qidvent", visual_bytes=b"street-light-webp", visual_mime="image/webp")
    vis_search = next(t for t in vis_tools if getattr(t, "__name__", "") == "search_all_public_stores_products")

    with patch("sales_agent._search_public_partner_stores", return_value=store_stub), \
         patch("sales_agent.fetch_live_business_data", return_value={"ok": True, "items": sample_catalog}), \
         patch("sales_agent._visual_compare_product_candidates", side_effect=_fake_vis_no_match), \
         patch("sales_agent.search_business_catalog", return_value=[]):
        # 1) Uploaded LED street light (box.webp) hits car fog lights loosely by 'led'/'light', still checks 04 Bulb photo, and refuses false match
        mismatch_out = vis_search("LED street light")
        assert len(captured_candidates) == 1 and "04 Bulb" in captured_candidates[0]["name"]
        assert mismatch_out["found"] is False
        assert mismatch_out["exact_product_found"] is False
        assert mismatch_out["matched_stores"] == []
        assert mismatch_out["price_range"] is None
        assert mismatch_out["visual_verification_status"] == "not_matched"
        assert mismatch_out["related_category_alternatives"]

        # 2) Uploaded photo of an unphotographed exact-match product ('Black Hose') still succeeds conservatively
        hose_out = vis_search("Black Hose")
        assert hose_out["found"] is True
        assert hose_out["exact_product_found"] is True
        assert hose_out["visual_verification_status"] == "text_match_no_catalog_photos"
        assert hose_out["matched_stores"][0]["products"][0]["name"] == "Black Hose"

    # 3) Text follow-up 'View lighting options' returns lights & bulbs instead of contradicting with 0 hits
    text_tools = sa._build_platform_store_tools("qidvent", visual_bytes=None)
    text_search = next(t for t in text_tools if getattr(t, "__name__", "") == "search_all_public_stores_products")
    with patch("sales_agent._search_public_partner_stores", return_value=store_stub), \
         patch("sales_agent.fetch_live_business_data", return_value={"ok": True, "items": sample_catalog}), \
         patch("sales_agent.search_business_catalog", return_value=[]):
        lighting_out = text_search("View lighting options")
    assert lighting_out["found"] is True
    assert lighting_out["variety_count"] == 3
    assert lighting_out["price_range"] == {"count": 3, "min_price": 2200.0, "max_price": 9100.0, "avg_price": 5000.0}

    # 4) _visual_compare_product_candidates keeps store/SKU names out of Gemini vision prompt and supports exact byte hash fast-path
    captured_vis_prompts: list[str] = []

    def _fake_vis_gen(*, model, contents, config):
        captured_vis_prompts.extend(str(c) for c in contents if isinstance(c, str))
        return type("Resp", (), {"text": '{"matched_candidate": "Candidate 1", "confidence": "high", "visual_notes": "Same packaging"}'})()

    fake_vis_client = type("FakeClient", (), {"models": type("FakeModels", (), {"generate_content": staticmethod(_fake_vis_gen)})()})()
    with patch("sales_agent._download_public_image_bytes", return_value=(b"catalog-bulb-bytes", "image/jpeg")), \
         patch("sales_agent.client", fake_vis_client):
        neutral_res = sa._visual_compare_product_candidates(
            b"uploaded-smartvolt-bytes",
            "image/jpeg",
            [{"name": "04 Bulb @ Jim Marof Automobile Hub (9100.00 NGN)", "image_url": "https://cdn.example/04bulb.jpg"}],
        )
    assert neutral_res["ok"] is True
    assert neutral_res["matched_product_name"] == "04 Bulb @ Jim Marof Automobile Hub (9100.00 NGN)"
    joined_vis = "\n".join(captured_vis_prompts)
    assert "Candidate 1" in joined_vis
    assert "Automobile Hub" not in joined_vis and "04 Bulb" not in joined_vis

    # Exact byte-for-byte hash match short-circuits without calling Gemini
    with patch("sales_agent._download_public_image_bytes", return_value=(b"exact-same-bytes", "image/jpeg")), \
         patch("sales_agent.client") as untouched_client:
        sha_res = sa._visual_compare_product_candidates(
            b"exact-same-bytes",
            "image/jpeg",
            [{"name": "04 Bulb @ Jim Marof Automobile Hub (9100.00 NGN)", "image_url": "https://cdn.example/04bulb.jpg"}],
        )
    assert sha_res["ok"] is True and sha_res["matched_product_name"] == "04 Bulb @ Jim Marof Automobile Hub (9100.00 NGN)"
    assert not untouched_client.models.generate_content.called

    # Positive visual match populates exact_visual_match_price directly
    with patch("sales_agent._search_public_partner_stores", return_value=store_stub), \
         patch("sales_agent.fetch_live_business_data", return_value={"ok": True, "items": sample_catalog}), \
         patch(
             "sales_agent._visual_compare_product_candidates",
             return_value={"ok": True, "compared_count": 1, "matched_product_name": "04 Bulb @ Jim Marof Automobile Hub (9100.00 NGN)", "confidence": "high"},
         ), \
         patch("sales_agent.search_business_catalog", return_value=[]):
        bulb_exact_out = vis_search("LED Bulb")
    assert bulb_exact_out["found"] is True
    assert bulb_exact_out["exact_visual_match_price"] == "9,100 NGN"
    assert bulb_exact_out["matched_stores"][0]["products"][0]["name"] == "04 Bulb"


def test_whatsapp_picker_turn_logged_admin_scope_and_bulk_escalations():
    """Verify picker WhatsApp turns log cleanly, admin message-logs support scope filtering, and bulk escalation endpoints work."""
    from datetime import datetime, timezone
    from unittest.mock import patch
    from fastapi.testclient import TestClient
    import api
    import auth

    app = api.app
    client = TestClient(app)

    # 1) Meta webhook picker_prompt also logs the incoming message + picker reply turn
    logged_turns: list[dict] = []

    def _fake_picker_save(biz_id, phone, user_txt, bot_txt, **kwargs):
        logged_turns.append({
            "business_id": biz_id,
            "phone": phone,
            "user_text": user_txt,
            "reply": bot_txt,
            **kwargs,
        })

    class _PickerFakeCur:
        def execute(self, sql, params=None):
            return None

        def fetchone(self):
            return (138, True, "active", True, "")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class _PickerFakeConn:
        def cursor(self):
            return _PickerFakeCur()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    wa_payload = {
        "entry": [{
            "changes": [{
                "value": {
                    "metadata": {"phone_number_id": "1555260094339049"},
                    "contacts": [{"wa_id": "2348072178062", "profile": {"name": "Azeez"}}],
                    "messages": [{"id": "wamid.picker_test_1", "from": "2348072178062", "type": "text", "text": {"body": "Hi"}}],
                }
            }]
        }]
    }
    with patch("api._verify_meta_signature"), \
         patch("api._claim_webhook_message_id", return_value=True), \
         patch("api.get_conn", return_value=_PickerFakeConn()), \
         patch("api._resolve_inbound_whatsapp_route", return_value=(138, "Choose 1 or 2", None, None)), \
         patch("api.send_whatsapp_cloud_reply") as mock_send_wa, \
         patch("api.save_conversation_turn", side_effect=_fake_picker_save), \
         patch("api.publish_business_event"):
        w_res = client.post("/webhook/whatsapp", json=wa_payload)
    assert w_res.status_code == 200
    assert w_res.json()["status"] == "store_picker_sent"
    assert mock_send_wa.called
    assert len(logged_turns) == 1
    assert logged_turns[0]["business_id"] == 138
    assert logged_turns[0]["user_text"] == "Hi"
    assert logged_turns[0]["reply"] == "Choose 1 or 2"
    assert logged_turns[0]["channel"] == "whatsapp"

    # 2) Admin message-logs scope filtering & bulk escalations
    now_dt = datetime(2026, 12, 29, 13, 30, tzinfo=timezone.utc)
    seen_sql: list[tuple[str, object]] = []

    class _AdminLogCur:
        def __init__(self):
            self._rows = []
            self._one = None

        def execute(self, sql, params=None):
            s = " ".join(str(sql).split())
            seen_sql.append((s, params))
            self._rows = []
            self._one = None
            if "FROM whatsflow_businesses b" in s and "ORDER BY" in s:
                self._rows = [
                    (138, "WhatsFlow Platform AI", True, ""),
                    (26, "Qidvent Platform AI", True, "qidvent"),
                ]
            elif "SELECT COUNT(*) FROM whatsflow_messages" in s:
                self._one = (2,)
            elif "FROM whatsflow_messages m" in s:
                self._rows = [
                    (1032, "chatbox:abc", "user", "View plans", now_dt, "chatbox", "text", "Chatbox Visitor", "", "", 26, "Qidvent Platform AI"),
                    (1033, "chatbox:abc", "assistant", "Plans listed...", now_dt, "chatbox", "text", "Chatbox Visitor", "", "", 26, "Qidvent Platform AI"),
                ]
            elif "UPDATE whatsflow_messages" in s:
                self._rows = [("",), ("",)]
            elif "FROM whatsflow_escalations e" in s:
                self._rows = [
                    (13, "+2347014739690", "developer_inquiry", "Developer Inquiry", "Q", "Sum", "", True, now_dt, 138, "WhatsFlow Platform AI"),
                ]
            elif "UPDATE whatsflow_escalations SET resolved = TRUE" in s or "DELETE FROM whatsflow_escalations" in s:
                self._rows = [(13,), (12,)]

        def fetchall(self):
            return self._rows

        def fetchone(self):
            return self._one

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class _AdminLogConn:
        def cursor(self):
            return _AdminLogCur()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    app.dependency_overrides[auth.require_super_admin] = lambda: {"role": "super_admin", "user_id": 1}
    app.dependency_overrides[api.require_business_access] = lambda: None
    try:
        with patch("api.ensure_schema_updates"), patch("api.get_conn", return_value=_AdminLogConn()):
            r_all = client.get("/api/v1/admin/message-logs?channel=chatbox&scope=all")
            assert r_all.status_code == 200
            body_all = r_all.json()
            assert body_all["scope"] == "all"
            assert body_all["date_range"] == "today"
            assert len(body_all["workspaces"]) == 2
            assert body_all["items"][0]["workspace_name"] == "Qidvent Platform AI"

            r_dir = client.get("/api/v1/admin/message-logs?channel=whatsapp&scope=direct")
            assert r_dir.status_code == 200
            assert r_dir.json()["scope"] == "direct"

            r_del = client.post("/api/v1/admin/message-logs/delete?scope=all", json={"message_ids": [1032, 1033]})
            assert r_del.status_code == 200 and r_del.json()["deleted_count"] == 2

            r_esc = client.get("/api/v1/admin/message-logs/escalations?scope=all")
            assert r_esc.status_code == 200
            assert r_esc.json()["items"][0]["workspace_name"] == "WhatsFlow Platform AI"

            r_bulk_res = client.post(
                "/api/v1/admin/message-logs/escalations/bulk?scope=all",
                json={"action": "resolve", "all_unresolved": True},
            )
            assert r_bulk_res.status_code == 200
            assert r_bulk_res.json()["ok"] is True
            assert r_bulk_res.json()["affected_count"] == 2

            r_store_bulk_del = client.post(
                "/api/v1/businesses/39/message-logs/escalations/bulk",
                json={"action": "delete", "escalation_ids": [12, 13]},
            )
            assert r_store_bulk_del.status_code == 200
            assert r_store_bulk_del.json()["affected_count"] == 2
    finally:
        app.dependency_overrides.clear()


def test_whatsapp_ai_memory_revisions_and_revert_helpers(monkeypatch):
    import catalog_rag
    from datetime import datetime, timezone

    now_dt = datetime(2026, 12, 29, 21, 0, tzinfo=timezone.utc)
    rules_store: dict[int, dict] = {}
    revisions_store: list[dict] = []
    seq = {"rule": 0, "rev": 0}

    class _MemCur:
        def __init__(self):
            self._one = None
            self._rows = []

        def execute(self, sql, params=None):
            s = " ".join(str(sql).split())
            p = list(params or [])
            self._one = None
            self._rows = []
            if "FROM whatsflow_ai_memory_rules WHERE business_id = %s AND topic_key = %s" in s:
                for r in rules_store.values():
                    if r["business_id"] == p[0] and r["topic_key"] == p[1]:
                        self._one = (r["id"], r["instruction_text"], r["is_active"], r["title"])
                        break
            elif s.startswith("INSERT INTO whatsflow_ai_memory_rules"):
                seq["rule"] += 1
                rid = seq["rule"]
                rules_store[rid] = {
                    "id": rid,
                    "business_id": p[0],
                    "topic_key": p[1],
                    "title": p[2],
                    "instruction_text": p[3],
                    "is_active": True,
                    "source_channel": p[4],
                    "updated_by_user_id": p[5],
                    "updated_by_name": p[6],
                    "updated_by_phone": p[7],
                    "updated_at": now_dt,
                }
                self._one = (rid,)
            elif s.startswith("UPDATE whatsflow_ai_memory_rules SET title = %s"):
                rid = p[6]
                rules_store[rid].update(
                    {
                        "title": p[0],
                        "instruction_text": p[1],
                        "is_active": True,
                        "source_channel": p[2],
                        "updated_by_name": p[4],
                        "updated_by_phone": p[5],
                    }
                )
            elif s.startswith("INSERT INTO whatsflow_ai_memory_revisions"):
                seq["rev"] += 1
                vid = seq["rev"]
                revisions_store.append(
                    {
                        "id": vid,
                        "rule_id": p[0],
                        "business_id": p[1],
                        "topic_key": p[2],
                        "title": p[3],
                        "previous_memory": p[4],
                        "new_memory": p[5],
                        "action": p[6],
                        "source_channel": p[7],
                        "changed_by_name": p[9],
                        "changed_by_phone": p[10],
                        "created_at": now_dt,
                    }
                )
                self._one = (vid, now_dt)
            elif "FROM whatsflow_ai_memory_revisions WHERE rule_id = %s AND action <> 'revert'" in s:
                matches = [v for v in revisions_store if v["rule_id"] == p[0] and v["action"] != "revert"]
                if matches:
                    v = matches[-1]
                    self._one = (v["id"], v["rule_id"], v["business_id"], v["topic_key"], v["title"], v["previous_memory"], v["new_memory"])
            elif "SELECT instruction_text, COALESCE(is_active, TRUE) FROM whatsflow_ai_memory_rules WHERE id = %s" in s:
                r = rules_store.get(p[0])
                if r:
                    self._one = (r["instruction_text"], r["is_active"])
            elif s.startswith("UPDATE whatsflow_ai_memory_rules SET instruction_text = CASE"):
                rid = p[7]
                next_active, restored_text, src_chan = p[2], p[1], p[3]
                if p[0]:
                    rules_store[rid]["instruction_text"] = restored_text
                rules_store[rid]["is_active"] = next_active
                rules_store[rid]["source_channel"] = src_chan
            elif "FROM whatsflow_ai_memory_rules r" in s:
                ids = set(p[0])
                self._rows = [
                    (r["id"], r["business_id"], r["topic_key"], r["title"], r["instruction_text"], r["source_channel"], r["updated_by_name"], r["updated_at"], "WhatsFlow Platform AI")
                    for r in rules_store.values()
                    if r["business_id"] in ids and r["is_active"]
                ]

        def fetchone(self):
            return self._one

        def fetchall(self):
            return self._rows

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class _MemConn:
        def cursor(self):
            return _MemCur()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setenv("WHATSFLOW_TEST_ALLOW_MEMORY_DB", "1")
    with patch("catalog_rag.ensure_schema_updates"), patch("catalog_rag.get_conn", return_value=_MemConn()):
        r1 = catalog_rag.upsert_ai_memory_rule(
            138,
            "business_onboarding_flow",
            "Business Onboarding Flow",
            "Businesses register and connect live APIs & webhooks to sync stores.",
            source_channel="whatsapp",
            changed_by_name="Azeez Ololade Musa",
            changed_by_phone="+2348000000000",
        )
        assert r1["action"] == "create"
        assert r1["previous_memory"] == ""
        assert r1["new_memory"].startswith("Businesses register")

        r2 = catalog_rag.upsert_ai_memory_rule(
            138,
            "business_onboarding_flow",
            "Business Onboarding Flow",
            "Businesses connect live APIs & webhooks; stores without live feeds upload PDFs.",
            source_channel="whatsapp",
            changed_by_name="Azeez Ololade Musa",
        )
        assert r2["action"] == "update"
        assert r2["rule_id"] == r1["rule_id"]
        assert "Businesses register and connect live APIs & webhooks to sync stores." == r2["previous_memory"]

        prompt_txt = catalog_rag.format_ai_memory_rules_prompt([138])
        assert "PDFs" in prompt_txt

        rev_back = catalog_rag.revert_ai_memory_rule(rule_id=r1["rule_id"], changed_by_name="Azeez")
        assert rev_back["ok"] is True
        assert rev_back["is_active"] is True
        assert rev_back["restored_memory"] == "Businesses register and connect live APIs & webhooks to sync stores."
        assert rules_store[r1["rule_id"]]["instruction_text"] == rev_back["restored_memory"]
        assert len(revisions_store) == 3
        assert revisions_store[-1]["action"] == "revert"

        # Brand new rule reverted -> cleanly deactivated
        r3 = catalog_rag.upsert_ai_memory_rule(138, "brand_new_rule", "Temp", "Temporary note")
        rev_new = catalog_rag.revert_ai_memory_rule(rule_id=r3["rule_id"])
        assert rev_new["ok"] is True
        assert rev_new["is_active"] is False
        assert rules_store[r3["rule_id"]]["is_active"] is False


def test_admin_ai_memory_endpoints_and_teach_fix():
    from datetime import datetime, timezone
    import auth

    now_dt = datetime(2026, 12, 29, 21, 0, tzinfo=timezone.utc)
    # 1. Non-super-admin blocked with 403
    owner_tok = auth.create_user_token(9, "owner@store.com", "store_owner", "Store Owner")
    res_forbidden = client.get(
        "/api/v1/admin/ai-memory",
        headers={"Authorization": f"Bearer {owner_tok}"},
    )
    assert res_forbidden.status_code == 403

    class _AdminMemCur:
        def __init__(self):
            self._one = None
            self._rows = []

        def execute(self, sql, params=None):
            s = " ".join(str(sql).split())
            self._one = None
            self._rows = []
            if "FROM whatsflow_admin_settings WHERE setting_key = 'whatsapp_ai_teach_enabled'" in s:
                self._one = ({"enabled": True},)
            elif "FROM whatsflow_ai_memory_rules r" in s:
                self._rows = [
                    (5, 138, "WhatsFlow Platform AI", True, "", "onboarding", "Onboarding", "New V2", True, "whatsapp", "Azeez", "+23480", now_dt)
                ]
            elif "FROM whatsflow_ai_memory_revisions v" in s:
                self._rows = [
                    (12, 5, 138, "WhatsFlow Platform AI", "onboarding", "Onboarding", "Old V1", "New V2", "update", "whatsapp", "Azeez", "+23480", now_dt)
                ]
            elif "FROM whatsflow_businesses WHERE COALESCE(is_platform_bot, FALSE)" in s:
                self._rows = [(138, "WhatsFlow Platform AI", True, "")]
            elif "SELECT previous_memory, new_memory FROM whatsflow_ai_memory_revisions" in s:
                self._one = ("Old V1", "New V2")
            elif "DELETE FROM whatsflow_ai_memory_revisions" in s:
                self._one = (12,)
            elif "DELETE FROM whatsflow_ai_memory_rules" in s:
                self._one = (5,)

        def fetchone(self):
            return self._one

        def fetchall(self):
            return self._rows

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class _AdminMemConn:
        def cursor(self):
            return _AdminMemCur()

        def commit(self):
            return None

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    app.dependency_overrides[auth.require_super_admin] = lambda: {"role": "super_admin", "user_id": 4}
    app.dependency_overrides[auth.get_auth_actor] = lambda: {"role": "super_admin", "user_id": 4, "full_name": "Azeez Ololade Musa"}
    try:
        with patch("api.ensure_schema_updates"), \
             patch("api.get_conn", return_value=_AdminMemConn()), \
             patch("api.upsert_ai_memory_rule", return_value={"ok": True, "rule_id": 5, "revision_id": 13, "title": "Shipping", "action": "create"}) as mock_up, \
             patch("api.revert_ai_memory_rule", return_value={"ok": True, "rule_id": 5, "title": "Onboarding", "is_active": True, "restored_memory": "Old V1"}) as mock_rev, \
             patch("api.ingest_catalog_text", return_value={"chunks_stored": 1}) as mock_ing:
            r_toggle = client.patch("/api/v1/admin/settings/whatsapp-ai-teach", json={"enabled": False})
            assert r_toggle.status_code == 200 and r_toggle.json() == {"ok": True, "enabled": False}

            r_list = client.get("/api/v1/admin/ai-memory")
            assert r_list.status_code == 200
            data = r_list.json()
            assert data["whatsapp_ai_teach_enabled"] is True
            assert data["rules"][0]["title"] == "Onboarding"
            assert data["revisions"][0]["previous_memory"] == "Old V1"
            assert data["revisions"][0]["new_memory"] == "New V2"

            r_create = client.post("/api/v1/admin/ai-memory", json={"business_id": 138, "topic_title": "Shipping", "instruction": "Deliveries take 24h"})
            assert r_create.status_code == 200
            assert mock_up.called

            r_apply = client.post("/api/v1/admin/ai-memory/revisions/12/apply", json={"mode": "previous"})
            assert r_apply.status_code == 200
            assert mock_rev.call_args.kwargs["apply_memory_text"] == "Old V1"

            r_rev = client.post("/api/v1/admin/ai-memory/5/revert")
            assert r_rev.status_code == 200

            r_del_rev = client.delete("/api/v1/admin/ai-memory/revisions/12")
            assert r_del_rev.status_code == 200

            r_del_rule = client.delete("/api/v1/admin/ai-memory/5")
            assert r_del_rule.status_code == 200

            # Verify _teach_ai_from_log_entry arg order fix (raw_text is arg[1], filename is kwarg)
            r_teach = client.post(
                "/api/v1/admin/message-logs/teach",
                json={"business_id": 138, "question": "Do you support webhooks?", "better_answer": "Yes, live webhooks sync stores."},
            )
            assert r_teach.status_code == 200
            assert "Do you support webhooks?" in mock_ing.call_args.args[1]
            assert mock_ing.call_args.kwargs["source_url"] == ""
    finally:
        app.dependency_overrides.clear()


def test_global_whatsapp_teach_permission_timeout_and_bg_fallback():
    import httpx
    import sales_agent

    # 1. Transient timeout recognition includes httpx.ReadTimeout
    assert sales_agent._is_transient_ai_error(httpx.ReadTimeout("The read operation timed out")) is True

    # 2. Only super_admin/developer gets two-step memory tools and Global Mode receives platform builder guide; #CODE hidden
    captured_configs = []

    class _FakeResp:
        text = "Got it, I staged that update — reply YES or NO."

    def _fake_gen(model=None, contents=None, config=None):
        captured_configs.append((config.system_instruction, str(contents), [fn.__name__ for fn in (config.tools or [])]))
        return _FakeResp()

    with patch("sales_agent.get_chat_context", return_value=({"id": 138, "name": "WhatsFlow Platform AI"}, [], [])), \
         patch("sales_agent.save_conversation_turn", return_value="2026-12-29T21:00:00Z"), \
         patch("sales_agent.is_whatsapp_ai_teach_enabled", return_value=True), \
         patch("sales_agent._get_pending_ai_memory_draft", return_value=None), \
         patch("sales_agent.format_ai_memory_rules_prompt", return_value=""), \
         patch("sales_agent.client.models.generate_content", side_effect=_fake_gen):
        dev_hats = [
            {"business_id": 138, "name": "WhatsFlow Platform AI", "store_code": "WHATSFLOW", "role": "super_admin", "is_platform_bot": True, "is_super_admin": True, "first_name": "Azeez", "full_name": "Azeez Ololade Musa", "preferred_ai_tone": "friendly_lagos"},
            {"business_id": 51, "name": "Hayzed Venture", "store_code": "HAYZED51", "role": "owner", "is_platform_bot": False, "first_name": "Azeez", "full_name": "Azeez Ololade Musa", "branch_name": ""},
        ]
        res_dev = sales_agent.handle_global_whatsapp_message(138, "+2348072178062", "Save this flow for onboarding", dev_hats)
        assert res_dev["reply"] == "Got it, I staged that update, reply YES or NO."
        sys_dev, dev_prompt, dev_tools = captured_configs[0]
        assert "propose_ai_memory_update" in dev_tools
        assert "propose_ai_memory_revert" in dev_tools
        assert "WHATSFLOW AI COMPLETE PLATFORM GUIDE" in dev_prompt
        assert "#HAYZED51" not in sys_dev
        assert "#WHATSFLOW" not in sys_dev

        owner_hats = [
            {"business_id": 26, "name": "Qidvent Platform AI", "store_code": "QIDVENT", "role": "business_owner", "is_platform_bot": True, "is_business_owner": True, "partner_slug": "qidvent", "first_name": "Quadri", "full_name": "Quadri"},
            {"business_id": 39, "name": "Jim Marof Automobile Hub", "store_code": "JIM39", "role": "owner", "is_platform_bot": False, "first_name": "Quadri", "full_name": "Quadri"},
        ]
        sales_agent.handle_global_whatsapp_message(26, "+2349000000000", "Hello", owner_hats)
        _sys_owner, owner_prompt, owner_tools = captured_configs[1]
        assert "propose_ai_memory_update" not in owner_tools
        assert "WHATSFLOW AI COMPLETE PLATFORM GUIDE" not in owner_prompt

    # 3. Webhook background exception does NOT save temporary delay string into conversation history
    import api as api_mod
    with patch("api.handle_whatsapp_message", side_effect=RuntimeError("boom")), \
         patch("api.send_whatsapp_cloud_reply") as mock_send, \
         patch("api.save_conversation_turn") as mock_save, \
         patch("api.time.sleep"):
        api_mod._process_meta_webhook_message(
            138,
            "1555260094339049",
            {"from": "2348072178062", "type": "text", "text": {"body": "Hello"}},
        )
        assert mock_send.called
        assert not mock_save.called


def test_public_login_support_submission_and_admin_help_visibility():
    from fastapi.testclient import TestClient
    import api as api_mod
    from api import app

    client = TestClient(app)

    # 1. Invalid email fails cleanly with 400
    bad = client.post(
        "/api/v1/public/support",
        json={
            "name": "Ada Visitor",
            "email": "not-an-email",
            "topic": "login_help",
            "message": "Unable to sign into my store account",
        },
    )
    assert bad.status_code == 400

    # 2. Valid public support submission stores contact fields & notifies admins
    executed_sql = []

    class _SuppCursor:
        def __init__(self):
            self._rows = []

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            s = str(sql)
            executed_sql.append((s, params))
            if "FROM whatsflow_businesses" in s:
                self._rows = [(138, "2348072178062", "2348072178062")]
            elif "INSERT INTO whatsflow_setup_requests" in s:
                self._rows = [(701, None)]
            else:
                self._rows = []

        def fetchone(self):
            return self._rows[0] if self._rows else None

    class _SuppConn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return _SuppCursor()

    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn", return_value=_SuppConn()), \
         patch("api._notify_admins") as mock_notify, \
         patch("api.auth.check_public_widget_rate_limit"):
        ok = client.post(
            "/api/v1/public/support",
            json={
                "name": "Ada Visitor",
                "email": "ada@example.com",
                "phone": "+2348011112222",
                "topic": "signup_help",
                "message": "Didn't receive confirmation email after registering.",
            },
        )
    assert ok.status_code == 200
    body = ok.json()
    assert body["ok"] is True
    assert body["id"] == 701
    assert mock_notify.called
    insert_calls = [p for s, p in executed_sql if "INSERT INTO whatsflow_setup_requests" in s]
    assert insert_calls and "ada@example.com" in insert_calls[0]

    # 3. list_admin_help_requests surfaces contact_name/contact_email cleanly when requester_user_id == 0
    class _HelpAdminCursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            pass

        def fetchall(self):
            return [
                (
                    701,
                    138,
                    "WhatsFlow Platform AI",
                    "WHATSFLOW",
                    0,
                    "ada@example.com",
                    "Ada Visitor",
                    "signup_help",
                    "Didn't receive confirmation email after registering.",
                    False,
                    "open",
                    "",
                    None,
                    None,
                    "",
                    True,
                    None,
                    "+2348011112222",
                    "login_support",
                )
            ]

    class _HelpAdminConn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return _HelpAdminCursor()

    app.dependency_overrides[api_mod.auth.require_super_admin] = lambda: {"user_id": 1, "role": "super_admin"}
    try:
        with patch("api.ensure_schema_updates"), \
             patch("api.get_conn", return_value=_HelpAdminConn()):
            res_help = client.get("/api/v1/admin/help-requests")
        assert res_help.status_code == 200
        rows = res_help.json()
        assert rows[0]["requester_email"] == "ada@example.com"
        assert rows[0]["requester_name"] == "Ada Visitor"
        assert rows[0]["source_channel"] == "login_support"
    finally:
        app.dependency_overrides.clear()


def test_saas_plans_catalog_normalization_and_sql_migration():
    from db import (
        WHATSFLOW_SAAS_FEATURE_CATALOG,
        DEFAULT_WHATSFLOW_SAAS_PLANS,
        normalize_saas_plans_config,
        resolve_effective_features_from_plan,
        _run_schema_ddl,
    )

    # 1. Verify all 27 features across 8 distinct categories
    assert len(WHATSFLOW_SAAS_FEATURE_CATALOG) == 27
    keys = [item["key"] for item in WHATSFLOW_SAAS_FEATURE_CATALOG]
    assert len(set(keys)) == 27
    categories = {item["category"] for item in WHATSFLOW_SAAS_FEATURE_CATALOG}
    assert categories == {
        "tab_inbox",
        "tab_chatbox",
        "tab_orders",
        "tab_catalog",
        "tab_staff",
        "tab_logs",
        "tab_settings",
        "tab_business_portal",
    }

    # 2. Scale (tier_3) enables all 26 features by default; Core & Pro gate selectively
    assert set(DEFAULT_WHATSFLOW_SAAS_PLANS.keys()) == {"tier_1", "tier_2", "tier_3"}
    assert all(DEFAULT_WHATSFLOW_SAAS_PLANS["tier_3"]["features"].values())
    assert DEFAULT_WHATSFLOW_SAAS_PLANS["tier_1"]["features"]["feature_whatsapp_ai"] is True
    assert DEFAULT_WHATSFLOW_SAAS_PLANS["tier_1"]["features"]["feature_live_api_plug"] is False
    assert DEFAULT_WHATSFLOW_SAAS_PLANS["tier_2"]["features"]["feature_web_chatbox"] is True
    assert DEFAULT_WHATSFLOW_SAAS_PLANS["tier_2"]["features"]["feature_business_vault"] is False

    # 3. Partial edits preserve defaults cleanly & per-business overrides apply on top
    cfg = normalize_saas_plans_config(
        {
            "plans": {
                "tier_1": {
                    "name": "Starter Plan",
                    "price_ngn": 20000,
                    "features": {"feature_web_chatbox": True},
                }
            }
        }
    )
    assert cfg["plans"]["tier_1"]["name"] == "Starter Plan"
    assert cfg["plans"]["tier_1"]["price_ngn"] == 20000
    assert cfg["plans"]["tier_1"]["features"]["feature_web_chatbox"] is True
    assert cfg["plans"]["tier_1"]["features"]["feature_whatsapp_ai"] is True

    pk, pname, feats = resolve_effective_features_from_plan(
        cfg, "tier_1", {"feature_live_api_plug": True, "feature_whatsapp_ai": False}
    )
    assert pk == "tier_1"
    assert pname == "Starter Plan"
    assert feats["feature_live_api_plug"] is True
    assert feats["feature_whatsapp_ai"] is False

    # 4. Schema migration backfills existing empty-plan businesses generically to tier_3 (never hardcoding any brand name)
    from unittest.mock import MagicMock

    executed = []
    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_conn.cursor.return_value.__enter__.return_value = mock_cur
    mock_cur.execute.side_effect = lambda sql, params=None: executed.append(str(sql))
    mock_cur.fetchone.return_value = (1,)
    _run_schema_ddl(mock_conn)
    backfill_sql = [s for s in executed if "UPDATE whatsflow_partner_platforms" in s and "subscription_plan" in s]
    assert backfill_sql
    assert "'tier_3'" in backfill_sql[0]
    assert "COALESCE(subscription_plan, '') = ''" in backfill_sql[0]
    assert "qidvent" not in backfill_sql[0].lower()


def test_saas_plans_public_and_super_admin_endpoints_and_partner_plan_assignment():
    import api as api_mod
    import auth
    from db import DEFAULT_WHATSFLOW_SAAS_PLANS
    from unittest.mock import MagicMock
    import copy

    stored_cfg = {"plans": copy.deepcopy(DEFAULT_WHATSFLOW_SAAS_PLANS)}

    class _PlanCur:
        def __init__(self):
            self._last_sql = ""
            self._last_params = None

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            self._last_sql = str(sql)
            self._last_params = params
            if "INSERT INTO whatsflow_admin_settings" in self._last_sql and params:
                raw_j = params[0] if len(params) == 1 else params[-1]
                stored_cfg["plans"] = json.loads(raw_j)["plans"]

        def fetchone(self):
            if "setting_key = 'whatsflow_saas_plans'" in self._last_sql:
                return (stored_cfg,)
            if "UPDATE whatsflow_partner_platforms" in self._last_sql:
                return ("acme", "Acme Stores", self._last_params[0], json.loads(self._last_params[1] or "{}"))
            return None

    class _PlanConn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return _PlanCur()

    with patch("api.ensure_schema_updates"), patch("api.get_conn", return_value=_PlanConn()):
        pub = client.get("/api/v1/public/saas-plans")
        assert pub.status_code == 200
        pub_json = pub.json()
        assert pub_json["plan_order"] == ["tier_1", "tier_2", "tier_3"]
        assert len(pub_json["feature_catalog"]) == 27
        assert pub_json["plans"]["tier_1"]["name"] == "WhatsFlow Core"

        owner_tok = auth.create_user_token(55, "owner@acme.com", "store_owner", "Owner")
        denied = client.put(
            "/api/v1/admin/saas-plans",
            json={"plans": {"tier_1": {"price_ngn": 25000}}},
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert denied.status_code == 403

        admin_tok = auth.create_user_token(1, "admin@whatsflow.ai", "super_admin", "Admin")
        upd = client.put(
            "/api/v1/admin/saas-plans",
            json={
                "plans": {
                    "tier_1": {
                        "name": "WhatsFlow Essential",
                        "price_ngn": 25000,
                        "features": {"feature_web_chatbox": True},
                    }
                }
            },
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert upd.status_code == 200
        u_json = upd.json()
        assert u_json["plans"]["tier_1"]["name"] == "WhatsFlow Essential"
        assert u_json["plans"]["tier_1"]["price_ngn"] == 25000
        assert u_json["plans"]["tier_1"]["features"]["feature_web_chatbox"] is True

        assign = client.patch(
            "/api/v1/admin/partners/acme/plan",
            json={"subscription_plan": "tier_1", "feature_overrides": {"feature_business_vault": True}},
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert assign.status_code == 200
        a_json = assign.json()
        assert a_json["subscription_plan"] == "tier_1"
        assert a_json["subscription_plan_name"] == "WhatsFlow Essential"
        assert a_json["enabled_features"]["feature_business_vault"] is True
        assert a_json["enabled_features"]["feature_live_api_plug"] is False

        rst = client.post(
            "/api/v1/admin/saas-plans/reset",
            headers={"Authorization": f"Bearer {admin_tok}"},
        )
        assert rst.status_code == 200
        assert rst.json()["plans"]["tier_1"]["name"] == "WhatsFlow Core"
        assert rst.json()["plans"]["tier_1"]["features"]["feature_web_chatbox"] is False


def test_saas_plan_feature_enforcement_and_unchanged_branding_save():
    import auth
    from db import DEFAULT_WHATSFLOW_SAAS_PLANS

    plans_cfg_json = {"plans": DEFAULT_WHATSFLOW_SAAS_PLANS}

    # 1. Partner Business on WhatsFlow Core (tier_1) blocks SSO, Co-Owners, Sync, Logo (403)
    class _CorePartnerCur:
        def __init__(self):
            self._sql = ""

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            self._sql = str(sql)

        def fetchone(self):
            if "FROM whatsflow_partner_platforms p" in self._sql:
                # Matches _require_partner_owner_access 19-col query with trailing saas_plans_cfg
                return (
                    10, "acme", "Acme Corp", "https://acme.com", "https://acme.com/sync", "",
                    "sec_acme", 90, "+2348000000000", "active", 77, False, True, "", False, "",
                    "tier_1", {}, plans_cfg_json,
                )
            if "FROM whatsflow_partner_platforms" in self._sql:
                # Matches _resolve_partner_config 16-col query with trailing saas_plans_cfg
                return (
                    10, "acme", "Acme Corp", "https://acme.com", "https://acme.com/sync", "",
                    "sec_acme", 90, "+2348000000000", "active", None, True, "",
                    "tier_1", {}, plans_cfg_json,
                )
            return None

    class _CorePartnerConn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return _CorePartnerCur()

    owner_tok = auth.create_user_token(77, "boss@acme.com", "business_owner", "Acme Boss")
    with patch("api.ensure_schema_updates"), patch("api.get_conn", return_value=_CorePartnerConn()):
        sso_res = client.post("/api/v1/partners/acme/sso", json={"token": "header_payload.signature_123456"})
        assert sso_res.status_code == 403
        assert "upgrade" in sso_res.json()["detail"].lower()

        co_res = client.post(
            "/api/v1/business-portal/businesses/acme/co-owners",
            json={"email": "partner@acme.com", "full_name": "Partner"},
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert co_res.status_code == 403

        sync_res = client.post(
            "/api/v1/business-portal/businesses/acme/sync",
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert sync_res.status_code == 403

        logo_res = client.post(
            "/api/v1/business-portal/businesses/acme/logo",
            files={"file": ("logo.png", b"\x89PNG\r\n\x1a\n1234", "image/png")},
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert logo_res.status_code == 403

    # 2. Automation Settings: Core (tier_1) blocks enabling Owner Digest or changing Brand Color (403),
    #    but allows saving non-gated/disabled values when Brand Color is unchanged (200).
    class _CoreStoreAutoCur:
        def __init__(self):
            self._sql = ""
            self._params = None

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            self._sql = str(sql)
            self._params = params

        def fetchone(self):
            if "SELECT COALESCE(b.partner_slug" in self._sql:
                return ("acme", "tier_1", {})
            if "FROM whatsflow_businesses b" in self._sql and "WHERE b.id = %s" in self._sql:
                return (77, False, "active", True, "growth", True, "store-91", "acme", True, "Acme Corp", "owner")
            if "setting_key = 'whatsflow_saas_plans'" in self._sql:
                return (plans_cfg_json,)
            if "SELECT COALESCE(widget_brand_color" in self._sql:
                return ("#059669",)
            if "UPDATE whatsflow_businesses" in self._sql:
                return (False, "daily", False, 0, "#059669")
            return None

    class _CoreStoreAutoConn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return _CoreStoreAutoCur()

    store_tok = auth.create_user_token(77, "boss@acme.com", "store_owner", "Acme Boss")
    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn", return_value=_CoreStoreAutoConn()):
        digest_403 = client.put(
            "/api/v1/businesses/91/automation-settings",
            json={"digest_enabled": True},
            headers={"Authorization": f"Bearer {store_tok}"},
        )
        assert digest_403.status_code == 403

        color_403 = client.put(
            "/api/v1/businesses/91/automation-settings",
            json={"digest_enabled": False, "widget_brand_color": "#ff0000"},
            headers={"Authorization": f"Bearer {store_tok}"},
        )
        assert color_403.status_code == 403

        same_color_ok = client.put(
            "/api/v1/businesses/91/automation-settings",
            json={
                "digest_enabled": False,
                "digest_frequency": "daily",
                "demand_tracker_enabled": False,
                "auto_remind_hours": 0,
                "widget_brand_color": "#059669",
            },
            headers={"Authorization": f"Bearer {store_tok}"},
        )
        assert same_color_ok.status_code == 200
        assert same_color_ok.json()["ok"] is True


def test_widget_js_emits_starter_suggestions_for_platform_and_standalone_widgets():
    res = client.get("/embed/widget.js")
    assert res.status_code == 200
    js = res.text
    # Starter pills no longer blocked by hasStores() on first load
    assert "if (!activeTabSending && list.length === 1) {" in js
    assert "else if (cfg.is_platform_bot && !cfg.partner_slug)" in js
    assert "'Compare ' + brandWord + ' plans'" in js
    assert "'What products or services do you offer?'" in js
    assert "starters.slice(0, 3).forEach" in js


def test_platform_bot_business_discovery_respects_permissions_and_isolation():
    import sales_agent
    from unittest.mock import MagicMock

    class _DiscCur:
        def __init__(self):
            self._sql = ""

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            self._sql = str(sql)

        def fetchall(self):
            if "FROM whatsflow_partner_platforms p" in self._sql:
                return [
                    (
                        "openco",
                        "OpenCo Commerce",
                        "POS & multi-branch software by Founder Ada.",
                        "",
                        "+2348011112222",
                        201,
                        "Founder Ada",
                        "help@openco.com",
                        "Dev Team",
                        "+2348011112222",
                        "",
                        "",
                        "share_public_stores,share_support_contact,share_pricing_plans,share_owner_name",
                    ),
                    (
                        "privateco",
                        "PrivateCo SaaS",
                        "Owned by Secret Owner John.",
                        "",
                        "+2348099998888",
                        202,
                        "Secret Owner John",
                        "ceo@privateco.com",
                        "Dev Team",
                        "+2348099998888",
                        "",
                        "",
                        "share_pricing_plans",  # share_public_stores, share_owner_name, share_support_contact disabled
                    ),
                ]
            if "FROM whatsflow_businesses b" in self._sql:
                return [
                    (301, "Open Shop", "OPENSHOP1", True, True, "retail", "Sells phones", "+2348011112222", "OpenCo Commerce", "share_public_stores,share_support_contact"),
                    (302, "Hidden Under PrivateCo", "PRIVSHOP2", True, True, "retail", "Sells laptops", "", "PrivateCo SaaS", "share_pricing_plans"),
                ]
            return []

    class _DiscConn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return _DiscCur()

    with patch("sales_agent.get_conn", return_value=_DiscConn()):
        tools = sales_agent._build_platform_store_tools("", include_public_store_lookup=True)
        lookup_fn = next(t for t in tools if t.__name__ == "lookup_registered_business")
        out = lookup_fn("")
        assert out["ok"] is True
        by_name = {b["business_name"]: b for b in out["matched_businesses"]}
        assert by_name["OpenCo Commerce"]["allows_public_stores"] is True
        assert by_name["OpenCo Commerce"]["public_stores_under_business"] == ["Open Shop"]
        assert by_name["OpenCo Commerce"]["public_whatsapp"] == "+2348011112222"

        assert by_name["PrivateCo SaaS"]["allows_public_stores"] is False
        assert by_name["PrivateCo SaaS"]["public_stores_under_business"] == []
        assert "public_whatsapp" not in by_name["PrivateCo SaaS"]
        assert "Secret Owner John" not in by_name["PrivateCo SaaS"]["overview"]

        cross_pub = sales_agent._query_public_partner_stores("")
        assert [s["store_name"] for s in cross_pub["public_stores"]] == ["Open Shop"]

    # Verify prompt isolation: pure WhatsFlow vs Partner Business widget
    captured_systems: list[str] = []
    captured_contents: list[str] = []

    class _MockAiResp:
        text = "Here are the plans.\n[SUGGESTIONS: Compare WhatsFlow plans | How do I get started?]"
        candidates = []

    class _WidgetBizCur:
        def __init__(self, row):
            self._row = row

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            pass

        def fetchone(self):
            return self._row

        def fetchall(self):
            return []

    class _WidgetBizConn:
        def __init__(self, row):
            self._row = row

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return _WidgetBizCur(self._row)

    def _capture_gen(*args, **kwargs):
        cfg = kwargs.get("config")
        captured_systems.append(str(getattr(cfg, "system_instruction", "")))
        captured_contents.append(str(kwargs.get("contents", "")))
        return _MockAiResp()

    pure_row = (
        1, "WhatsFlow Platform AI", "software_saas", "Welcome!", "formal", "", "Lina",
        "Official WhatsFlow platform.", "", "", "", "", "Founder", True, "WHATSFLOW",
        "x_api_key", "", "", "", "", "Dev Name", "sup@wf.ai", True, "", "WhatsFlow",
    )
    partner_row = (
        50, "Kedav Platform AI", "software_saas", "Welcome to Kedav!", "formal", "", "Zara",
        "Official Kedav app.", "", "", "", "", "Kedav Founder", True, "KEDAV",
        "x_api_key", "", "", "", "kedav", "Dev Name", "sup@kedav.com", True, "", "Kedav",
    )
    with patch("sales_agent.search_business_catalog", return_value=[]), \
         patch.object(sales_agent.client.models, "generate_content", side_effect=_capture_gen):
        with patch("sales_agent.get_conn", return_value=_WidgetBizConn(pure_row)):
            sales_agent.handle_widget_chat(1, "What are your pricing plans?")
        with patch("sales_agent.get_conn", return_value=_WidgetBizConn(partner_row)):
            sales_agent.handle_widget_chat(50, "What are your pricing plans?")

    assert "BRAND & PLAN SEPARATION RULE (WhatsFlow Platform AI)" in captured_systems[0]
    assert "LIVE WHATSFLOW SAAS SUBSCRIPTION PLANS" in captured_contents[0]
    assert "BUSINESS ISOLATION RULE (Kedav Only)" in captured_systems[1]
    assert "NEVER mention WhatsFlow SaaS pricing" in captured_systems[1]
    assert "LIVE WHATSFLOW SAAS SUBSCRIPTION PLANS" not in captured_contents[1]
    assert "WHATSFLOW AI COMPLETE PLATFORM GUIDE" not in captured_contents[1]


def test_admin_overview_and_platform_bot_settings_save_avoid_deadlock_and_preserve_fields():
    import api

    app_client = TestClient(api.app)
    super_tok = api.auth.create_user_token(
        user_id=4,
        email="admin@whatsflow.test",
        role="super_admin",
        full_name="Azeez Ololade Musa",
    )

    plat_38_row = (
        138, "WhatsFlow Platform AI", "software_saas", "phone_id_1", "Welcome to WhatsFlow AI",
        "formal", "+2348072178062", "bank_transfer", None, None, "Zara",
        "Multi-tenant platform summary", "serious_buyer,urgent_or_complaint,human_requested",
        0, "", "", None, "", None, None, "Azeez Ololade Musa", "WHATSFLOW",
        "enterprise", True, "active", True, None, 50000, "+2349031610338",
        "x_api_key", "", "", None, "wf_plat1", "", "Azeez Ololade Musa",
        "ololadeazeez.m@gmail.com", True,
    )

    class _OverviewCur:
        def __init__(self):
            self._sql = ""

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            self._sql = str(sql)

        def fetchone(self):
            s = self._sql.lower()
            if "count(*) filter" in s:
                return (3, 3, 0, 1, 20)
            if "whatsflow_admin_settings" in s:
                return None
            if "from whatsflow_businesses" in s and "developer_name" in s:
                return ("Azeez Ololade Musa", "ololadeazeez.m@gmail.com", True)
            return None

        def fetchall(self):
            s = self._sql.lower()
            if "where coalesce(is_platform_bot, false) = true" in s:
                return [plat_38_row]
            return []

    class _OverviewConn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return _OverviewCur()

    with patch("auth.fetch_live_user_auth_state", return_value=None), \
         patch("api.get_conn", return_value=_OverviewConn()), \
         patch("api.ensure_schema_updates"):
        ov_res = app_client.get(
            "/api/v1/admin/overview",
            headers={"Authorization": f"Bearer {super_tok}"},
        )
    assert ov_res.status_code == 200
    ov_bot = ov_res.json()["platform_bot"]
    assert ov_bot["assistant_name"] == "Zara"
    assert ov_bot["support_email"] == "ololadeazeez.m@gmail.com"
    assert ov_bot["developer_name"] == "Azeez Ololade Musa"
    assert ov_bot["partner_name"] is None

    # Verify update_business_settings clears cached_catalog_json inside the same UPDATE,
    # invokes invalidate_store_catalog_cache(..., clear_db=False) AFTER commit, and returns developer fields
    call_order: list[str] = []
    updated_35_row = plat_38_row[:35]

    class _SaveCur:
        def __init__(self):
            self._mode = ""

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            s = str(sql)
            if "SELECT b.owner_user_id" in s:
                self._mode = "ctx"
            elif "SELECT COALESCE(b.partner_slug" in s:
                self._mode = "feat"
            elif "SET name = COALESCE" in s:
                assert "cached_catalog_json = ''" in s
                assert "cached_catalog_synced_at = NULL" in s
                self._mode = "main_upd"
            elif "SET developer_name = COALESCE" in s:
                self._mode = "dev_upd"
            else:
                self._mode = ""

        def fetchone(self):
            if self._mode == "ctx":
                return (None, True, "active", True, "enterprise", False, "", "", False, "", "")
            if self._mode == "feat":
                return ("", "", {})
            if self._mode == "main_upd":
                return updated_35_row
            if self._mode == "dev_upd":
                return ("Azeez Musa", "team@whatsflow.ai", False)
            return None

        def fetchall(self):
            return []

    class _SaveConn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            call_order.append("conn_exit")
            return False

        def cursor(self):
            return _SaveCur()

    def _track_invalidate(biz_id, *, clear_db=True):
        call_order.append(f"invalidate:{biz_id}:{clear_db}")

    with patch("auth.fetch_live_user_auth_state", return_value=None), \
         patch("api.get_conn", return_value=_SaveConn()), \
         patch("api.ensure_schema_updates"), \
         patch("api.invalidate_store_catalog_cache", side_effect=_track_invalidate):
        save_res = app_client.patch(
            "/api/v1/businesses/138/settings",
            headers={"Authorization": f"Bearer {super_tok}"},
            json={
                "name": "WhatsFlow Platform AI",
                "assistant_name": "Zara",
                "industry": "software_saas",
                "ai_tone": "formal",
                "welcome_message": "Welcome to WhatsFlow AI",
                "escalation_phone": "+2348072178062",
                "whatsapp_phone_id": None,
                "whatsapp_display_number": "+2349031610338",
                "payment_mode": "bank_transfer",
                "owner_name": "Azeez Ololade Musa",
                "business_summary": "Multi-tenant platform summary",
                "developer_name": "Azeez Musa",
                "support_email": "team@whatsflow.ai",
                "share_developer_in_ai": False,
            },
        )
    assert save_res.status_code == 200
    body = save_res.json()
    assert body["assistant_name"] == "Zara"
    assert body["developer_name"] == "Azeez Musa"
    assert body["support_email"] == "team@whatsflow.ai"
    assert body["share_developer_in_ai"] is False
    # Must commit main UPDATE transaction BEFORE calling invalidate_store_catalog_cache(..., clear_db=False)
    assert "invalidate:138:False" in call_order
    assert call_order.index("invalidate:138:False") > call_order.index("conn_exit")


def test_widget_js_implements_live_online_offline_status_detection():
    res = client.get("/embed/widget.js")
    assert res.status_code == 200
    js = res.text
    assert 'id="wf-sub-dot"' in js
    assert 'id="wf-btn-dot"' in js
    assert "function isWidgetOnline()" in js
    assert "function syncOnlineStatus()" in js
    assert "function probeConnectivity(force)" in js
    assert "base + '/health'" in js
    assert "subEl.textContent = 'Offline'" in js
    assert "window.addEventListener('offline', onWinOffline)" in js
    assert "window.addEventListener('online', onWinOnline)" in js
    assert "window.removeEventListener('offline', onWinOffline)" in js
    assert "window.removeEventListener('online', onWinOnline)" in js
    assert "You appear to be offline. Please check your internet connection and try again." in js
    assert "var PREF_STORAGE_KEY = 'wf_widget_prefs_v1';" in js

    health_res = client.get("/health")
    assert health_res.status_code == 200
    assert health_res.json() == {"status": "ok"}


def test_widget_sound_settings_modal_dark_mode_and_permissions():
    import api
    import db
    import sales_agent as sa

    # 1. Reply sound is ON by default for everybody across SaaS plans, Super Admin, and Business Customer role
    plans_cfg = db.normalize_saas_plans_config({})
    for pk in ("tier_1", "tier_2", "tier_3"):
        assert plans_cfg["plans"][pk]["features"]["feature_chatbox_reply_sound"] is True
    assert any(i["key"] == "feature_chatbox_reply_sound" and i["category"] == "tab_chatbox" for i in db.WHATSFLOW_SAAS_FEATURE_CATALOG)
    assert any(i["key"] == "chatbox_reply_sound" for i in db.BUSINESS_PERMISSION_CATALOG)
    assert "chatbox_reply_sound" in db.BUSINESS_DEFAULT_ROLE_PERMISSIONS["customer"]
    sa_sound_item = next(i for i in api.SUPER_ADMIN_PERMISSION_CATALOG if i["key"] == "enable_platform_chatbox_sound")
    assert sa_sound_item["default"] is True

    # Non-disclosure UI permission does not pollute LLM hidden_rules even when turned off
    with patch("sales_agent.get_conn") as mock_sa_conn:
        mock_sa_cur = mock_sa_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_sa_cur.fetchone.return_value = ("share_owner_name,share_pricing_plans", "formal")
        mock_sa_cur.fetchall.return_value = []
        pol_off = sa._load_platform_bot_policy(26, "customer")
    assert all(h["key"] != "chatbox_reply_sound" for h in pol_off["hidden_rules"])

    # 2. Widget config sets reply_sound_enabled=True by default and isolates help_contact per workspace
    class _CfgCur:
        def __init__(self, *, is_platform: bool, sa_sound: bool = True, feat_sound: bool = True):
            self.is_platform = is_platform
            self.sa_sound = sa_sound
            self.feat_sound = feat_sound
            self._sql = ""
            self._params = ()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            self._sql = str(sql).lower()
            self._params = params or ()

        def fetchone(self):
            s = self._sql
            if "from whatsflow_businesses" in s and "is_platform_bot" in s and "partner_slug" in s and "order by" in s and "assistant_name" in s:
                if self.is_platform:
                    return (138, "Zara", "WhatsFlow Platform AI", "+2349031610338", "WHATSFLOW", "")
                return (26, "Lina", "Kedaf Platform AI", "+2348011122233", "KEDAF", "kedaf")
            if "select coalesce(logo_url" in s:
                return ("", "", "WhatsFlow Platform AI" if self.is_platform else "Kedaf Platform AI", "wf_k1", "#064e3b")
            if "from whatsflow_admin_settings" in s and "setting_key = %s" in s:
                if self._params and self._params[0] == "super_admin_perms:default":
                    return ({"enable_platform_chatbox_sound": self.sa_sound},)
                return None
            if "from whatsflow_partner_platforms p" in s and "left join whatsflow_users u" in s:
                return ("Kedaf", "+2348099988877", "+2348011122233", "+2348099988877", "", "boss@kedaf.com")
            if "select coalesce(escalation_phone" in s and "from whatsflow_businesses" in s:
                return ("+2348072178062", "+2349031610338", "admin@whatsflow.test")
            if "subscription_plan" in s:
                return ("tier_1", {"feature_chatbox_reply_sound": self.feat_sound})
            return None

        def fetchall(self):
            return []

    class _CfgConn:
        def __init__(self, cur):
            self._cur = cur

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return self._cur

    # 2a. Pure WhatsFlow platform bot -> sound ON by default, Contact Help targets Super Admin
    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn", side_effect=lambda: _CfgConn(_CfgCur(is_platform=True, sa_sound=True))):
        plat_cfg = client.get("/api/v1/widget/config")
    assert plat_cfg.status_code == 200
    assert plat_cfg.json()["reply_sound_enabled"] is True
    assert plat_cfg.json()["help_contact"]["scope"] == "platform"
    assert plat_cfg.json()["help_contact"]["brand_label"] == "WhatsFlow"
    assert plat_cfg.json()["help_contact"]["whatsapp_number"] == "2348072178062"
    assert plat_cfg.json()["help_contact"]["support_email"] == "admin@whatsflow.test"

    # 2b. Super Admin disables Platform Chatbox Reply Sound -> reply_sound_enabled=False
    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn", side_effect=lambda: _CfgConn(_CfgCur(is_platform=True, sa_sound=False))):
        plat_muted_cfg = client.get("/api/v1/widget/config")
    assert plat_muted_cfg.status_code == 200
    assert plat_muted_cfg.json()["reply_sound_enabled"] is False

    # 2c. Partner Business bot -> Contact Help targets THAT Business Admin, and customer role / plan gating toggles sound off
    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn", side_effect=lambda: _CfgConn(_CfgCur(is_platform=False, feat_sound=True))), \
         patch("api._load_platform_bot_policy", return_value={"allowed_perms": {"share_support_contact", "chatbox_reply_sound"}, "hidden_rules": [], "ai_tone": "formal"}):
        biz_cfg = client.get("/api/v1/widget/config")
    assert biz_cfg.status_code == 200
    assert biz_cfg.json()["reply_sound_enabled"] is True
    assert biz_cfg.json()["help_contact"]["scope"] == "business"
    assert biz_cfg.json()["help_contact"]["brand_label"] == "Kedaf"
    assert biz_cfg.json()["help_contact"]["whatsapp_number"] == "2348011122233"
    assert biz_cfg.json()["help_contact"]["support_email"] == "boss@kedaf.com"

    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn", side_effect=lambda: _CfgConn(_CfgCur(is_platform=False, feat_sound=False))):
        biz_off_cfg = client.get("/api/v1/widget/config")
    assert biz_off_cfg.status_code == 200
    assert biz_off_cfg.json()["reply_sound_enabled"] is False

    # 3. /embed/widget.js includes Settings modal, Sound switch, Dark Mode CSS, browser persistence & Help routing
    js = client.get("/embed/widget.js").text
    assert 'id="wf-settings"' in js
    assert "ov.id = 'wf-settings-modal';" in js
    assert "Do you want to start a new chat?" in js
    assert "function setWidgetView(nextView)" in js
    assert "function openNewChatConfirm()" in js
    assert "function playReplyChime(forcePreview, overridePreset)" in js
    assert "Message Sound" in js
    assert "Dark Mode" in js
    assert "'Contact ' + hc.brand + ' Help'" in js
    assert "#wf-box.wf-dark" in js
    assert "wf_widget_prefs_v1" in js


def test_whatsapp_ai_teach_two_step_confirmation_and_question_guard():
    import time
    import sales_agent

    pending_store: dict[str, dict] = {}

    def _fake_get_draft(phone):
        d = pending_store.get(sales_agent._pending_memory_setting_key(phone))
        if not d or d.get("expires_at", 0) < time.time():
            return None
        return d

    def _fake_set_draft(phone, draft):
        pending_store[sales_agent._pending_memory_setting_key(phone)] = {**draft, "expires_at": time.time() + 900}

    def _fake_clear_draft(phone):
        pending_store.pop(sales_agent._pending_memory_setting_key(phone), None)

    class _MemCur:
        def __init__(self):
            self._sql = ""

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            self._sql = str(sql).lower()

        def fetchone(self):
            if "from whatsflow_businesses" in self._sql and "is_platform_bot = true" in self._sql:
                return (138, "WhatsFlow Platform AI")
            if "from whatsflow_ai_memory_rules" in self._sql:
                return ("Old rule about WhatsApp only.", "WhatsFlow Channels")
            if "from whatsflow_ai_memory_revisions" in self._sql:
                return (12, 5, 138, "whatsflow_channels", "WhatsFlow Channels", "Old V1", "New V2", "WhatsFlow Platform AI")
            return None

    class _MemConn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return _MemCur()

    dev_hats = [
        {"business_id": 138, "name": "WhatsFlow Platform AI", "store_code": "WHATSFLOW", "role": "super_admin", "is_platform_bot": True, "is_super_admin": True, "first_name": "Azeez", "full_name": "Azeez Ololade Musa", "preferred_ai_tone": "friendly_lagos"},
    ]

    with patch("sales_agent.get_conn", return_value=_MemConn()), \
         patch("sales_agent.is_whatsapp_ai_teach_enabled", return_value=True), \
         patch("sales_agent._get_pending_ai_memory_draft", side_effect=_fake_get_draft), \
         patch("sales_agent._set_pending_ai_memory_draft", side_effect=_fake_set_draft), \
         patch("sales_agent._clear_pending_ai_memory_draft", side_effect=_fake_clear_draft), \
         patch("sales_agent.upsert_ai_memory_rule") as mock_upsert, \
         patch("sales_agent.revert_ai_memory_rule") as mock_revert:

        # 1. Skeptical voice-note question MUST NOT stage or save memory
        tools_q = sales_agent._build_super_admin_memory_tools(
            138,
            customer_phone="+2348072178062",
            actor_name="Azeez Ololade Musa",
            current_user_text="[Voice Note]: So all you know about WhatsFlow is WhatsApp only. Is that what you have in your brain?",
        )
        propose_q = next(f for f in tools_q if f.__name__ == "propose_ai_memory_update")
        res_q = propose_q("WhatsFlow Channels", "WhatsFlow works only on WhatsApp", "platform")
        assert res_q["ok"] is False
        assert res_q["reason"] == "question_not_command"
        assert pending_store == {}
        assert not mock_upsert.called

        # 2. Explicit instruction ONLY stages draft & returns Previous vs New without calling upsert_ai_memory_rule
        tools_cmd = sales_agent._build_super_admin_memory_tools(
            138,
            customer_phone="+2348072178062",
            actor_name="Azeez Ololade Musa",
            current_user_text="[Voice Note]: Remember this rule: WhatsFlow works on both WhatsApp and Web Chatbox.",
        )
        propose_cmd = next(f for f in tools_cmd if f.__name__ == "propose_ai_memory_update")
        res_stage = propose_cmd("WhatsFlow Channels", "WhatsFlow works on both WhatsApp and Web Chatbox.", "platform")
        assert res_stage["ok"] is True
        assert res_stage["status"] == "confirmation_required"
        assert res_stage["previous_memory"] == "Old rule about WhatsApp only."
        assert res_stage["proposed_new_memory"] == "WhatsFlow works on both WhatsApp and Web Chatbox."
        assert not mock_upsert.called

        # 3. Replying NO discards draft and keeps memory untouched
        with patch("sales_agent.get_chat_context", return_value=({"id": 138, "name": "WhatsFlow Platform AI"}, [], [])), \
             patch("sales_agent.save_conversation_turn", return_value="2026-12-31T08:00:00Z"):
            res_no = sales_agent.handle_global_whatsapp_message(138, "+2348072178062", "[Voice Note]: No cancel", dev_hats)
        assert "Cancelled" in res_no["reply"]
        assert pending_store == {}
        assert not mock_upsert.called

        # 4. Re-stage then confirm with voice-note "Yes." -> commits via upsert_ai_memory_rule!
        mock_upsert.return_value = {"ok": True, "title": "WhatsFlow Channels", "rule_id": 5}
        res_stage2 = propose_cmd("WhatsFlow Channels", "WhatsFlow works on both WhatsApp and Web Chatbox.", "platform")
        assert res_stage2["status"] == "confirmation_required"
        with patch("sales_agent.get_chat_context", return_value=({"id": 138, "name": "WhatsFlow Platform AI"}, [], [])), \
             patch("sales_agent.save_conversation_turn", return_value="2026-12-31T08:01:00Z"):
            res_yes = sales_agent.handle_global_whatsapp_message(138, "+2348072178062", "[Voice Note]: Yes.", dev_hats)
        assert "Memory updated!" in res_yes["reply"]
        assert mock_upsert.call_count == 1
        assert pending_store == {}

        # 5. Revert tool ALSO requires YES/NO confirmation before calling revert_ai_memory_rule
        propose_rev = next(f for f in tools_cmd if f.__name__ == "propose_ai_memory_revert")
        rev_stage = propose_rev("channels", "platform")
        assert rev_stage["ok"] is True
        assert rev_stage["status"] == "confirmation_required"
        assert rev_stage["current_memory"] == "New V2"
        assert rev_stage["revert_to_memory"] == "Old V1"
        assert not mock_revert.called

        mock_revert.return_value = {"ok": True, "title": "WhatsFlow Channels"}
        with patch("sales_agent.get_chat_context", return_value=({"id": 138, "name": "WhatsFlow Platform AI"}, [], [])), \
             patch("sales_agent.save_conversation_turn", return_value="2026-12-31T08:02:00Z"):
            res_rev_yes = sales_agent.handle_global_whatsapp_message(138, "+2348072178062", "yes", dev_hats)
        assert "Reverted" in res_rev_yes["reply"]
        assert mock_revert.call_count == 1

        # 6. Sending an unrelated message clears stale pending draft without committing
        propose_cmd("Temp Rule", "Temporary text", "platform")
        assert len(pending_store) == 1

        class _NormalResp:
            text = "You have 1 personal store."

        with patch("sales_agent.get_chat_context", return_value=({"id": 138, "name": "WhatsFlow Platform AI"}, [], [])), \
             patch("sales_agent.save_conversation_turn", return_value="2026-12-31T08:03:00Z"), \
             patch("sales_agent.format_ai_memory_rules_prompt", return_value=""), \
             patch("sales_agent.client.models.generate_content", return_value=_NormalResp()):
            res_other = sales_agent.handle_global_whatsapp_message(138, "+2348072178062", "How many stores do I own?", dev_hats)
        assert res_other["reply"] == "You have 1 personal store."
        assert pending_store == {}
        assert mock_upsert.call_count == 1


def test_public_customer_onboarding_menu_and_unprompted_question_options():
    from unittest.mock import MagicMock
    import api as api_mod
    import sales_agent as sa

    unknown_phone = "+2348090001234"
    route_state: dict[str, tuple[int, str, object]] = {}

    class _PubRouteCur:
        def __init__(self):
            self._sql = ""
            self._params = ()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            self._sql = str(sql).lower()
            self._params = params or ()
            if "insert into whatsflow_phone_routes" in self._sql and self._params:
                ph = self._params[0]
                bid = int(self._params[1])
                if "route_mode" in self._sql:
                    if "'public_picker'" in self._sql:
                        rm = "public_picker"
                    elif "'general'" in self._sql:
                        rm = "general"
                    else:
                        rm = "store"
                else:
                    rm = "store"
                route_state[ph] = (bid, rm, None)

        def fetchone(self):
            if "from whatsflow_phone_routes" in self._sql and self._params:
                return route_state.get(self._params[0])
            return None

        def fetchall(self):
            return []

    r_cur = _PubRouteCur()

    # 1. Pure greeting from unknown phone on WhatsFlow sends 1. Business -> 2. Store -> 3. WhatsFlow
    with patch("api.get_phone_workspace_hats", return_value=[]):
        biz_id, picker, g_hats, _ = api_mod._resolve_inbound_whatsapp_route(
            r_cur, 138, True, unknown_phone, "Hello", is_pure_platform_gateway=True
        )
        assert biz_id == 138
        assert g_hats is None
        assert picker is not None
        idx_biz = picker.find("1. Ask about a Business")
        idx_str = picker.find("2. Ask about a Store")
        idx_wf = picker.find("3. Ask general questions about WhatsFlow")
        assert 0 <= idx_biz < idx_str < idx_wf
        assert route_state[unknown_phone][1] == "public_picker"

        # 2. Selecting 1 lists businesses cleanly; selecting 2 lists stores cleanly; selecting 3 enters WhatsFlow general mode
        with patch(
            "sales_agent._fetch_public_registered_businesses",
            return_value={"ok": True, "matched_businesses": [{"business_name": "Acme Commerce", "public_store_count": 2}]},
        ):
            _, b_reply, _, _ = api_mod._resolve_inbound_whatsapp_route(
                r_cur, 138, True, unknown_phone, "1", is_pure_platform_gateway=True
            )
        assert "Acme Commerce" in b_reply and "#" not in b_reply

        route_state[unknown_phone] = (138, "public_picker", None)
        with patch(
            "sales_agent._query_public_partner_stores",
            return_value={"public_stores": [{"store_name": "Acme Ikeja", "parent_business": "Acme Commerce"}], "privacy_note": ""},
        ):
            _, s_reply, _, _ = api_mod._resolve_inbound_whatsapp_route(
                r_cur, 138, True, unknown_phone, "2", is_pure_platform_gateway=True
            )
        assert "Acme Ikeja" in s_reply and "#" not in s_reply

        route_state[unknown_phone] = (138, "public_picker", None)
        _, w_reply, _, _ = api_mod._resolve_inbound_whatsapp_route(
            r_cur, 138, True, unknown_phone, "3", is_pure_platform_gateway=True
        )
        assert "WhatsFlow" in w_reply and "plug it into your business" in w_reply

        # 3. Dedicated Business gateway (is_pure_platform_gateway=False) stays strictly isolated
        ded_cur = MagicMock()
        ded_cur.fetchone.return_value = None
        ded_cur.fetchall.return_value = []
        _, ded_picker, _, _ = api_mod._resolve_inbound_whatsapp_route(
            ded_cur, 26, True, "+2348099990000", "Hello", is_pure_platform_gateway=False
        )
        assert ded_picker is None

    # 4. Unprompted direct question on first turn answers question AND appends 1->Business, 2->Store, 3->WhatsFlow
    plat_biz = {
        "id": 138,
        "name": "WhatsFlow Platform AI",
        "industry": "software_saas",
        "ai_tone": "formal",
        "welcome_message": "Welcome to WhatsFlow.",
        "escalation_phone": "+2348072178062",
        "payment_mode": "bank_transfer",
        "bank_details": "",
        "assistant_name": "Zara",
        "business_summary": "Multi-tenant WhatsFlow SaaS.",
        "escalation_stages": "serious_buyer,urgent_or_complaint,human_requested",
        "auto_remind_hours": 0,
        "live_products_url": "",
        "live_sales_url": "",
        "live_api_key": "",
        "live_api_sources": [],
        "staff_member": None,
        "registered_owners": [],
        "registered_staff": [],
        "customer_role": {"permissions": ["share_pricing_plans", "share_public_stores", "share_support_contact", "share_onboarding_links"], "ai_tone": "formal"},
        "custom_permissions": [],
        "store_code": "WHATSFLOW",
        "is_platform_bot": True,
        "partner_slug": "",
        "developer_name": "Azeez",
        "support_email": "sup@wf.ai",
        "share_developer_in_ai": True,
        "google_calendar_id": "",
        "google_refresh_token": "",
        "mcp_servers": [],
    }
    mock_ai_r = type("R", (), {"text": "WhatsFlow connects your WhatsApp and Web Chatbox."})()
    with patch("sales_agent.get_chat_context", return_value=(plat_biz, [], [])), \
         patch("sales_agent.search_business_catalog", return_value=[]), \
         patch("sales_agent.save_conversation_turn", return_value="2026-12-31T08:00:00Z"), \
         patch("sales_agent.client.models.generate_content", return_value=mock_ai_r):
        out_q = sa.handle_whatsapp_message(138, "+2348091114444", "How does WhatsFlow work?")
    assert "WhatsFlow connects your WhatsApp and Web Chatbox." in out_q["reply"]
    p1 = out_q["reply"].find("1. Ask about a Business on WhatsFlow")
    p2 = out_q["reply"].find("2. Ask about a Store or Product")
    p3 = out_q["reply"].find("3. Ask general questions about WhatsFlow")
    assert 0 <= p1 < p2 < p3


def test_single_global_ai_name_lina_in_global_mode_and_super_admin_sync():
    from unittest.mock import MagicMock
    import api as api_mod
    import auth
    import sales_agent as sa

    # 1. resolve_global_ai_assistant_name reads Super Admin's platform row and falls back cleanly
    g_cur = MagicMock()
    g_cur.fetchone.return_value = ("Lina",)
    assert sa.resolve_global_ai_assistant_name(g_cur) == "Lina"
    g_cur.fetchone.return_value = None
    assert sa.resolve_global_ai_assistant_name(g_cur, fallback="Lina") == "Lina"

    # 2. Global Mode injects WhatsFlow's saved global AI name (Lina) directly instead of a nameless title
    captured_sys = []

    class _FakeNameResp:
        text = "My name is Lina, your WhatsFlow AI assistant!"

    def _capture_name_gen(model=None, contents=None, config=None):
        captured_sys.append(str(getattr(config, "system_instruction", "")))
        return _FakeNameResp()

    hats = [
        {"business_id": 138, "name": "WhatsFlow Platform", "store_code": "SUPERADMIN", "role": "super_admin", "is_platform_bot": True, "is_super_admin": True, "first_name": "Azeez", "full_name": "Azeez Musa", "preferred_ai_tone": "friendly_lagos"},
        {"business_id": 51, "name": "Hayzed Venture", "store_code": "HAYZEDVENTUR5938", "role": "owner", "is_platform_bot": False, "first_name": "Azeez", "full_name": "Azeez Musa", "branch_name": ""},
    ]
    with patch("sales_agent.get_chat_context", return_value=({"id": 138, "name": "WhatsFlow Platform AI", "assistant_name": "Lina", "is_platform_bot": True, "partner_slug": ""}, [], [])), \
         patch("sales_agent.save_conversation_turn", return_value="2026-12-31T09:00:00Z"), \
         patch("sales_agent.is_whatsapp_ai_teach_enabled", return_value=False), \
         patch("sales_agent.format_ai_memory_rules_prompt", return_value=""), \
         patch("sales_agent.client.models.generate_content", side_effect=_capture_name_gen):
        res_name = sa.handle_global_whatsapp_message(138, "+2348072178062", "what's your name?", hats)

    assert "Lina" in res_name["reply"]
    assert captured_sys and "You are Lina, the official AI assistant" in captured_sys[0]
    assert "Global Executive & Platform Assistant" not in captured_sys[0]
    assert "do NOT drag personal store names into your reply" in captured_sys[0]

    # 3. Super Admin saving Platform AI settings propagates global assistant_name across all rows
    super_tok = auth.create_user_token(1, "admin@whatsflow.ai", "super_admin", "Azeez Musa")
    executed_sql = []
    updated_35 = (
        138, "WhatsFlow Platform AI", "software_saas", "phone_id_1", "Welcome!",
        "formal", "+2348072178062", "bank_transfer", None, None, "Lina",
        "Platform summary", "serious_buyer", 0, "", "", None, "", None, None,
        "Azeez Musa", "WHATSFLOW", "enterprise", True, "active", True, None,
        50000, "+2349031610338", "x_api_key", "", "", None, "wf_plat1", "",
    )

    class _SyncCur:
        def __init__(self):
            self._sql = ""

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            s = str(sql)
            self._sql = s
            executed_sql.append((s, params))

        def fetchone(self):
            if "SELECT b.owner_user_id" in self._sql:
                return (None, True, "active", True, "enterprise", False, "", "", False, "", "")
            if "SELECT COALESCE(b.partner_slug" in self._sql:
                return ("", "", {})
            if "SET name = COALESCE" in self._sql:
                return updated_35
            return None

        def fetchall(self):
            return []

    class _SyncConn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return _SyncCur()

    with patch("auth.fetch_live_user_auth_state", return_value=None), \
         patch("api.get_conn", return_value=_SyncConn()), \
         patch("api.ensure_schema_updates"), \
         patch("api.invalidate_store_catalog_cache"):
        upd_res = client.patch(
            "/api/v1/businesses/138/settings",
            headers={"Authorization": f"Bearer {super_tok}"},
            json={
                "name": "WhatsFlow Platform AI",
                "assistant_name": "Lina",
                "industry": "software_saas",
                "ai_tone": "formal",
                "welcome_message": "Welcome!",
                "owner_name": "Azeez Musa",
            },
        )
    assert upd_res.status_code == 200
    assert upd_res.json()["assistant_name"] == "Lina"
    assert any(
        "UPDATE whatsflow_businesses SET assistant_name = %s" in s and params == ("Lina", "Lina")
        for s, params in executed_sql
    )

    # 4. Business Owner updating partner profile cannot override global assistant_name
    owner_tok = auth.create_user_token(33, "boss@qidvent.com", "store_owner", "Quadri")
    partner_execs = []
    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_pconn:
        pcur = mock_pconn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        pcur.execute.side_effect = lambda sql, params=None: partner_execs.append(str(sql))
        pcur.fetchone.side_effect = [
            (1, "qidvent", "Qidvent", "https://qidvent.com", "", "", "sec", 26, "", "active", 33, True, True, "", False),
            (1, "qidvent", "Qidvent", "https://qidvent.com", "", "", 26, "", "active", True, ""),
        ]
        bp_res = client.patch(
            "/api/v1/business-portal/businesses/qidvent",
            headers={"Authorization": f"Bearer {owner_tok}"},
            json={"assistant_name": "OtherName", "welcome_message": "Hello from Qidvent"},
        )
    assert bp_res.status_code == 200
    assert not any("assistant_name = COALESCE" in s for s in partner_execs)
    assert not any("UPDATE whatsflow_businesses SET assistant_name" in s for s in partner_execs)


def test_global_mode_list_registered_businesses_strictly_separates_stores():
    import sales_agent as sa

    captured_tool_out = {}

    def _fake_gen(model=None, contents=None, config=None):
        tools_map = {t.__name__: t for t in (config.tools or [])}
        assert "list_registered_businesses" in tools_map
        assert "STRICT BUSINESSES VS STORES DISTINCTION" in config.system_instruction

        class _RegCur:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def execute(self, sql, params=None):
                pass

            def fetchall(self):
                return [
                    ("acme-pay", "Acme Commerce", "active", "tier_3", 4),
                    ("beta-shop", "Beta Hub", "pending_review", "tier_1", 0),
                ]

        class _RegConn:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def cursor(self):
                return _RegCur()

        with patch("sales_agent.get_conn", return_value=_RegConn()):
            biz_out = tools_map["list_registered_businesses"]("active")
        captured_tool_out["res"] = biz_out
        return type("Resp", (), {"text": "Yes, Acme Commerce is registered on WhatsFlow."})()

    hats = [
        {"business_id": 138, "name": "WhatsFlow Platform", "store_code": "SUPERADMIN", "role": "super_admin", "is_platform_bot": True, "is_super_admin": True, "first_name": "Azeez", "full_name": "Azeez Musa", "preferred_ai_tone": "friendly_lagos"},
        {"business_id": 51, "name": "Personal Test Store", "store_code": "PSTORE51", "role": "owner", "is_platform_bot": False, "first_name": "Azeez", "full_name": "Azeez Musa", "branch_name": ""},
    ]
    with patch("sales_agent.get_chat_context", return_value=({"id": 138, "name": "WhatsFlow Platform AI", "assistant_name": "Lina", "is_platform_bot": True, "partner_slug": ""}, [], [])), \
         patch("sales_agent.save_conversation_turn", return_value="2026-12-31T10:00:00Z"), \
         patch("sales_agent.is_whatsapp_ai_teach_enabled", return_value=False), \
         patch("sales_agent.format_ai_memory_rules_prompt", return_value=""), \
         patch("sales_agent.client.models.generate_content", side_effect=_fake_gen):
        out = sa.handle_global_whatsapp_message(138, "+2348072178062", "do we have any business on whatsflow?", hats)

    assert out["reply"] == "Yes, Acme Commerce is registered on WhatsFlow."
    tool_res = captured_tool_out["res"]
    assert tool_res["ok"] is True
    assert tool_res["total_registered_businesses"] == 1
    assert tool_res["registered_businesses"][0]["business_name"] == "Acme Commerce"
    assert tool_res["registered_businesses"][0]["store_count"] == 4
    assert "Personal Test Store" not in str(tool_res)


def test_followup_topic_lock_across_turns_and_business_owner_privacy():
    import sales_agent as sa

    # 1. _fetch_public_registered_businesses returns public owner_name when allowed,
    #    and explicit private_hidden_by_business when share_owner_name is turned OFF.
    class _BizOwnerCur:
        def __init__(self):
            self._sql = ""

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            self._sql = str(sql).lower()

        def fetchall(self):
            if "from whatsflow_partner_platforms" in self._sql:
                return [
                    ("openbiz", "OpenBiz", "Public SaaS summary", "", "+2348011112222", 10, "Grace Ade", "help@openbiz.com", "Dev One", "", "", "", "share_owner_name,share_public_stores,share_support_contact"),
                    ("privatebiz", "PrivateBiz", "Private SaaS summary", "", "+2348022223333", 11, "Secret Boss", "help@privatebiz.com", "", "", "", "", "share_public_stores,share_support_contact"),
                ]
            if "from whatsflow_businesses" in self._sql:
                return []
            return []

    class _BizOwnerConn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return _BizOwnerCur()

    with patch("sales_agent.get_conn", return_value=_BizOwnerConn()):
        pub_res = sa._fetch_public_registered_businesses("")
    by_biz = {b["business_name"]: b for b in pub_res["matched_businesses"]}
    assert by_biz["OpenBiz"]["owner_disclosure"] == "public"
    assert by_biz["OpenBiz"]["owner_name"] == "Grace Ade"
    assert by_biz["PrivateBiz"]["owner_disclosure"] == "private_hidden_by_business"
    assert by_biz["PrivateBiz"]["owner_name"] is None
    assert "private per company policy" in by_biz["PrivateBiz"]["owner_privacy_note"]

    # 2. Active conversation focus locks on bare names OR natural sentences across 2-4 turns
    fake_entities = (
        [("privatebiz", "PrivateBiz"), ("openbiz", "OpenBiz")],
        [("Fresh Mart", "FRESHMART", "openbiz")],
    )
    with patch("sales_agent._load_platform_focus_entities", return_value=fake_entities):
        # Bare business mention
        f1 = sa._resolve_active_conversation_focus("PrivateBiz", [], "", True)
        assert f1 == {"kind": "business", "slug": "privatebiz", "name": "PrivateBiz"}

        # Follow-up question without re-naming PrivateBiz stays locked over 2-3 messages
        hist_locked = [
            {"role": "user", "content": "PrivateBiz"},
            {"role": "assistant", "content": "PrivateBiz provides multi-branch retail tools."},
        ]
        f2 = sa._resolve_active_conversation_focus("Who is your owner?", hist_locked, "", True)
        assert f2 == {"kind": "business", "slug": "privatebiz", "name": "PrivateBiz"}

        # Follow-up mentioning stores shifts focus to stores under PrivateBiz
        f3 = sa._resolve_active_conversation_focus("What about their stores?", hist_locked, "", True)
        assert f3 == {"kind": "business_stores", "slug": "privatebiz", "name": "PrivateBiz"}

        # Mentioning another Business switches immediately
        f4 = sa._resolve_active_conversation_focus("OpenBiz pricing", hist_locked, "", True)
        assert f4 == {"kind": "business", "slug": "openbiz", "name": "OpenBiz"}

        # Mentioning WhatsFlow switches back to WhatsFlow
        f5 = sa._resolve_active_conversation_focus("WhatsFlow", hist_locked, "", True)
        assert f5 == {"kind": "whatsflow", "name": "WhatsFlow"}

        # Store name in history locks store focus cleanly
        hist_store = [{"role": "user", "content": "Fresh Mart"}]
        f6 = sa._resolve_active_conversation_focus("Do they sell oil?", hist_store, "", True)
        assert f6["kind"] == "store" and f6["name"] == "Fresh Mart"

    # 3. End-to-end handle_whatsapp_message strips WhatsFlow's owner/developer rule during Business follow-up
    plat_138 = {
        "id": 138,
        "name": "WhatsFlow Platform AI",
        "industry": "software_saas",
        "ai_tone": "formal",
        "welcome_message": "Welcome to WhatsFlow.",
        "escalation_phone": "+2348072178062",
        "payment_mode": "bank_transfer",
        "bank_details": "",
        "assistant_name": "Lina",
        "business_summary": "WhatsFlow SaaS platform.",
        "escalation_stages": "serious_buyer,urgent_or_complaint,human_requested",
        "auto_remind_hours": 0,
        "live_products_url": "",
        "live_sales_url": "",
        "live_api_key": "",
        "live_api_sources": [],
        "staff_member": None,
        "registered_owners": ["Azeez Ololade Musa"],
        "registered_staff": [],
        "customer_role": {"permissions": ["share_owner_name", "share_developer_name", "share_pricing_plans", "share_public_stores"], "ai_tone": "formal"},
        "custom_permissions": [],
        "store_code": "WHATSFLOW",
        "is_platform_bot": True,
        "partner_slug": "",
        "developer_name": "Azeez Ololade Musa",
        "support_email": "sup@wf.ai",
        "share_developer_in_ai": True,
        "google_calendar_id": "",
        "google_refresh_token": "",
        "mcp_servers": [],
    }
    captured_call = {}

    def _cap_followup(model=None, contents=None, config=None):
        captured_call["sys"] = str(getattr(config, "system_instruction", ""))
        captured_call["prompt"] = str(contents or "")
        return type("R", (), {"text": "PrivateBiz keeps its owner details private per company policy."})()

    with patch("sales_agent.get_chat_context", return_value=(plat_138, hist_locked, [])), \
         patch("sales_agent.search_business_catalog", return_value=[]), \
         patch("sales_agent._load_platform_focus_entities", return_value=fake_entities), \
         patch("sales_agent.save_conversation_turn", return_value="2026-12-31T11:15:00Z"), \
         patch("sales_agent.client.models.generate_content", side_effect=_cap_followup):
        wa_out = sa.handle_whatsapp_message(138, "+2348091119999", "Who is your owner?")

    assert "PrivateBiz keeps its owner details private" in wa_out["reply"]
    assert "ACTIVE CONVERSATION FOCUS (BUSINESS LOCKED: 'PrivateBiz')" in captured_call["sys"]
    assert "Azeez Ololade Musa" not in captured_call["sys"]
    assert "Would you like to contact the development team" not in captured_call["sys"]
    assert "ACTIVE CONVERSATION TOPIC LOCK: Focus strictly on registered Business 'PrivateBiz'" in captured_call["prompt"]
    assert "WHATSFLOW AI COMPLETE PLATFORM GUIDE" not in captured_call["prompt"]


def test_copilot_endpoints_require_auth(monkeypatch):
    monkeypatch.setenv("OWNER_PASSCODE", "secret-pass-123")
    res_ctx = client.get("/api/v1/copilot/context")
    res_thr = client.get("/api/v1/copilot/threads")
    res_chat = client.post("/api/v1/copilot/chat", json={"message": "hello"})
    assert res_ctx.status_code == 401
    assert res_thr.status_code == 401
    assert res_chat.status_code == 401


def test_copilot_strict_role_and_tool_isolation():
    import sales_agent as sa

    store_1 = {
        "business_id": 101,
        "name": "Ada Electronics",
        "store_code": "ADASTORE1",
        "partner_slug": "acme",
        "status": "active",
        "ai_enabled": True,
        "plan_tier": "growth",
        "is_mine": True,
        "owner_name": "Ada",
        "access_role": "owner",
        "staff_permissions": ["view_stock_counts", "view_daily_sales", "view_customers"],
        "live_api_sources": [{"name": "sales", "url": "https://example.com/sales"}],
        "live_api_key": "",
        "live_api_auth_type": "none",
        "live_api_auth_header": "",
    }
    staff_store = {**store_1, "access_role": "agent", "staff_permissions": ["view_stock_counts", "view_deliveries"]}

    captured = {}

    def _fake_gen(model=None, contents=None, config=None):
        captured["sys"] = str(getattr(config, "system_instruction", ""))
        captured["tool_map"] = {fn.__name__: fn for fn in (getattr(config, "tools", None) or [])}
        return type("R", (), {"text": "Answer ready.\n[SUGGESTIONS: Q1 | Q2]"})()

    # 1. Pure Store Owner: ZERO Admin or Business Partner tools / guides
    store_scope = {
        "actor_key": "user:10",
        "user_id": 10,
        "display_name": "Ada",
        "email": "ada@shop.com",
        "role": "store_owner",
        "tier": "store_owner",
        "tier_label": "Store Owner",
        "is_super_admin": False,
        "is_business_owner": False,
        "owned_partners": [],
        "accessible_stores": [store_1],
        "preferred_ai_tone": "friendly_lagos",
        "assistant_name": "Lina",
    }
    with patch("sales_agent.client.models.generate_content", side_effect=_fake_gen):
        out = sa.handle_portal_copilot_chat(
            {"user_id": 10, "role": "store_owner"},
            "How do I turn off email notifications?",
            portal_scope="store",
            scope_override=store_scope,
        )
    assert out["tier"] == "store_owner"
    assert set(captured["tool_map"].keys()) == {
        "list_my_stores_and_branches",
        "get_store_activity_summary",
        "query_store_live_table",
    }
    assert "SUPER ADMIN & DEVELOPER CONSOLE" not in captured["sys"]
    assert "BUSINESS OWNER CONSOLE" not in captured["sys"]
    assert "Notifications Tab" in captured["sys"]
    # Store isolation rejects unowned store query
    unowned_res = captured["tool_map"]["query_store_live_table"](store_query="OtherStore", table_name="sales")
    assert unowned_res["ok"] is False

    # 2. Restricted Store Staff (agent without view_daily_sales): cannot access sales live table
    staff_scope = {
        **store_scope,
        "tier": "store_staff",
        "tier_label": "Store Staff",
        "accessible_stores": [staff_store],
    }
    with patch("sales_agent.client.models.generate_content", side_effect=_fake_gen):
        sa.handle_portal_copilot_chat(
            {"user_id": 11, "role": "agent"},
            "What sales did we make?",
            portal_scope="store",
            scope_override=staff_scope,
        )
    denied_sales = captured["tool_map"]["query_store_live_table"](store_query="Ada Electronics", table_name="sales")
    assert denied_sales["ok"] is False
    assert "does not have permission" in denied_sales["error"]

    # 3. Business Owner: gets Business + Store tools, ZERO Super Admin tools/guides
    biz_scope = {
        **store_scope,
        "role": "store_owner",
        "tier": "business_owner",
        "tier_label": "Business Owner",
        "is_business_owner": True,
        "owned_partners": [{"id": 2, "slug": "acme", "name": "Acme Commerce", "status": "active", "subscription_plan": "tier_3"}],
    }
    with patch("sales_agent.client.models.generate_content", side_effect=_fake_gen):
        sa.handle_portal_copilot_chat(
            {"user_id": 10, "role": "store_owner"},
            "How many stores are in my business?",
            portal_scope="business",
            scope_override=biz_scope,
        )
    assert "business_list_my_stores" in captured["tool_map"]
    assert "business_get_overview" in captured["tool_map"]
    assert "admin_list_users" not in captured["tool_map"]
    assert "admin_get_platform_snapshot" not in captured["tool_map"]
    assert "BUSINESS OWNER CONSOLE" in captured["sys"]
    assert "SUPER ADMIN & DEVELOPER CONSOLE" not in captured["sys"]
    other_biz_res = captured["tool_map"]["business_list_my_stores"](partner_slug="competitor")
    assert other_biz_res["ok"] is False

    # 4. Super Admin: gets ALL Admin, Business & Store tools + full manuals
    admin_scope = {
        **biz_scope,
        "role": "super_admin",
        "tier": "super_admin",
        "tier_label": "Super Admin",
        "is_super_admin": True,
    }
    with patch("sales_agent.client.models.generate_content", side_effect=_fake_gen):
        sa.handle_portal_copilot_chat(
            {"user_id": 1, "role": "super_admin"},
            "Show all users and their account status",
            portal_scope="admin",
            scope_override=admin_scope,
        )
    assert {"admin_list_users", "admin_list_businesses_and_stores", "admin_get_platform_snapshot"} <= set(
        captured["tool_map"].keys()
    )
    assert "SUPER ADMIN & DEVELOPER CONSOLE" in captured["sys"]


def test_copilot_thread_persistence_and_cross_user_isolation(monkeypatch):
    import auth

    monkeypatch.setenv("OWNER_PASSCODE", "secret-pass-123")
    tok_a = auth.create_user_token(101, "usera@shop.com", "store_owner", "User A")
    tok_b = auth.create_user_token(202, "userb@shop.com", "store_owner", "User B")

    state = {"seq_t": 0, "seq_m": 0, "threads": [], "messages": []}

    class _FakeCur:
        def __init__(self):
            self._rows = []

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=()):
            s = " ".join(str(sql).split())
            if "INSERT INTO whatsflow_copilot_threads" in s:
                state["seq_t"] += 1
                row = {
                    "id": state["seq_t"],
                    "actor_key": params[0],
                    "user_id": params[1],
                    "portal_scope": params[2],
                    "workspace_id": params[3],
                    "title": params[4],
                    "created_at": "2026-12-31T13:00:00Z",
                    "updated_at": "2026-12-31T13:00:00Z",
                }
                state["threads"].append(row)
                self._rows = [(row["id"], row["title"])]
            elif "SELECT id, title FROM whatsflow_copilot_threads" in s:
                tid, akey = int(params[0]), params[1]
                hits = [(t["id"], t["title"]) for t in state["threads"] if t["id"] == tid and t["actor_key"] == akey]
                self._rows = hits
            elif "SELECT id, portal_scope, workspace_id, title, created_at, updated_at, (SELECT COUNT(*)" in s:
                akey = params[0]
                hits = []
                for t in reversed(state["threads"]):
                    if t["actor_key"] == akey:
                        cnt = sum(1 for m in state["messages"] if m["thread_id"] == t["id"])
                        hits.append((t["id"], t["portal_scope"], t["workspace_id"], t["title"], t["created_at"], t["updated_at"], cnt))
                self._rows = hits
            elif "SELECT id, portal_scope, workspace_id, title, created_at, updated_at FROM whatsflow_copilot_threads" in s:
                tid, akey = int(params[0]), params[1]
                hits = [(t["id"], t["portal_scope"], t["workspace_id"], t["title"], t["created_at"], t["updated_at"]) for t in state["threads"] if t["id"] == tid and t["actor_key"] == akey]
                self._rows = hits
            elif "INSERT INTO whatsflow_copilot_messages" in s:
                state["seq_m"] += 1
                role = "user" if "'user'" in s else "assistant"
                meta_raw = params[3] if len(params) > 3 else "{}"
                msg = {
                    "id": state["seq_m"],
                    "thread_id": int(params[0]),
                    "actor_key": params[1],
                    "role": role,
                    "content": params[2],
                    "metadata": json.loads(meta_raw) if isinstance(meta_raw, str) else {},
                    "created_at": "2026-12-31T13:00:01Z",
                }
                state["messages"].append(msg)
                self._rows = []
            elif "SELECT role, content FROM whatsflow_copilot_messages" in s:
                tid, akey = int(params[0]), params[1]
                hits = [(m["role"], m["content"]) for m in state["messages"] if m["thread_id"] == tid and m["actor_key"] == akey]
                self._rows = list(reversed(hits))
            elif "SELECT id, role, content, metadata, created_at FROM whatsflow_copilot_messages" in s:
                tid, akey = int(params[0]), params[1]
                self._rows = [(m["id"], m["role"], m["content"], m["metadata"], m["created_at"]) for m in state["messages"] if m["thread_id"] == tid and m["actor_key"] == akey]
            elif "DELETE FROM whatsflow_copilot_threads" in s:
                tid, akey = int(params[0]), params[1]
                kept = [t for t in state["threads"] if not (t["id"] == tid and t["actor_key"] == akey)]
                deleted = len(kept) < len(state["threads"])
                state["threads"] = kept
                self._rows = [(tid,)] if deleted else []
            else:
                self._rows = []

        def fetchone(self):
            return self._rows[0] if self._rows else None

        def fetchall(self):
            return self._rows

    class _FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return _FakeCur()

    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn", return_value=_FakeConn()), \
         patch("auth.fetch_live_user_auth_state", return_value=None), \
         patch("api.handle_portal_copilot_chat", return_value={"reply": "Click Profile -> Notifications.", "suggestions": ["Next Q"], "tier": "store_owner", "tier_label": "Store Owner"}):
        c_res = client.post(
            "/api/v1/copilot/chat",
            json={"message": "How do I turn off email alerts?", "portal_scope": "store"},
            headers={"Authorization": f"Bearer {tok_a}"},
        )
        assert c_res.status_code == 200
        cj = c_res.json()
        tid = cj["thread_id"]
        assert cj["reply"] == "Click Profile -> Notifications."

        # User A sees thread + 2 saved messages (prompt + reply)
        list_a = client.get("/api/v1/copilot/threads", headers={"Authorization": f"Bearer {tok_a}"})
        assert list_a.status_code == 200
        assert len(list_a.json()) == 1
        assert list_a.json()[0]["message_count"] == 2

        get_a = client.get(f"/api/v1/copilot/threads/{tid}", headers={"Authorization": f"Bearer {tok_a}"})
        assert get_a.status_code == 200
        assert len(get_a.json()["messages"]) == 2

        # User B is completely isolated from User A's threads
        list_b = client.get("/api/v1/copilot/threads", headers={"Authorization": f"Bearer {tok_b}"})
        assert list_b.status_code == 200
        assert list_b.json() == []
        assert client.get(f"/api/v1/copilot/threads/{tid}", headers={"Authorization": f"Bearer {tok_b}"}).status_code == 404
        assert client.delete(f"/api/v1/copilot/threads/{tid}", headers={"Authorization": f"Bearer {tok_b}"}).status_code == 404
        assert client.post(
            "/api/v1/copilot/chat",
            json={"thread_id": tid, "message": "peek", "portal_scope": "store"},
            headers={"Authorization": f"Bearer {tok_b}"},
        ).status_code == 404


def _make_partner_session_token(claims: dict, secret: str) -> str:
    import base64
    b64 = base64.urlsafe_b64encode(json.dumps(claims).encode("utf-8")).decode("ascii").rstrip("=")
    sig = hmac.new(secret.encode("utf-8"), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def test_partner_session_hmac_and_non_ai_plan_visitor_isolation():
    import time
    import sales_agent as sa

    sec = "wf_part_test_secret_123"
    claims_non_ai = {
        "typ": "wf_partner_session",
        "slug": "acme",
        "external_user_id": "77",
        "external_store_id": "5",
        "copilot_eligible": False,
        "exp": int(time.time()) + 600,
    }
    tok = _make_partner_session_token(claims_non_ai, sec)
    verified = sa.verify_partner_session_token(tok, sec, expected_slug="acme")
    assert verified is not None and verified["external_user_id"] == "77"
    assert sa.verify_partner_session_token(tok + "x", sec, expected_slug="acme") is None
    assert sa.verify_partner_session_token(tok, sec, expected_slug="other") is None

    saved_thread_writes = []
    widget_calls = []

    class _MockCur:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=()):
            if "INSERT INTO whatsflow_copilot_" in str(sql):
                saved_thread_writes.append(str(sql))

        def fetchone(self):
            return None

        def fetchall(self):
            return []

    class _MockConn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return _MockCur()

    p_cfg = {
        "id": 2,
        "slug": "acme",
        "name": "Acme Inventory",
        "sync_secret": sec,
        "platform_business_id": 99,
        "whatsapp_number": "2348011112222",
        "status": "active",
        "widget_enabled": True,
        "copilot_knowledge_url": "",
        "copilot_query_url": "",
    }

    def _fake_widget_chat(*args, **kwargs):
        widget_calls.append(kwargs)
        return {"reply": "Public visitor reply", "suggestions": ["Compare plans"]}

    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn", return_value=_MockConn()), \
         patch("api._resolve_partner_config", return_value=p_cfg), \
         patch("api._resolve_partner_widget_bot", return_value=(99, "Lina", "Acme Inventory", "2348011112222")), \
         patch("api.handle_widget_chat", side_effect=_fake_widget_chat):
        ctx_res = client.get("/api/v1/partners/acme/copilot/context", headers={"x-partner-session": tok})
        assert ctx_res.status_code == 200
        assert ctx_res.json()["copilot_mode"] is False
        assert ctx_res.json()["non_ai_plan"] is True
        assert ctx_res.json()["threads"] == []

        chat_res = client.post(
            "/api/v1/partners/acme/widget/chat",
            json={"message": "Why is my history not saved?", "partner_slug": "acme", "mode": "platform"},
            headers={"x-partner-session": tok},
        )
        assert chat_res.status_code == 200
        cj = chat_res.json()
        assert cj["copilot_mode"] is False
        assert cj["non_ai_plan"] is True
        assert cj["reply"] == "Public visitor reply"
        assert saved_thread_writes == []
        assert widget_calls and widget_calls[-1]["non_ai_plan_visitor"] is True


def test_partner_copilot_module_role_isolation_and_history_persistence():
    import time
    import sales_agent as sa

    modules = [
        {
            "module_key": "sales",
            "route_path": "/sales",
            "title": "POS Sales",
            "category": "Sales",
            "summary": "Fast POS billing screen.",
            "guide_text": "Scan product and click Complete Sale.",
            "pin_notes": "Voiding requires Manager PIN.",
            "required_permissions": ["sales", "sales.view", "/sales"],
            "allowed_roles": ["cashier", "owner", "manager"],
            "admin_only": False,
        },
        {
            "module_key": "financial_reports",
            "route_path": "/financial-reports",
            "title": "Financial Reports & P&L",
            "category": "Finance",
            "summary": "Executive profit statement.",
            "guide_text": "View gross profit and net earnings.",
            "pin_notes": "",
            "required_permissions": ["reports", "/financial-reports"],
            "allowed_roles": ["owner", "manager", "finance"],
            "admin_only": False,
        },
        {
            "module_key": "admin_tenants",
            "route_path": "/admin/tenants",
            "title": "Admin: Tenants",
            "category": "Admin",
            "summary": "Platform tenant registry.",
            "guide_text": "Approve or suspend companies.",
            "pin_notes": "",
            "required_permissions": ["/admin/tenants"],
            "allowed_roles": ["admin"],
            "admin_only": True,
        },
    ]

    captured = {}

    def _cap_partner(model=None, contents=None, config=None):
        captured["sys"] = str(getattr(config, "system_instruction", ""))
        captured["tool_map"] = {fn.__name__: fn for fn in (getattr(config, "tools", None) or [])}
        return type("R", (), {"text": "Here is how POS works.\n[SUGGESTIONS: Q1 | Q2]"})()

    # 1. Cashier session on AI plan
    cashier_claims = {
        "external_user_id": "55",
        "display_name": "Tunde",
        "role_key": "cashier",
        "role_label": "Cashier",
        "permissions": ["sales.view", "sales.create"],
        "allowed_routes": ["/sales", "/dashboard"],
        "plan_tier": "enterprise",
        "is_platform_admin": False,
        "copilot_eligible": True,
    }
    with patch("sales_agent.client.models.generate_content", side_effect=_cap_partner):
        out = sa.handle_partner_app_copilot_chat(
            "acme",
            "Acme Inventory",
            99,
            "",
            "",
            "sec",
            cashier_claims,
            "Explain /sales and /financial-reports",
            current_route="/sales",
            modules_override=modules,
        )
    assert out["copilot_mode"] is True
    assert "Financial Reports & P&L" not in captured["sys"].split("USER PERMITTED APP MODULES SUMMARY:")[1]
    pos_guide = captured["tool_map"]["lookup_permitted_app_guide"]("/sales")
    assert pos_guide["permitted"] is True and pos_guide["matched_modules"][0]["module_key"] == "sales"
    fin_denied = captured["tool_map"]["lookup_permitted_app_guide"]("/financial-reports")
    assert fin_denied["permitted"] is False
    adm_denied = captured["tool_map"]["lookup_permitted_app_guide"]("/admin/tenants")
    assert adm_denied["permitted"] is False

    # 2. Platform Super Admin can access admin modules
    admin_claims = {
        "external_user_id": "1",
        "display_name": "Chief Admin",
        "role_key": "super_admin",
        "role_label": "Super Admin",
        "permissions": ["*"],
        "allowed_routes": ["*"],
        "is_platform_admin": True,
        "is_root_super_admin": True,
        "admin_permissions": ["*"],
        "copilot_eligible": True,
    }
    with patch("sales_agent.client.models.generate_content", side_effect=_cap_partner):
        sa.handle_partner_app_copilot_chat(
            "acme",
            "Acme Inventory",
            99,
            "",
            "",
            "sec",
            admin_claims,
            "Explain /admin/tenants",
            current_route="/admin/tenants",
            modules_override=modules,
        )
    adm_ok = captured["tool_map"]["lookup_permitted_app_guide"]("/admin/tenants")
    assert adm_ok["permitted"] is True and adm_ok["matched_modules"][0]["module_key"] == "admin_tenants"

    # 3. Persistent Partner Thread saved cleanly under partner:{slug}:u:{external_user_id} when copilot_eligible=True
    sec = "wf_part_live_sec"
    tok_owner = _make_partner_session_token(
        {
            "typ": "wf_partner_session",
            "slug": "acme",
            "external_user_id": "501",
            "external_store_id": "12",
            "store_name": "Kola Main Store",
            "role_key": "owner",
            "role_label": "Store Owner",
            "copilot_eligible": True,
            "exp": int(time.time()) + 600,
        },
        sec,
    )
    mem = {"t_seq": 0, "m_seq": 0, "threads": [], "messages": []}

    class _PCur:
        def __init__(self):
            self._rows = []

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=()):
            s = " ".join(str(sql).split())
            if "FROM whatsflow_businesses" in s and "external_store_id" in s:
                self._rows = [("active", True)]
            elif "INSERT INTO whatsflow_copilot_threads" in s:
                mem["t_seq"] += 1
                mem["threads"].append({"id": mem["t_seq"], "actor_key": params[0], "title": params[3]})
                self._rows = [(mem["t_seq"], params[3])]
            elif "INSERT INTO whatsflow_copilot_messages" in s:
                mem["m_seq"] += 1
                role = "user" if "'user'" in s else "assistant"
                mem["messages"].append({"id": mem["m_seq"], "thread_id": int(params[0]), "actor_key": params[1], "role": role, "content": params[2]})
            elif "DELETE FROM whatsflow_copilot_threads WHERE actor_key = %s RETURNING id" in s:
                ak = params[0]
                d_ids = [(t["id"],) for t in mem["threads"] if t["actor_key"] == ak]
                mem["threads"] = [t for t in mem["threads"] if t["actor_key"] != ak]
                mem["messages"] = [m for m in mem["messages"] if m["actor_key"] != ak]
                self._all = d_ids
                self._rows = []
            elif "SELECT id, portal_scope, workspace_id, title" in s:
                self._rows = [(t["id"], "partner:acme", 12, t["title"], "2026-12-31", "2026-12-31", 2) for t in mem["threads"] if t["actor_key"] == params[0]]
            else:
                self._rows = []

        def fetchone(self):
            return self._rows[0] if self._rows else None

        def fetchall(self):
            return self._rows

    class _PConn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return _PCur()

    p_cfg = {"id": 2, "slug": "acme", "name": "Acme", "sync_secret": sec, "platform_business_id": 99, "whatsapp_number": "", "status": "active", "widget_enabled": True, "copilot_knowledge_url": "", "copilot_query_url": ""}
    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn", return_value=_PConn()), \
         patch("api._resolve_partner_config", return_value=p_cfg), \
         patch("api._resolve_partner_widget_bot", return_value=(99, "Lina", "Acme", "")), \
         patch("api.handle_partner_app_copilot_chat", return_value={"reply": "Sales this week: 500,000 NGN.", "suggestions": ["View stock"], "copilot_mode": True, "display_name": "Kola", "role_label": "Store Owner"}):
        res_chat = client.post(
            "/api/v1/partners/acme/widget/chat",
            json={"message": "What sales did we make this week?", "partner_slug": "acme", "current_route": "/sales"},
            headers={"x-partner-session": tok_owner},
        )
        assert res_chat.status_code == 200
        rj = res_chat.json()
        assert rj["copilot_mode"] is True
        assert rj["thread_id"] == 1
        assert len(mem["threads"]) == 1 and mem["threads"][0]["actor_key"] == "partner:acme:u:501"
        assert len(mem["messages"]) == 2
        res_ctx = client.get("/api/v1/partners/acme/copilot/context", headers={"x-partner-session": tok_owner})
        assert res_ctx.status_code == 200 and len(res_ctx.json()["threads"]) == 1


def test_business_portal_message_logs_and_escalations_endpoints():
    """Verify Business Owner Portal message logs, escalations, and automation endpoints execute _require_partner_owner_access without NameError."""
    import auth as auth_mod

    owner_tok = auth_mod.create_user_token(44, "owner@acme.com", "owner", "Acme Owner")
    stranger_tok = auth_mod.create_user_token(99, "stranger@other.com", "owner", "Other User")

    class _BizPortalCur:
        def __init__(self, uid_is_owner=True):
            self._uid_is_owner = uid_is_owner
            self._one = None
            self._all = []

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            s = " ".join((sql or "").split())
            if "FROM whatsflow_partner_platforms p" in s:
                owner_id = 44 if self._uid_is_owner else 44
                is_co = False
                self._one = (
                    7, "acme", "Acme Corp", "https://acme.test", "", "", "sec", 88,
                    "2348011111111", "active", owner_id, is_co, True, "", False, "", "tier_3", {}, None, "", ""
                )
            elif "SELECT COUNT(*) FROM whatsflow_messages" in s:
                self._one = (1,)
            elif "FROM whatsflow_messages m" in s:
                self._all = [
                    (501, "+2348090001111", "user", "Do you deliver?", None, "whatsapp", "text", "Tunde", "", "", 88, "Acme Corp")
                ]
            elif "FROM whatsflow_escalations e" in s:
                self._all = [
                    (12, "+2348090001111", "pricing", "Pricing", "Bulk discount?", "Asked about bulk discount", "+2348011111111", True, None, 88, "Acme Corp")
                ]
            elif "FROM whatsflow_businesses WHERE id = %s" in s:
                self._one = (False, "daily", True, 0, "#064e3b")
            else:
                self._one = None
                self._all = []

        def fetchone(self):
            return self._one

        def fetchall(self):
            return self._all

    class _BizPortalConn:
        def __init__(self, uid_is_owner=True):
            self._uid_is_owner = uid_is_owner

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return _BizPortalCur(self._uid_is_owner)

    with patch("api.ensure_schema_updates"), patch("api.get_conn", side_effect=lambda: _BizPortalConn()):
        r_denied = client.get(
            "/api/v1/business-portal/businesses/acme/message-logs?channel=whatsapp&date_range=today",
            headers={"Authorization": f"Bearer {stranger_tok}"},
        )
        assert r_denied.status_code == 403

        r_logs = client.get(
            "/api/v1/business-portal/businesses/acme/message-logs?channel=whatsapp&date_range=today",
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert r_logs.status_code == 200
        lj = r_logs.json()
        assert lj["total"] == 1 and lj["items"][0]["sender_name"] == "Tunde"

        r_esc = client.get(
            "/api/v1/business-portal/businesses/acme/message-logs/escalations",
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert r_esc.status_code == 200
        assert r_esc.json()["total"] == 1

        r_auto = client.get(
            "/api/v1/business-portal/businesses/acme/automation-settings",
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert r_auto.status_code == 200
        assert r_auto.json()["digest_frequency"] == "daily"


def test_unified_widget_portal_branding_media_and_wa_handoff():
    """Verify unified widget two-row header, single-tab WhatsFlow vs dual-tab Business, admin logo/button label, copilot media/audio, and WA handoff isolation."""
    import auth as auth_mod
    import sales_agent as sa

    js = client.get("/embed/widget.js").text
    assert 'id="wf-copilot-bar"' in js
    assert 'id="wf-role-pill"' in js
    assert 'id="wf-thread-lbl"' in js
    assert "function getCopilotKind()" in js
    assert "function triggerWaHandoff()" in js
    assert "window.__wfSetPortalSession = applyPortalSession;" in js
    assert "window.__wfRefreshConfig = function()" in js
    assert "'Ask WhatsFlow AI'" not in js
    assert "Boolean(cfg.partner_slug) && Array.isArray(cfg.public_stores)" in js
    assert "function openWidgetConfirm(opts)" in js
    assert "Delete this chat?" in js
    assert "Clear All Chats" in js
    assert "wf-clear-all-btn" in js
    assert "Clear all saved chats?" in js
    assert "! How may I help you today?" in js
    assert "Ask me to explain any page or setting in your workspace" not in js

    super_tok = auth_mod.create_user_token(1, "admin@whatsflow.test", "super_admin", "Super Admin")

    # 1. Super Admin can upload & delete WhatsFlow Platform Logo
    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn") as mock_conn, \
         patch("api.upload_to_cloudinary", return_value="https://res.cloudinary.com/demo/image/upload/wf_logo.png"):
        cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        cur.fetchone.side_effect = [(1,), ("",)]
        up_res = client.post(
            "/api/v1/admin/platform-bot/logo",
            headers={"Authorization": f"Bearer {super_tok}"},
            files={"file": ("logo.png", b"\x89PNG\r\n\x1a\nfake", "image/png")},
        )
    assert up_res.status_code == 200
    assert up_res.json()["logo_url"].endswith("wf_logo.png")

    with patch("api.ensure_schema_updates"), patch("api.get_conn") as mock_conn:
        cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        cur.fetchone.side_effect = [(1,), ("",)]
        del_res = client.delete(
            "/api/v1/admin/platform-bot/logo",
            headers={"Authorization": f"Bearer {super_tok}"},
        )
    assert del_res.status_code == 200 and del_res.json()["logo_url"] is None

    # 2. Portal Copilot upload, audio & isolated WhatsApp handoff persistence
    owner_tok = auth_mod.create_user_token(77, "boss@store.test", "store_owner", "Amina")
    mem = {"threads": [], "messages": [], "t_seq": 0, "m_seq": 0, "handoffs": {}}

    class _PortalCur:
        def __init__(self):
            self._one = None
            self._all = []

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            s = " ".join((sql or "").split())
            if "INSERT INTO whatsflow_copilot_threads" in s:
                mem["t_seq"] += 1
                row = {"id": mem["t_seq"], "actor_key": params[0], "title": params[4]}
                mem["threads"].append(row)
                self._one = (row["id"], row["title"])
            elif "SELECT id, title FROM whatsflow_copilot_threads" in s:
                tid, ak = int(params[0]), params[1]
                hit = next((t for t in mem["threads"] if t["id"] == tid and t["actor_key"] == ak), None)
                self._one = (hit["id"], hit["title"]) if hit else None
            elif "SELECT role, content FROM whatsflow_copilot_messages" in s:
                tid, ak = int(params[0]), params[1]
                self._all = [(m["role"], m["content"]) for m in mem["messages"] if m["thread_id"] == tid and m["actor_key"] == ak]
            elif "INSERT INTO whatsflow_copilot_messages" in s:
                mem["m_seq"] += 1
                role = "user" if "'user'" in s else "assistant"
                mem["messages"].append({"id": mem["m_seq"], "thread_id": int(params[0]), "actor_key": params[1], "role": role, "content": params[2]})
            elif "DELETE FROM whatsflow_copilot_threads WHERE actor_key = %s RETURNING id" in s:
                ak = params[0]
                d_ids = [(t["id"],) for t in mem["threads"] if t["actor_key"] == ak]
                mem["threads"] = [t for t in mem["threads"] if t["actor_key"] != ak]
                mem["messages"] = [m for m in mem["messages"] if m["actor_key"] != ak]
                self._all = d_ids
            elif "INSERT INTO whatsflow_wa_handoffs" in s:
                mem["handoffs"][(int(params[0]), params[1])] = json.loads(params[3])
            elif "FROM whatsflow_wa_handoffs" in s:
                target_bid = int(params[0])
                target_phone = params[1]
                tail10 = str(params[2]) if len(params) > 2 else ""
                turns = mem["handoffs"].get((target_bid, target_phone))
                if turns is None and tail10:
                    for (bid, k_phone), val in mem["handoffs"].items():
                        k_digits = "".join(ch for ch in k_phone if ch.isdigit())
                        if bid == target_bid and len(k_digits) >= 10 and k_digits[-10:] == tail10:
                            turns = val
                            break
                self._one = (turns,) if turns is not None else None
            else:
                self._one = None
                self._all = []

        def fetchone(self):
            return self._one

        def fetchall(self):
            return self._all

    class _PortalConn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return _PortalCur()

    fake_scope = {
        "actor_key": "user:77",
        "user_id": 77,
        "display_name": "Amina",
        "email": "boss@store.test",
        "phone": "+2348099988777",
        "role": "store_owner",
        "tier": "store_owner",
        "tier_label": "Store Owner",
        "is_super_admin": False,
        "is_business_owner": False,
        "owned_partners": [],
        "accessible_stores": [{"business_id": 50, "name": "Amina Mart"}],
        "assistant_name": "Lina",
    }

    with patch("api.ensure_schema_updates"), \
         patch("sales_agent.ensure_schema_updates"), \
         patch("api.get_conn", side_effect=lambda: _PortalConn()), \
         patch("sales_agent.get_conn", side_effect=lambda: _PortalConn()), \
         patch("api.resolve_copilot_actor_scope", return_value=fake_scope), \
         patch("api.transcribe_whatsapp_audio", return_value="Check sales for Amina Mart today"), \
         patch("api.handle_portal_copilot_chat", return_value={"reply": "Sales today: 120,000 NGN.", "suggestions": ["Compare stores"], "tier": "store_owner", "tier_label": "Store Owner"}):
        aud_res = client.post(
            "/api/v1/copilot/audio",
            headers={"Authorization": f"Bearer {owner_tok}"},
            data={"portal_scope": "store"},
            files={"audio": ("voice.webm", b"OggSfakeaudio", "audio/webm")},
        )
        assert aud_res.status_code == 200
        aj = aud_res.json()
        assert aj["transcript"] == "Check sales for Amina Mart today"
        tid = aj["thread_id"]

        up_res = client.post(
            "/api/v1/copilot/upload",
            headers={"Authorization": f"Bearer {owner_tok}"},
            data={"portal_scope": "store", "thread_id": str(tid), "caption": "Check this product photo"},
            files={"file": ("item.png", b"\x89PNG\r\n\x1a\nfakeimg", "image/png")},
        )
        assert up_res.status_code == 200
        assert up_res.json()["thread_id"] == tid

        ho_res = client.post(
            "/api/v1/copilot/wa-handoff",
            headers={"Authorization": f"Bearer {owner_tok}"},
            json={"thread_id": tid, "portal_scope": "store", "selected_business_id": 50},
        )
        assert ho_res.status_code == 200 and ho_res.json()["saved"] is True

        clr_res = client.delete(
            "/api/v1/copilot/threads",
            headers={"Authorization": f"Bearer {owner_tok}"},
        )
        assert clr_res.status_code == 200 and clr_res.json()["deleted_count"] == 1
        assert mem["threads"] == []

    # 3. Partner Clear All Chats enforces copilot session and wipes only caller threads
    partner_mem = {"threads": [{"id": 10, "actor_key": "partner:qidvent:9"}, {"id": 11, "actor_key": "partner:qidvent:88"}]}

    class _PartnerClearCur:
        def __init__(self):
            self._all = []

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=None):
            if "DELETE FROM whatsflow_copilot_threads WHERE actor_key = %s RETURNING id" in " ".join((sql or "").split()):
                ak = params[0]
                self._all = [(t["id"],) for t in partner_mem["threads"] if t["actor_key"] == ak]
                partner_mem["threads"] = [t for t in partner_mem["threads"] if t["actor_key"] != ak]

        def fetchall(self):
            return self._all

    class _PartnerClearConn:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def cursor(self):
            return _PartnerClearCur()

    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn", side_effect=lambda: _PartnerClearConn()), \
         patch("api._resolve_partner_config", return_value={"slug": "qidvent", "status": "active", "name": "Qidvent"}), \
         patch("api._verify_partner_widget_session_eligibility", return_value=("guest", None, True)):
        deny_res = client.delete("/api/v1/partners/qidvent/copilot/threads")
        assert deny_res.status_code == 403

    with patch("api.ensure_schema_updates"), \
         patch("api.get_conn", side_effect=lambda: _PartnerClearConn()), \
         patch("api._resolve_partner_config", return_value={"slug": "qidvent", "status": "active", "name": "Qidvent"}), \
         patch("api._verify_partner_widget_session_eligibility", return_value=("copilot", {"user_id": 9, "role_key": "owner"}, False)), \
         patch("api._partner_session_actor_key", return_value="partner:qidvent:9"):
        ok_res = client.delete("/api/v1/partners/qidvent/copilot/threads", headers={"x-partner-session": "tok"})
        assert ok_res.status_code == 200 and ok_res.json()["deleted_count"] == 1
        assert [t["id"] for t in partner_mem["threads"]] == [11]

    with patch("sales_agent.get_conn", side_effect=lambda: _PortalConn()):
        loaded_same = sa.load_active_wa_handoff_turns(50, "08099988777")
        loaded_other_biz = sa.load_active_wa_handoff_turns(99, "08099988777")
        assert len(loaded_same) >= 2 and loaded_other_biz == []

    # 4. Copilot replies strip repeated greetings and widget renders clickable + copyable relative links
    s1 = sa._strip_redundant_copilot_greeting(
        "Hello Jimoh Abdulquadri! You are currently on the Purchases page (`/purchases`).",
        "Explain this page to me",
    )
    assert s1 == "You are currently on the Purchases page (`/purchases`)."
    s2 = sa._strip_redundant_copilot_greeting(
        "Hello Jimoh Abdulquadri! \n\nTo change roles and permissions, open `/roles-permissions`.",
        "So, if I want to change the roles and permission, can you show me the page link?",
    )
    assert s2 == "To change roles and permissions, open `/roles-permissions`."
    s3 = sa._strip_redundant_copilot_greeting("Hello Jimoh! How can I help you today?", "hello")
    assert s3.startswith("Hello Jimoh!")
    assert "makeCopyBtn(fullUrl, isUser, 'Copy')" not in js
    assert "makeCopyBtn(raw, false, 'Copy reply')" in js
    assert "window.location.origin" in js

    # 5. Partner Copilot query tool and system rules explicitly advertise live branches & low_stock queries
    src_sa = open("sales_agent.py", encoding="utf-8").read()
    assert '"branches" or "stores"' in src_sa
    assert '"low_stock" or "stock" or "products"' in src_sa
    assert "metric_type='branches'" in src_sa

    # 6. Chatbox Settings exposes 4 notification sound presets saved cleanly per browser
    for token in ("Soft Pop", "Crystal Bell", "Warm Pebble", "Glass Drop", "wf-tone-picker", "soundPreset"):
        assert token in js

    # 7. Widget & Copilot audio endpoints preserve both image and document side-attachments
    assert "[prompt, types.Part.from_bytes(data=visual_bytes, mime_type=clean_vis_mime)]" in src_sa
    assert "GENERAL VISUAL ANALYSIS" in src_sa
    with patch("api.ensure_schema_updates"), \
         patch("api._resolve_widget_media_target", return_value=(1, "customer", "", True, "qidvent", {}, "guest", None)), \
         patch("api.transcribe_whatsapp_audio", return_value="Summarize this file and explain"), \
         patch("api.analyze_whatsapp_attachment", return_value="[File: guide.txt]\nQidvent Pricing Summary"), \
         patch("api.upload_to_cloudinary", return_value=None), \
         patch("api.handle_widget_chat", return_value={"reply": "Summary ready.", "suggestions": []}) as mock_hwc:
        doc_aud_res = client.post(
            "/api/v1/widget/audio",
            data={"mode": "platform", "partner_slug": "qidvent", "history": "[]", "caption": "Check section 1"},
            files=[
                ("audio", ("voice.webm", b"OggSfake", "audio/webm")),
                ("attachment", ("guide.txt", b"Qidvent Pricing Summary", "text/plain")),
            ],
        )
    assert doc_aud_res.status_code == 200 and doc_aud_res.json()["reply"] == "Summary ready."
    sent_prompt = mock_hwc.call_args[0][1]
    assert "[File: guide.txt]" in sent_prompt and "Check section 1" in sent_prompt and "[Voice Note]: Summarize this file and explain" in sent_prompt


def test_ai_observability_traces_admin_endpoints_and_sse_streaming():
    """Verify AI telemetry tracing, Super Admin observability endpoints, SSE streaming, GIN FTS schema, and evals module."""
    import auth as auth_mod
    import observability as obs
    import sales_agent as sa

    # 1. Telemetry helper extracts token metadata & AFC tool names safely
    fake_part_fc = type("P", (), {"function_call": type("FC", (), {"name": "list_my_stores_and_branches"})()})()
    fake_hist = [type("H", (), {"parts": [fake_part_fc]})()]
    fake_usage = type("U", (), {"prompt_token_count": 320, "candidates_token_count": 85, "total_token_count": 405})()
    fake_resp = type("R", (), {"usage_metadata": fake_usage, "automatic_function_calling_history": fake_hist, "text": "Done"})()

    telem = obs.extract_gemini_telemetry(fake_resp)
    assert telem == {
        "prompt_tokens": 320,
        "completion_tokens": 85,
        "total_tokens": 405,
        "tool_calls": ["list_my_stores_and_branches"],
    }
    assert obs.estimate_gemini_cost_usd("gemini-3.5-flash-lite", 1_000_000, 1_000_000) == 0.5

    # 2. _generate_with_retry_and_trace invokes generate_content and logs trace
    recorded = []
    with patch.object(sa.client.models, "generate_content", return_value=fake_resp), \
         patch("observability.record_ai_trace", side_effect=lambda **kw: recorded.append(kw) or True):
        out_r = sa._generate_with_retry_and_trace(
            ["gemini-3.5-flash-lite"],
            "Hello",
            system_instruction="Sys",
            business_id=26,
            partner_slug="qidvent",
            channel="widget",
            mode="platform",
            actor_tier="customer",
        )
    assert out_r is fake_resp
    assert len(recorded) == 1
    assert recorded[0]["status"] == "ok"
    assert recorded[0]["total_tokens"] == 405
    assert recorded[0]["tool_calls"] == ["list_my_stores_and_branches"]

    # 3. Super Admin auth guard & summary/prune endpoints
    owner_tok = auth_mod.create_user_token(7, "owner@store.test", "store_owner", "Store Owner")
    super_tok = auth_mod.create_user_token(1, "admin@whatsflow.test", "super_admin", "Super Admin")
    assert client.get("/api/v1/admin/ai-observability", headers={"Authorization": f"Bearer {owner_tok}"}).status_code == 403

    mock_summary = {
        "ok": True,
        "days": 7,
        "summary": {"total_requests": 12, "error_count": 1, "error_rate_pct": 8.33, "avg_latency_ms": 420, "p95_latency_ms": 910, "prompt_tokens": 3000, "completion_tokens": 800, "total_tokens": 3800, "estimated_cost_usd": 0.0011},
        "by_channel": [{"channel": "widget", "requests": 12, "errors": 1, "avg_latency_ms": 420, "total_tokens": 3800}],
        "by_business": [],
        "recent_traces": [],
    }
    with patch("routes.observability.fetch_ai_observability_summary", return_value=mock_summary):
        obs_res = client.get("/api/v1/admin/ai-observability?days=7", headers={"Authorization": f"Bearer {super_tok}"})
    assert obs_res.status_code == 200 and obs_res.json()["summary"]["total_requests"] == 12

    with patch("routes.observability.prune_ai_traces", return_value=5):
        pr_res = client.delete("/api/v1/admin/ai-observability/prune?older_than_days=30", headers={"Authorization": f"Bearer {super_tok}"})
    assert pr_res.status_code == 200 and pr_res.json()["deleted_count"] == 5

    # 4. SSE streaming endpoints emit status -> delta -> done frames and widget.js handles /stream + fallback
    with patch("api.widget_chat_reply", return_value={"reply": "Streaming works cleanly on WhatsFlow.", "suggestions": ["Compare plans"], "whatsapp_number": None}):
        s_res = client.post(
            "/api/v1/widget/chat/stream",
            json={"message": "How does streaming work?", "history": [], "mode": "platform"},
        )
    assert s_res.status_code == 200
    assert s_res.headers["content-type"].startswith("text/event-stream")
    assert "event: status" in s_res.text
    assert "event: delta" in s_res.text
    assert "event: done" in s_res.text
    assert "Streaming works cleanly on WhatsFlow." in s_res.text

    js = client.get("/embed/widget.js").text
    assert "reqEndpoint + '/stream'" in js
    assert "function sendJsonFallback()" in js

    # 5. GIN FTS index exists in db.py and evals.py exposes golden eval cases
    db_src = open("db.py", encoding="utf-8").read()
    assert "idx_wf_catalog_fts" in db_src and "whatsflow_ai_traces" in db_src
    import evals
    assert set(evals.EVAL_CASES.keys()) >= {"greeting_and_links", "branches_tool_usage", "rbac_refusal", "multimodal_analysis"}


def test_product_word_boundary_scoped_store_followup_and_guest_pushback():
    """Verify short tokens skip substring noise ('Bulberry'), avg_price works, 'list the stores' stays product-scoped, and guest pushback blocks onboarding bias."""
    import sales_agent as sa
    from unittest.mock import MagicMock

    # 1. Word-boundary search: 'bulb' must NOT match 'Bulberry Sticker'
    catalog_rows = [
        {"id": 1, "name": "04 Bulb", "selling_price": 9100},
        {"id": 2, "name": "C6 Bulb H11", "selling_price": 4500},
        {"id": 3, "name": "Bulberry Sticker", "selling_price": 6100},
    ]
    bulb_hits = sa._rank_catalog_rows_by_tokens(catalog_rows, ["bulb"], require_all=True)
    assert [r["name"] for r in bulb_hits] == ["04 Bulb", "C6 Bulb H11"]

    # 2. Price summary computes min, max, and average accurately
    summary = sa._summarize_product_price_range(bulb_hits)
    assert summary == {"count": 2, "min_price": 4500.0, "max_price": 9100.0, "avg_price": 6800.0}

    # 3. Scoped 'list the stores' detection vs explicit 'list all stores'
    bulb_history = [
        {"role": "user", "content": "average price for the bulb"},
        {"role": "assistant", "content": "Various bulb types are available across stores with prices ranging from 4,500 NGN to 9,100 NGN."},
    ]
    is_scoped, scoped_hint = sa._resolve_scoped_product_store_followup("list the stores", bulb_history)
    assert is_scoped is True and "bulb" in scoped_hint.lower()

    is_explicit_all, _ = sa._resolve_scoped_product_store_followup("list all stores on Qidvent", bulb_history)
    assert is_explicit_all is False

    # 4. When scoped, _build_platform_store_tools omits full-directory list_registered_partner_stores tool
    scoped_tools = sa._build_platform_store_tools("qidvent", allow_full_store_dump=False)
    scoped_names = {getattr(t, "__name__", "") for t in scoped_tools}
    assert "list_registered_partner_stores" not in scoped_names
    assert "search_all_public_stores_products" in scoped_names

    # 5. Cross-store search attaches store_industry & avg_price while skipping 'Bulberry Sticker'
    search_fn = next(t for t in scoped_tools if getattr(t, "__name__", "") == "search_all_public_stores_products")
    store_stub = [{
        "id": 39,
        "name": "Jim Marof Automobile Hub",
        "store_code": "JIMMAROF1",
        "industry": "automotive",
        "what_they_do": "Auto parts and car lighting store",
        "live_api_key": "",
        "live_api_auth_type": "x_api_key",
        "live_api_auth_header": "",
        "live_api_sources": [{"name": "products", "url": "https://qidvent.com/api/products", "public_read": True}],
    }]
    with patch("sales_agent._search_public_partner_stores", return_value=store_stub), \
         patch("sales_agent.fetch_live_business_data", return_value={"ok": True, "items": catalog_rows}), \
         patch("sales_agent.search_business_catalog", return_value=[]):
        out = search_fn("bulb")
    assert out["found"] is True
    assert out["price_range"]["avg_price"] == 6800.0
    assert out["matched_stores"][0]["store_industry"] == "automotive"
    assert [p["name"] for p in out["matched_stores"][0]["products"]] == ["04 Bulb", "C6 Bulb H11"]

    # 6. Guest pushback and Store Finder closings filter out false owner/login pills
    _, push_sugs = sa._extract_and_build_widget_suggestions(
        "Did I tell you that I have a store with you?",
        "No, you didn't, my apologies for assuming that!\n[SUGGESTIONS: Sign in to my store | How to add branches | View software plans]",
        explorer_mode=True,
        is_platform_bot=True,
        brand_name="Qidvent",
    )
    assert all("sign in" not in p.lower() and "branch" not in p.lower() and "plan" not in p.lower() for p in push_sugs)

    # 7. End-to-end handle_widget_chat enforces scoped tool lock, image follow-up rule, and guest pushback rule
    captured_calls: list[dict] = []

    def _fake_trace(models, contents, **kwargs):
        captured_calls.append({"contents": contents, **kwargs})
        return MagicMock(text="Jim Marof Automobile Hub carries those bulbs.")

    plat_row = (
        26, "Qidvent Platform AI", "software_saas", "Welcome!", "friendly_lagos", "", "Lina", "Overview",
        "", "", "", "", "Admin", True, "QIDVENT", "x_api_key", "", "", "", "qidvent",
    )
    with patch("sales_agent.get_conn") as mock_sa_conn, \
         patch("sales_agent._load_platform_bot_policy", return_value={"allowed_perms": {"share_public_stores", "share_support_contact"}, "ai_tone": "friendly_lagos", "hidden_rules": []}), \
         patch("sales_agent._resolve_active_conversation_focus", return_value=None), \
         patch("sales_agent._load_partner_public_profile", return_value={}), \
         patch("sales_agent.search_business_catalog", return_value=[]), \
         patch("sales_agent._generate_with_retry_and_trace", side_effect=_fake_trace):
        mock_sa_cur = mock_sa_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_sa_cur.fetchone.return_value = plat_row
        mock_sa_cur.fetchall.return_value = []
        sa.handle_widget_chat(26, "list the stores", bulb_history, caller_role="customer", explorer_mode=True)

    assert len(captured_calls) == 1
    call = captured_calls[0]
    tool_names = {getattr(t, "__name__", "") for t in (call.get("tools") or [])}
    assert "list_registered_partner_stores" not in tool_names
    assert "search_all_public_stores_products" in tool_names
    assert "ACTIVE PRODUCT FOLLOW-UP LOCK" in str(call["contents"])
    assert "GUEST VISITOR IDENTITY & NO FALSE CONFIRMATION RULE" in (call.get("system_instruction") or "")
    assert "IMAGE FOLLOW-UP PRICING RULE" in (call.get("system_instruction") or "")


def test_catalog_pagination_max_100_non_overlapping_and_no_exact_total_privacy():
    """Verify public catalog browsing pages cleanly (max 100, non-overlapping), multi-page cache loads >200 items, and exact store totals are never leaked."""
    import sales_agent as sa
    from unittest.mock import MagicMock

    # 1. Generate 250 unique catalog items (exceeding legacy 200 cap)
    all_250 = [
        {"id": i + 1, "name": f"Product Item {i + 1:03d}", "selling_price": 1000 + i}
        for i in range(250)
    ]

    # 2. Paginate slice helper: initial 20, next batch up to 100 (even if asked for 500), never repeating and never leaking 250/703 total
    assert sa._catalog_scale_word(1200, True) == "thousands"
    assert sa._catalog_scale_word(703, True) == "hundreds"

    store_703 = [{
        "id": 39,
        "name": "Jim Marof Automobile Hub",
        "store_code": "JIMMAROF1",
        "industry": "automotive",
        "what_they_do": "Auto parts hub",
        "live_api_key": "",
        "live_api_auth_type": "x_api_key",
        "live_api_auth_header": "",
        "live_api_sources": [{"name": "products", "url": "https://qidvent.com/api/products", "public_read": True}],
    }]

    tools = sa._build_platform_store_tools("qidvent")
    search_pub = next(t for t in tools if getattr(t, "__name__", "") == "search_public_store_products")

    with patch("sales_agent._search_public_partner_stores", return_value=store_703), \
         patch("sales_agent.fetch_live_business_data", return_value={"ok": True, "items": all_250, "total": 703}), \
         patch("sales_agent.search_business_catalog", return_value=[]):
        # First browse returns 20 items and conceals exact 703 total behind catalog_scale='hundreds'
        page1 = search_pub("Jim Marof Automobile Hub", "")
        # 'all?' / next batch caps strictly at 100 and skips first 20 items cleanly
        page2 = search_pub("Jim Marof Automobile Hub", "", offset=20, page_size=500)
        page3 = search_pub("Jim Marof Automobile Hub", "", offset=120, page_size=100)
        page4 = search_pub("Jim Marof Automobile Hub", "", offset=220, page_size=100)

    assert len(page1["products"]) == 20
    assert page1["products"][0]["name"] == "Product Item 001"
    assert page1["has_more"] is True and page1["next_offset"] == 20
    assert page1["catalog_scale"] == "hundreds"
    assert "703" not in json.dumps(page1) and "total" not in " ".join(page1.keys()).lower()

    assert len(page2["products"]) == 100
    assert page2["products"][0]["name"] == "Product Item 021"
    assert page2["products"][-1]["name"] == "Product Item 120"
    assert page2["next_offset"] == 120
    assert set(p["name"] for p in page1["products"]).isdisjoint(p["name"] for p in page2["products"])

    assert len(page3["products"]) == 100 and page3["products"][0]["name"] == "Product Item 121"
    assert len(page4["products"]) == 30 and page4["has_more"] is True  # total=703 internally reported

    # 3. Multi-page catalog loader fetches beyond 200 items across offset pages and stops on duplicates
    def _paged_fetch(url, key, params=None, **kwargs):
        off = int((params or {}).get("offset") or 0)
        chunk = all_250[off : off + 200]
        return {"ok": True, "configured": True, "items": chunk, "total": 250}

    with patch("sales_agent.fetch_live_business_data", side_effect=_paged_fetch):
        snap = sa._fetch_cached_public_catalog_rows("https://qidvent.com/api/products", "k", "products")
    assert snap["ok"] is True and len(snap["items"]) == 250 and snap["known_total"] == 250

    # Non-paginating partner returning duplicate items breaks cleanly after page 2 without infinite loop
    dup_calls = []

    def _dup_fetch(url, key, params=None, **kwargs):
        dup_calls.append(params)
        return {"ok": True, "configured": True, "items": all_250[:200]}

    with patch("sales_agent.fetch_live_business_data", side_effect=_dup_fetch):
        snap_dup = sa._fetch_cached_public_catalog_rows("https://qidvent.com/api/products", "k", "products")
    assert len(dup_calls) == 2 and len(snap_dup["items"]) == 200

    # 4. System prompt enforces 'some of the products', no exact count disclosure, and no WhatsApp CTA on privacy refusals
    captured_sys: list[str] = []

    def _cap_trace(models, contents, **kwargs):
        captured_sys.append(kwargs.get("system_instruction") or "")
        return MagicMock(text="Here are some of the products available at Jim Marof Automobile Hub.")

    plat_row = (
        26, "Qidvent Platform AI", "software_saas", "Welcome!", "friendly_lagos", "", "Lina", "Overview",
        "", "", "", "", "Admin", True, "QIDVENT", "x_api_key", "", "", "", "qidvent",
    )
    with patch("sales_agent.get_conn") as mock_sa_conn, \
         patch("sales_agent._load_platform_bot_policy", return_value={"allowed_perms": {"share_public_stores", "share_support_contact"}, "ai_tone": "friendly_lagos", "hidden_rules": []}), \
         patch("sales_agent._resolve_active_conversation_focus", return_value=None), \
         patch("sales_agent._load_partner_public_profile", return_value={}), \
         patch("sales_agent.search_business_catalog", return_value=[]), \
         patch("sales_agent._generate_with_retry_and_trace", side_effect=_cap_trace):
        mock_sa_cur = mock_sa_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        mock_sa_cur.fetchone.return_value = plat_row
        mock_sa_cur.fetchall.return_value = []
        sa.handle_widget_chat(26, "How many products does Jim Marof have?", [], caller_role="customer", explorer_mode=True)

    sys_txt = captured_sys[0]
    assert "Here are some of the products..." in sys_txt
    assert "due to store privacy policy" in sys_txt.lower()
    assert "contact support" in sys_txt.lower()
    assert "do not tell them to chat on whatsapp" in sys_txt.lower()
    assert "privacy policy refusals" in sys_txt.lower()






























