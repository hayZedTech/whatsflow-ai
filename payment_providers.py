import os
import secrets
import time
import httpx
from dotenv import load_dotenv

load_dotenv()


def create_paystack_link(
    email: str,
    amount_ngn: float,
    reference_note: str,
    order_id: int,
    business_id: int,
) -> str | None:
    secret = os.getenv("PAYSTACK_SECRET_KEY", "").strip()
    if not secret or amount_ngn <= 0:
        return None
    reference = f"WF-{business_id}-{order_id}-{int(time.time())}-{secrets.token_hex(3)}"
    payload = {
        "email": email,
        "amount": int(round(amount_ngn * 100)),  # Paystack expects kobo
        "reference": reference,
        "metadata": {
            "order_id": order_id,
            "business_id": business_id,
            "custom_fields": [{"display_name": "Order", "variable_name": "order", "value": reference_note}],
        },
    }
    headers = {"Authorization": f"Bearer {secret}", "Content-Type": "application/json"}
    try:
        res = httpx.post("https://api.paystack.co/transaction/initialize", json=payload, headers=headers, timeout=15)
        data = res.json()
        if res.status_code == 200 and data.get("status"):
            return data["data"]["authorization_url"]
        print(f"[PAYSTACK INIT FAILED] status={res.status_code} msg={data.get('message')}")
    except Exception as exc:
        print(f"[PAYSTACK INIT EXCEPTION] {exc}")
        return None
    return None


def create_flutterwave_link(
    email: str,
    customer_name: str,
    amount_ngn: float,
    reference_note: str,
    order_id: int,
    business_id: int,
) -> str | None:
    secret = os.getenv("FLUTTERWAVE_SECRET_KEY", "").strip()
    if not secret or amount_ngn <= 0:
        return None
    tx_ref = f"WF-{business_id}-{order_id}-{int(time.time())}-{secrets.token_hex(3)}"
    redirect_url = os.getenv("PAYMENT_REDIRECT_URL", "https://whatsflow-ai-auto.vercel.app")
    payload = {
        "tx_ref": tx_ref,
        "amount": float(amount_ngn),
        "currency": "NGN",
        "redirect_url": redirect_url,
        "customer": {"email": email, "name": customer_name or "WhatsApp Customer"},
        "meta": {"order_id": order_id, "business_id": business_id},
        "customizations": {"title": "WhatsFlow AI Order Payment", "description": reference_note[:100]},
    }
    headers = {"Authorization": f"Bearer {secret}", "Content-Type": "application/json"}
    try:
        res = httpx.post("https://api.flutterwave.com/v3/payments", json=payload, headers=headers, timeout=15)
        data = res.json()
        if res.status_code == 200 and data.get("status") == "success":
            return data["data"]["link"]
        print(f"[FLUTTERWAVE INIT FAILED] status={res.status_code} msg={data.get('message')}")
    except Exception as exc:
        print(f"[FLUTTERWAVE INIT EXCEPTION] {exc}")
        return None
    return None


def build_payment_options(
    payment_mode: str,
    bank_details: str | None,
    email: str,
    customer_name: str,
    amount_ngn: float,
    item_summary: str,
    order_id: int,
    business_id: int,
) -> dict:
    """
    Flexible multi-payment router supporting:
    - bank_transfer
    - paystack
    - flutterwave
    - paystack_and_transfer
    - cash_on_delivery
    """
    mode = (payment_mode or "bank_transfer").strip().lower()
    bank_info = (bank_details or "").strip()

    if mode == "cash_on_delivery":
        return {
            "payment_method": "cash_on_delivery",
            "payment_url": None,
            "instructions": "Pay on Delivery (Cash or POS when our rider arrives).",
        }

    if mode == "flutterwave":
        url = create_flutterwave_link(email, customer_name, amount_ngn, item_summary, order_id, business_id)
        if url:
            return {
                "payment_method": "flutterwave",
                "payment_url": url,
                "instructions": f"Pay securely online via Flutterwave: {url}",
            }
        return {
            "payment_method": "flutterwave",
            "payment_url": None,
            "instructions": "Order logged! A team member will send your Flutterwave payment link shortly.",
        }

    if mode == "paystack":
        url = create_paystack_link(email, amount_ngn, item_summary, order_id, business_id)
        if url:
            return {
                "payment_method": "paystack",
                "payment_url": url,
                "instructions": f"Pay securely online via Paystack: {url}",
            }
        return {
            "payment_method": "paystack",
            "payment_url": None,
            "instructions": "Order logged! A team member will send your Paystack payment link shortly.",
        }

    if mode == "paystack_and_transfer":
        url = create_paystack_link(email, amount_ngn, item_summary, order_id, business_id)
        parts = []
        if url:
            parts.append(f"Pay online via Paystack: {url}")
        if bank_info:
            parts.append(f"Or pay via Bank Transfer: {bank_info} (reply with your transfer receipt once sent).")
        if not parts:
            parts.append("Order logged! A team member will share payment details shortly.")
        return {
            "payment_method": "paystack_and_transfer",
            "payment_url": url,
            "instructions": " ".join(parts),
        }

    # Default: bank_transfer
    if bank_info:
        return {
            "payment_method": "bank_transfer",
            "payment_url": None,
            "instructions": f"Please transfer to: {bank_info}. Send your payment receipt here once done so we confirm immediately.",
        }
    return {
        "payment_method": "bank_transfer",
        "payment_url": None,
        "instructions": "Order logged! A team member will send our bank transfer account details shortly.",
    }


def create_voice_topup_link(
    provider: str,
    email: str,
    amount_ngn: float,
    minutes: int,
    reference: str,
    topup_id: int,
    business_id: int,
) -> str | None:
    """Initialize a Paystack or Flutterwave checkout session for Voice AI minute top-ups."""
    clean_provider = (provider or "paystack").strip().lower()
    if clean_provider == "flutterwave":
        secret = os.getenv("FLUTTERWAVE_SECRET_KEY", "").strip()
        if not secret or amount_ngn <= 0:
            return None
        redirect_url = os.getenv("PAYMENT_REDIRECT_URL", "https://whatsflow-ai-auto.vercel.app")
        payload = {
            "tx_ref": reference,
            "amount": float(amount_ngn),
            "currency": "NGN",
            "redirect_url": redirect_url,
            "customer": {"email": email, "name": f"WhatsFlow Business #{business_id}"},
            "meta": {"topup_id": topup_id, "business_id": business_id, "minutes": minutes},
            "customizations": {
                "title": "WhatsFlow Voice AI Minutes Top-Up",
                "description": f"{minutes} Voice AI Minutes Pack",
            },
        }
        headers = {"Authorization": f"Bearer {secret}", "Content-Type": "application/json"}
        try:
            res = httpx.post("https://api.flutterwave.com/v3/payments", json=payload, headers=headers, timeout=15)
            data = res.json()
            if res.status_code == 200 and data.get("status") == "success":
                return data["data"]["link"]
            print(f"[FLUTTERWAVE TOPUP FAILED] status={res.status_code} msg={data.get('message')}")
        except Exception as exc:
            print(f"[FLUTTERWAVE TOPUP EXCEPTION] {exc}")
            return None
        return None

    secret = os.getenv("PAYSTACK_SECRET_KEY", "").strip()
    if not secret or amount_ngn <= 0:
        return None
    payload = {
        "email": email,
        "amount": int(round(amount_ngn * 100)),
        "reference": reference,
        "metadata": {
            "topup_id": topup_id,
            "business_id": business_id,
            "minutes": minutes,
            "custom_fields": [
                {"display_name": "Voice Pack", "variable_name": "voice_pack", "value": f"{minutes} mins"}
            ],
        },
    }
    headers = {"Authorization": f"Bearer {secret}", "Content-Type": "application/json"}
    try:
        res = httpx.post("https://api.paystack.co/transaction/initialize", json=payload, headers=headers, timeout=15)
        data = res.json()
        if res.status_code == 200 and data.get("status"):
            return data["data"]["authorization_url"]
        print(f"[PAYSTACK TOPUP FAILED] status={res.status_code} msg={data.get('message')}")
    except Exception as exc:
        print(f"[PAYSTACK TOPUP EXCEPTION] {exc}")
        return None
    return None
