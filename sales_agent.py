import os
import time
import httpx
import psycopg2
from dotenv import load_dotenv
from google import genai
from google.genai import types
from catalog_rag import search_business_catalog

load_dotenv()
client = genai.Client()
DB_URL = os.environ["DATABASE_URL"]
PAYSTACK_SECRET_KEY = os.getenv("PAYSTACK_SECRET_KEY", "").strip()
GEN_MODEL = "gemini-3.5-flash-lite"

TONE_INSTRUCTIONS = {
    "friendly_lagos": (
        "Use a warm, helpful, upbeat conversational tone suited for busy Lagos/African SME customers. "
        "Be polite, clear, and approachable without slang overload."
    ),
    "formal": (
        "Use a polished, courteous, corporate English tone appropriate for B2B clients, clinics, and enterprise brands."
    ),
    "concise": (
        "Be ultra-brief and straight to the point (1 to 2 short sentences max). Give exact prices and next steps immediately."
    ),
    "luxury": (
        "Use a refined, attentive boutique concierge tone that makes the customer feel valued and prioritized."
    ),
}


def get_business(business_id: int) -> dict | None:
    with psycopg2.connect(DB_URL) as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, name, industry, welcome_message, COALESCE(ai_tone, 'friendly_lagos'), escalation_phone
            FROM whatsflow_businesses
            WHERE id = %s
            """,
            (business_id,),
        )
        row = cur.fetchone()
    if not row:
        return None
    return {
        "id": row[0],
        "name": row[1],
        "industry": row[2],
        "welcome_message": row[3],
        "ai_tone": row[4],
        "escalation_phone": row[5],
    }


def get_recent_messages(business_id: int, customer_phone: str, limit: int = 8) -> list[dict]:
    sql = """
        SELECT role, content, created_at
        FROM whatsflow_messages
        WHERE business_id = %s AND customer_phone = %s
        ORDER BY created_at DESC
        LIMIT %s
    """
    with psycopg2.connect(DB_URL) as conn, conn.cursor() as cur:
        cur.execute(sql, (business_id, customer_phone, limit))
        rows = cur.fetchall()
    return [
        {"role": r[0], "content": r[1], "created_at": r[2].isoformat() if r[2] else None}
        for r in reversed(rows)
    ]


def get_customer_recent_orders(business_id: int, customer_phone: str, limit: int = 5) -> list[dict]:
    sql = """
        SELECT id, customer_name, item_summary, amount_ngn, payment_status, created_at
        FROM whatsflow_orders
        WHERE business_id = %s AND customer_phone = %s
        ORDER BY created_at DESC
        LIMIT %s
    """
    with psycopg2.connect(DB_URL) as conn, conn.cursor() as cur:
        cur.execute(sql, (business_id, customer_phone, limit))
        rows = cur.fetchall()
    return [
        {
            "order_id": r[0],
            "customer_name": r[1],
            "item_summary": r[2],
            "amount_ngn": float(r[3]) if r[3] is not None else 0.0,
            "payment_status": r[4],
            "created_at": r[5].isoformat() if r[5] else None,
        }
        for r in rows
    ]


def save_message(business_id: int, customer_phone: str, role: str, content: str) -> str | None:
    sql = """
        INSERT INTO whatsflow_messages (business_id, customer_phone, role, content)
        VALUES (%s, %s, %s, %s)
        RETURNING created_at
    """
    with psycopg2.connect(DB_URL) as conn, conn.cursor() as cur:
        cur.execute(sql, (business_id, customer_phone, role, content))
        row = cur.fetchone()
    return row[0].isoformat() if row and row[0] else None


def create_paystack_link(
    email: str,
    amount_ngn: float,
    reference_note: str,
    order_id: int,
    business_id: int,
) -> str | None:
    if not PAYSTACK_SECRET_KEY or amount_ngn <= 0:
        return None
    reference = f"WF-{business_id}-{order_id}-{int(time.time())}"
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
    headers = {"Authorization": f"Bearer {PAYSTACK_SECRET_KEY}", "Content-Type": "application/json"}
    try:
        res = httpx.post("https://api.paystack.co/transaction/initialize", json=payload, headers=headers, timeout=15)
        data = res.json()
        if res.status_code == 200 and data.get("status"):
            return data["data"]["authorization_url"]
    except Exception:
        return None
    return None


def handle_whatsapp_message(business_id: int, customer_phone: str, incoming_text: str) -> dict:
    business = get_business(business_id)
    if not business:
        raise ValueError(f"Business ID {business_id} not found.")

    history = get_recent_messages(business_id, customer_phone, limit=8)
    recent_orders = get_customer_recent_orders(business_id, customer_phone, limit=5)
    catalog_matches = search_business_catalog(business_id, incoming_text, top_k=4)

    catalog_context = "\n".join(f"- {m['content']}" for m in catalog_matches) or "No catalog items uploaded yet."
    history_text = "\n".join(f"{m['role'].upper()}: {m['content']}" for m in history) or "None yet."
    orders_text = (
        "\n".join(
            f"- Order #{o['order_id']}: {o['item_summary']} | NGN {o['amount_ngn']:,.0f} | status={o['payment_status']} | customer={o['customer_name']}"
            for o in recent_orders
        )
        or "None yet."
    )

    captured_order: dict | None = None

    def create_order(customer_name: str, item_summary: str, amount_ngn: float) -> dict:
        """Create and save a NEW confirmed customer order in the database. NEVER call this for polite closings like 'thanks', 'alright', or 'ok', and NEVER call it if an identical pending order already exists for this customer unless they explicitly ask for a second additional order."""
        nonlocal captured_order

        # Hard backend duplicate guard: block duplicate pending order for same customer & amount within 10 minutes
        dup_sql = """
            SELECT id, customer_name, item_summary, amount_ngn, payment_status, payment_url
            FROM whatsflow_orders
            WHERE business_id = %s
              AND customer_phone = %s
              AND payment_status = 'pending'
              AND amount_ngn = %s
              AND created_at >= NOW() - INTERVAL '10 minutes'
            ORDER BY created_at DESC
            LIMIT 1
        """
        with psycopg2.connect(DB_URL) as conn, conn.cursor() as cur:
            cur.execute(dup_sql, (business_id, customer_phone, amount_ngn))
            existing = cur.fetchone()

        if existing:
            return {
                "order_id": existing[0],
                "customer_name": existing[1],
                "item_summary": existing[2],
                "amount_ngn": float(existing[3]),
                "payment_status": existing[4],
                "payment_url": existing[5],
                "already_exists": True,
            }

        insert_sql = """
            INSERT INTO whatsflow_orders (business_id, customer_phone, customer_name, item_summary, amount_ngn, payment_status, payment_url)
            VALUES (%s, %s, %s, %s, %s, 'pending', NULL)
            RETURNING id
        """
        with psycopg2.connect(DB_URL) as conn, conn.cursor() as cur:
            cur.execute(insert_sql, (business_id, customer_phone, customer_name, item_summary, amount_ngn))
            order_id = cur.fetchone()[0]

        clean_digits = "".join(ch for ch in customer_phone if ch.isdigit()) or "customer"
        customer_email = f"{clean_digits}@whatsflow.local"
        payment_url = create_paystack_link(
            email=customer_email,
            amount_ngn=amount_ngn,
            reference_note=item_summary,
            order_id=order_id,
            business_id=business_id,
        )

        if payment_url:
            with psycopg2.connect(DB_URL) as conn, conn.cursor() as cur:
                cur.execute("UPDATE whatsflow_orders SET payment_url = %s WHERE id = %s", (payment_url, order_id))

        captured_order = {
            "order_id": order_id,
            "customer_name": customer_name,
            "item_summary": item_summary,
            "amount_ngn": float(amount_ngn),
            "payment_status": "pending",
            "payment_url": payment_url,
        }
        print(f"[ORDER CAPTURED] #{order_id} | {customer_name} | {item_summary} | NGN {amount_ngn}")
        return captured_order

    tone_style = TONE_INSTRUCTIONS.get(business["ai_tone"], TONE_INSTRUCTIONS["friendly_lagos"])
    escalation_rule = (
        f"If the customer asks to speak to a human, reports a complaint, or asks something outside the catalog, "
        f"apologize politely and share the direct support line: {business['escalation_phone']}."
        if business.get("escalation_phone")
        else "If the customer asks to speak to a human or reports a serious issue, reassure them that a team member will step in on this chat shortly."
    )

    system_instruction = (
        f"You are a WhatsApp sales assistant for {business['name']} ({business['industry']}). "
        f"TONE: {tone_style} "
        "Keep replies short and WhatsApp-friendly (2 to 4 short sentences max). "
        "ONLY quote prices, stock, delivery fees, and policies found in the BUSINESS CATALOG below. "
        "Never invent prices or products not in the catalog. "
        "Always check EXISTING CUSTOMER ORDERS before acting. "
        f"{escalation_rule} "
        "STRICT ORDER RULES: "
        "1) NEVER call create_order when the customer is just saying 'thanks', 'alright', 'ok', 'noted', 'goodbye', or asking about an order that already exists. "
        "2) Only call create_order when the customer is explicitly confirming a NEW purchase and has provided their name. "
        "3) If an order is already in EXISTING CUSTOMER ORDERS, simply refer to that existing order ID and do not log it again unless they clearly ask to buy an extra separate item. "
        "4) If create_order returns a payment_url, share it clearly. If payment_url is null, confirm the order ID is logged and a team member will send payment details shortly."
    )

    prompt = (
        f"BUSINESS CATALOG:\n{catalog_context}\n\n"
        f"EXISTING CUSTOMER ORDERS:\n{orders_text}\n\n"
        f"RECENT CHAT HISTORY:\n{history_text}\n\n"
        f"LATEST CUSTOMER MESSAGE:\n{incoming_text}"
    )

    response = client.models.generate_content(
        model=GEN_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=system_instruction,
            tools=[create_order],
            temperature=0.1,
        ),
    )

    reply_text = (response.text or "").strip()
    save_message(business_id, customer_phone, "user", incoming_text)
    reply_timestamp = save_message(business_id, customer_phone, "assistant", reply_text)

    return {
        "business_id": business_id,
        "customer_phone": customer_phone,
        "reply": reply_text,
        "created_at": reply_timestamp,
        "order_created": captured_order,
    }


if __name__ == "__main__":
    test_phone = "+2348099990001"
    turn1 = handle_whatsapp_message(1, test_phone, "Alright thanks!")
    print("REPLY:", turn1["reply"])
    print("ORDER CREATED:", turn1["order_created"])
