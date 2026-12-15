import io
import io
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dotenv import load_dotenv
from google import genai
from google.genai import types
import psycopg2
from pypdf import PdfReader
from catalog_rag import search_business_catalog
from db import ensure_schema_updates, get_conn, normalize_phone
from payment_providers import build_payment_options

load_dotenv()
client = genai.Client()
GEN_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
FALLBACK_MODELS = ["gemini-2.5-flash", "gemini-2.5-flash-lite"]

TONE_INSTRUCTIONS = {
    "friendly_lagos": (
        "Use a warm, helpful, approachable conversational tone suited for modern retail and service businesses. "
        "You may use at most 1 natural emoji only when it genuinely fits a warm moment, never on every message."
    ),
    "playful": (
        "Use a witty, lighthearted, and genuinely funny conversational tone that makes customers smile while staying helpful and accurate. "
        "You may use 1 expressive emoji when it fits a fun or friendly moment, never spamming multiple emojis."
    ),
    "informal": (
        "Use a relaxed, casual, everyday texting tone like a real person chatting on WhatsApp. Keep it natural and unscripted. "
        "You may occasionally use 1 casual emoji when it fits naturally."
    ),
    "formal": (
        "Use a polished, courteous, corporate English tone appropriate for B2B clients, clinics, and enterprise brands. Do not use emojis."
    ),
    "concise": (
        "Be ultra-brief and straight to the point (1 to 2 short sentences max). Give exact prices and next steps immediately. Do not use emojis."
    ),
    "luxury": (
        "Use a refined, attentive boutique concierge tone that makes the customer feel valued and prioritized. Use at most 1 subtle emoji rarely."
    ),
}


def get_business(business_id: int) -> dict | None:
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, name, industry, welcome_message,
                   COALESCE(ai_tone, 'friendly_lagos'), escalation_phone,
                   COALESCE(payment_mode, 'bank_transfer'), bank_details,
                   COALESCE(assistant_name, ''), COALESCE(business_summary, '')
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
        "payment_mode": row[6],
        "bank_details": row[7],
        "assistant_name": row[8],
        "business_summary": row[9],
    }


def get_chat_context(business_id: int, customer_phone: str, msg_limit: int = 8, order_limit: int = 5) -> tuple[dict | None, list[dict], list[dict]]:
    """Fetch business profile, recent messages, and recent orders on a single pooled connection."""
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, name, industry, welcome_message,
                   COALESCE(ai_tone, 'friendly_lagos'), escalation_phone,
                   COALESCE(payment_mode, 'bank_transfer'), bank_details,
                   COALESCE(assistant_name, ''), COALESCE(business_summary, ''),
                   COALESCE(whatsapp_phone_id, ''),
                   COALESCE(escalation_stages, 'serious_buyer,urgent_or_complaint,human_requested')
            FROM whatsflow_businesses
            WHERE id = %s
            """,
            (business_id,),
        )
        b_row = cur.fetchone()
        if not b_row:
            return None, [], []

        business = {
            "id": b_row[0],
            "name": b_row[1],
            "industry": b_row[2],
            "welcome_message": b_row[3],
            "ai_tone": b_row[4],
            "escalation_phone": b_row[5],
            "payment_mode": b_row[6],
            "bank_details": b_row[7],
            "assistant_name": b_row[8],
            "business_summary": b_row[9],
            "whatsapp_phone_id": b_row[10],
            "escalation_stages": b_row[11],
        }

        cur.execute(
            """
            SELECT role, content, created_at
            FROM whatsflow_messages
            WHERE business_id = %s AND customer_phone = %s AND deleted_at IS NULL
            ORDER BY created_at DESC, id DESC
            LIMIT %s
            """,
            (business_id, customer_phone, msg_limit),
        )
        msg_rows = cur.fetchall()
        history = [
            {"role": r[0], "content": r[1], "created_at": r[2].isoformat() if r[2] else None}
            for r in reversed(msg_rows)
        ]

        cur.execute(
            """
            SELECT id, customer_name, item_summary, amount_ngn, payment_status, COALESCE(payment_method, 'bank_transfer'), created_at
            FROM whatsflow_orders
            WHERE business_id = %s AND customer_phone = %s AND deleted_at IS NULL
            ORDER BY created_at DESC, id DESC
            LIMIT %s
            """,
            (business_id, customer_phone, order_limit),
        )
        order_rows = cur.fetchall()
        recent_orders = [
            {
                "order_id": r[0],
                "customer_name": r[1],
                "item_summary": r[2],
                "amount_ngn": float(r[3]) if r[3] is not None else 0.0,
                "payment_status": r[4],
                "payment_method": r[5],
                "created_at": r[6].isoformat() if r[6] else None,
            }
            for r in order_rows
        ]
    return business, history, recent_orders


def save_message(
    business_id: int,
    customer_phone: str,
    role: str,
    content: str,
    media_data: bytes | None = None,
    media_mime: str | None = None,
    media_url: str | None = None,
    media_name: str | None = None,
) -> str | None:
    ensure_schema_updates()
    norm_phone = normalize_phone(customer_phone)
    sql = """
        INSERT INTO whatsflow_messages (business_id, customer_phone, role, content, media_data, media_mime, media_url, media_name)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING created_at
    """
    keep_bytes = media_data if (media_data and not media_url) else None
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            sql,
            (
                business_id,
                norm_phone,
                role,
                content,
                psycopg2.Binary(keep_bytes) if keep_bytes else None,
                media_mime if (media_data or media_url) else None,
                media_url,
                media_name,
            ),
        )
        row = cur.fetchone()
    return row[0].isoformat() if row and row[0] else None


def save_conversation_turn(
    business_id: int,
    customer_phone: str,
    user_text: str,
    assistant_text: str,
    media_data: bytes | None = None,
    media_mime: str | None = None,
    media_url: str | None = None,
    media_name: str | None = None,
) -> str | None:
    """Save both user and assistant messages in one pooled DB roundtrip."""
    ensure_schema_updates()
    norm_phone = normalize_phone(customer_phone)
    sql = """
        INSERT INTO whatsflow_messages (business_id, customer_phone, role, content, media_data, media_mime, media_url, media_name)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING id, created_at
    """
    keep_bytes = media_data if (media_data and not media_url) else None
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            sql,
            (
                business_id,
                norm_phone,
                "user",
                user_text,
                psycopg2.Binary(keep_bytes) if keep_bytes else None,
                media_mime if (media_data or media_url) else None,
                media_url,
                media_name,
            ),
        )
        cur.execute(sql, (business_id, norm_phone, "assistant", assistant_text, None, None, None, None))
        row = cur.fetchone()
    return row[1].isoformat() if row and row[1] else None


def _is_transient_ai_error(exc: Exception) -> bool:
    msg = str(exc).upper()
    return any(tok in msg for tok in ("503", "UNAVAILABLE", "429", "RESOURCE_EXHAUSTED", "DEADLINE_EXCEEDED", "TIMEOUT", "404", "NOT_FOUND"))


def transcribe_whatsapp_audio(audio_bytes: bytes, mime_type: str = "audio/ogg") -> str:
    """Transcribe an incoming WhatsApp voice note using Gemini multimodal audio."""
    candidate_models = [m for m in [GEN_MODEL, *FALLBACK_MODELS] if m]
    part = types.Part.from_bytes(data=audio_bytes, mime_type=mime_type or "audio/ogg")
    last_err: Exception | None = None
    for idx, model_name in enumerate(candidate_models):
        try:
            resp = client.models.generate_content(
                model=model_name,
                contents=[
                    part,
                    (
                        "Listen carefully to this voice note. Detect the actual language spoken by the speaker "
                        "(e.g. English, Nigerian Pidgin, Yoruba, Igbo, Hausa) and transcribe the exact spoken words verbatim "
                        "without translating or inventing unrelated words. Return only the spoken words, or an empty string if silent/unclear."
                    ),
                ],
                config=types.GenerateContentConfig(temperature=0.0),
            )
            return (resp.text or "").strip()
        except Exception as exc:
            last_err = exc
            if not _is_transient_ai_error(exc):
                raise
            if idx == 0:
                time.sleep(0.4)
    raise RuntimeError(f"Audio transcription failed: {last_err}") from last_err


def analyze_whatsapp_attachment(
    file_bytes: bytes,
    mime_type: str = "application/octet-stream",
    filename: str = "attachment",
    caption: str = "",
) -> str:
    """Extract readable text or multimodal summary from a customer-uploaded image, PDF, or text file."""
    lower_name = (filename or "").lower()
    clean_mime = (mime_type or "application/octet-stream").split(";")[0].strip().lower()

    if clean_mime.startswith("text/") or lower_name.endswith((".txt", ".csv", ".md", ".json", ".log")):
        text_content = file_bytes.decode("utf-8", errors="replace").strip()
        summary = text_content[:3500]
        return f"[File: {filename}]\n{summary}" + (f"\nCustomer note: {caption}" if caption else "")

    if clean_mime == "application/pdf" or lower_name.endswith(".pdf"):
        try:
            reader = PdfReader(io.BytesIO(file_bytes))
            extracted = "\n".join(page.extract_text() or "" for page in reader.pages).strip()
            if len(extracted) >= 30:
                return f"[PDF File: {filename}]\n{extracted[:3500]}" + (f"\nCustomer note: {caption}" if caption else "")
        except Exception:
            pass
        clean_mime = "application/pdf"

    if clean_mime.startswith("image/") or clean_mime == "application/pdf":
        candidate_models = [m for m in [GEN_MODEL, *FALLBACK_MODELS] if m]
        part = types.Part.from_bytes(data=file_bytes, mime_type=clean_mime)
        prompt_text = (
            "Read this customer-uploaded file/image carefully and extract all key details factually "
            "(any visible text, product details, invoice/receipt amount, sender/bank/reference, or question). "
            "Be concise and accurate."
        )
        last_err: Exception | None = None
        for idx, model_name in enumerate(candidate_models):
            try:
                resp = client.models.generate_content(
                    model=model_name,
                    contents=[part, prompt_text],
                    config=types.GenerateContentConfig(temperature=0.0),
                )
                extracted = (resp.text or "").strip()
                return f"[Attached {clean_mime}: {filename}]\n{extracted}" + (f"\nCustomer note: {caption}" if caption else "")
            except Exception as exc:
                last_err = exc
                if not _is_transient_ai_error(exc):
                    raise
                if idx == 0:
                    time.sleep(0.4)
        raise RuntimeError(f"Attachment analysis failed: {last_err}") from last_err

    return f"[Attached File: {filename} ({clean_mime})]" + (f" Customer note: {caption}" if caption else "")


_SIMPLE_GREETING_RE = re.compile(
    r"(?i)\s*(hi|hello|hey|good\s+(morning|afternoon|evening)|hola|greetings|yo|sup|howdy)[!.\s]*"
)


def handle_whatsapp_message(
    business_id: int,
    customer_phone: str,
    incoming_text: str,
    media_data: bytes | None = None,
    media_mime: str | None = None,
    media_url: str | None = None,
    media_name: str | None = None,
) -> dict:
    customer_phone = normalize_phone(customer_phone)
    if _SIMPLE_GREETING_RE.fullmatch(incoming_text or ""):
        business, history, recent_orders = get_chat_context(business_id, customer_phone, 8, 5)
        if not business:
            raise ValueError(f"Business ID {business_id} not found.")
        welcome_msg = (business.get("welcome_message") or "").strip()
        if not history and welcome_msg:
            reply_timestamp = save_conversation_turn(
                business_id,
                customer_phone,
                incoming_text,
                welcome_msg,
                media_data=media_data,
                media_mime=media_mime,
                media_url=media_url,
                media_name=media_name,
            )
            return {
                "business_id": business_id,
                "customer_phone": customer_phone,
                "reply": welcome_msg,
                "created_at": reply_timestamp,
                "order_created": None,
                "escalation_alert": None,
            }
        catalog_matches = search_business_catalog(business_id, incoming_text, 6)
    else:
        # Run DB context load and catalog embedding/vector search in parallel
        with ThreadPoolExecutor(max_workers=2) as pool:
            ctx_future = pool.submit(get_chat_context, business_id, customer_phone, 8, 5)
            cat_future = pool.submit(search_business_catalog, business_id, incoming_text, 6)
            business, history, recent_orders = ctx_future.result()
            if not business:
                raise ValueError(f"Business ID {business_id} not found.")
            catalog_matches = cat_future.result()
        welcome_msg = (business.get("welcome_message") or "").strip()

    catalog_context = "\n".join(f"- {m['content']}" for m in catalog_matches) or "No catalog items uploaded yet."
    history_text = "\n".join(f"{m['role'].upper()}: {m['content']}" for m in history) or "None yet."
    orders_text = (
        "\n".join(
            f"- Order #{o['order_id']}: {o['item_summary']} | NGN {o['amount_ngn']:,.0f} | status={o['payment_status']} | method={o['payment_method']} | customer={o['customer_name']}"
            for o in recent_orders
        )
        or "None yet."
    )

    captured_order: dict | None = None
    escalation_alert: dict | None = None
    enabled_stages = {
        s.strip() for s in (business.get("escalation_stages") or "").split(",") if s.strip()
    }
    stage_labels = {
        "serious_buyer": "Serious Buyer / Order Confirmed",
        "urgent_or_complaint": "Urgent Issue / Complaint",
        "human_requested": "Customer Requested Human",
        "unknown_info": "Missing Catalog Info",
    }

    def escalate_to_owner(stage: str, summary: str) -> dict:
        """Notify the business owner's escalation WhatsApp number when an enabled escalation stage occurs."""
        nonlocal escalation_alert
        clean_stage = stage.strip() if stage else "human_requested"
        if clean_stage not in enabled_stages:
            return {"triggered": False, "reason": f"Stage '{clean_stage}' is disabled by owner."}
        target_phone = normalize_phone(business.get("escalation_phone"))
        if not target_phone:
            return {"triggered": False, "reason": "No escalation phone configured."}
        label = stage_labels.get(clean_stage, clean_stage)
        alert_text = (
            f"[WhatsFlow Escalation Alert]\n"
            f"Business: {business['name']}\n"
            f"Stage: {label}\n"
            f"Customer: {customer_phone}\n"
            f"Summary: {summary}\n"
            f"Message: {incoming_text}"
        )
        escalation_alert = {
            "stage": clean_stage,
            "stage_label": label,
            "summary": summary,
            "target_phone": target_phone,
            "whatsapp_phone_id": (business.get("whatsapp_phone_id") or "").strip(),
            "message": alert_text,
        }
        return {"triggered": True, "stage": clean_stage, "target_phone": target_phone}

    def create_order(customer_name: str, item_summary: str, amount_ngn: float) -> dict:
        """Create and save a NEW confirmed customer order in the database. NEVER call this for polite closings like 'thanks', 'alright', or 'ok', and NEVER call it if an identical pending order already exists for this customer unless they explicitly ask for a second additional order."""
        nonlocal captured_order

        insert_sql = """
        INSERT INTO whatsflow_orders (business_id, customer_phone, customer_name, item_summary, amount_ngn, payment_status, payment_url, payment_method)
        VALUES (%s, %s, %s, %s, %s, 'pending', NULL, %s)
        RETURNING id
    """
    # Hard backend duplicate guard: block duplicate pending order for same customer & amount within 10 minutes
        dup_sql = """
            SELECT id, customer_name, item_summary, amount_ngn, payment_status, payment_url, COALESCE(payment_method, 'bank_transfer')
            FROM whatsflow_orders
            WHERE business_id = %s
              AND customer_phone = %s
              AND payment_status = 'pending'
              AND deleted_at IS NULL
              AND amount_ngn = %s
              AND created_at >= NOW() - INTERVAL '10 minutes'
            ORDER BY created_at DESC, id DESC
            LIMIT 1
        """
        with get_conn() as conn, conn.cursor() as cur:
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
                    "payment_method": existing[6],
                    "already_exists": True,
                }

            cur.execute(
                insert_sql,
                (business_id, customer_phone, customer_name, item_summary, amount_ngn, business["payment_mode"]),
            )
            order_id = cur.fetchone()[0]

            clean_digits = "".join(ch for ch in customer_phone if ch.isdigit()) or "customer"
            customer_email = f"{clean_digits}@whatsflow.local"
            payment_info = build_payment_options(
                payment_mode=business["payment_mode"],
                bank_details=business.get("bank_details"),
                email=customer_email,
                customer_name=customer_name,
                amount_ngn=amount_ngn,
                item_summary=item_summary,
                order_id=order_id,
                business_id=business_id,
            )

            if payment_info["payment_url"]:
                cur.execute(
                    "UPDATE whatsflow_orders SET payment_url = %s WHERE id = %s",
                    (payment_info["payment_url"], order_id),
                )

        captured_order = {
            "order_id": order_id,
            "customer_name": customer_name,
            "item_summary": item_summary,
            "amount_ngn": float(amount_ngn),
            "payment_status": "pending",
            "payment_method": payment_info["payment_method"],
            "payment_url": payment_info["payment_url"],
            "payment_instructions": payment_info["instructions"],
        }
        print(f"[ORDER CAPTURED] #{order_id} | {customer_name} | {item_summary} | NGN {amount_ngn} | {payment_info['payment_method']}")
        if "serious_buyer" in enabled_stages and not escalation_alert:
            escalate_to_owner(
                "serious_buyer",
                f"Order #{order_id} confirmed by {customer_name}: {item_summary} (NGN {amount_ngn:,.0f})",
            )
        return captured_order

    tone_style = TONE_INSTRUCTIONS.get(business["ai_tone"], TONE_INSTRUCTIONS["friendly_lagos"])
    esc_phone = normalize_phone(business.get("escalation_phone"))
    missing_info_rule = (
        f"If the answer, product, price, or service is NOT in BUSINESS OVERVIEW or BUSINESS CATALOG (or if no catalog is uploaded yet), NEVER guess or invent details. Say plainly that you do not have that information at the moment and tell the customer to contact {esc_phone}."
        if esc_phone
        else "If the answer, product, price, or service is NOT in BUSINESS OVERVIEW or BUSINESS CATALOG (or if no catalog is uploaded yet), NEVER guess or invent details. Say plainly that you do not have that information at the moment and that a team member will follow up."
    )
    enabled_stage_text = ", ".join(stage_labels[s] for s in enabled_stages if s in stage_labels) or "None"
    escalation_rule = (
        f"ESCALATION & HUMAN HANDOFF: Direct escalation contact is {esc_phone or 'not set'}. "
        f"Enabled escalation trigger stages: [{enabled_stage_text}]. "
        f"Call escalate_to_owner(stage, summary) whenever an enabled stage happens (e.g. 'serious_buyer' when ready to pay/bulk buy, 'urgent_or_complaint' for urgent issues/complaints, 'human_requested' when asking for a person, or 'unknown_info' when info is missing). "
        f"When escalating to a human, apologize/confirm politely and share {esc_phone} if set."
    )

    persona_name = (business.get("assistant_name") or "").strip()
    persona_rule = (
        f"Your name is {persona_name}, and you work on the sales & support team at {business['name']}. "
        f"If the customer asks your name, introduce yourself naturally as {persona_name}. "
        if persona_name
        else f"You are a sales representative on the team at {business['name']}. If asked your name, say you are on the {business['name']} sales team. "
    )
    summary_block = (
        f"BUSINESS OVERVIEW & SERVICES:\n{business['business_summary'].strip()}\n\n"
        if (business.get("business_summary") or "").strip()
        else ""
    )

    welcome_rule = (
        f"OWNER WELCOME GREETING: \"{welcome_msg}\". When a customer sends a simple greeting ('Hello', 'Hi', 'Good morning') with no specific question yet, respond with this welcome greeting and do NOT invent product categories like 'new device' or 'gadget'. "
        if welcome_msg
        else ""
    )

    system_instruction = (
        f"{persona_rule}"
        f"Industry: {business['industry']}. TONE: {tone_style} "
        f"{welcome_rule}"
        "SOUND LIKE A REAL HUMAN ON WHATSAPP: "
        "- Keep replies concise and natural (1 to 3 short sentences max). "
        "- Follow the TONE rule for emojis strictly (never stack multiple emojis in one reply). "
        "- If RECENT CHAT HISTORY already has previous messages, NEVER start your reply with 'Hi', 'Hey', 'Hello', or 'Welcome'. Answer directly. "
        "- NEVER repeat the same sentence, address, or closing question from your previous replies in RECENT CHAT HISTORY. "
        "- Avoid robotic or e-commerce filler phrases like 'add to cart', 'hook you up', 'power up your tech', 'gear up with a new device', 'fantastic gadget', or 'friendly sales assistant'. "
        "- If the customer just says 'thanks', 'ok', or 'noted', give a brief warm 1-sentence reply without pushing a sale again. "
        "- Always reply in the SAME language as the LATEST CUSTOMER MESSAGE (e.g., if the latest message is in English, reply in clear English even if earlier history was in Yoruba or Pidgin). "
        "- Keep wording natural, clear, and dignified (never echo garbled slang like 'Wala o' or nonsensical transcription words). "
        "- ONLY quote prices, products, services, delivery fees, and policies found in BUSINESS OVERVIEW or BUSINESS CATALOG below. Never invent items or services. "
        "- Base your wording, metaphors, and emojis strictly on what the business actually sells in BUSINESS OVERVIEW and BUSINESS CATALOG (never force unrelated themes like cars, garages, or fleets unless the catalog itself is about them). "
        "- NEVER share bare relative URL paths like '/landing' or '/dashboard' on WhatsApp; only share a full https:// link if present in BUSINESS OVERVIEW or CATALOG, otherwise say you don't have the direct link handy. "
        f"- {missing_info_rule} "
        "Always check EXISTING CUSTOMER ORDERS before acting. "
        f"{escalation_rule} "
        "STRICT ORDER & PAYMENT RULES: "
        "1) NEVER call create_order when the customer is just saying 'thanks', 'alright', 'ok', 'noted', 'goodbye', or asking about an order that already exists. "
        "2) Only call create_order when the customer is explicitly confirming a NEW purchase and has provided their name. "
        "3) If an order is already in EXISTING CUSTOMER ORDERS, simply refer to that existing order ID and do not log it again unless they clearly ask to buy an extra separate item. "
        "4) After create_order succeeds, ALWAYS include the exact payment_instructions returned by create_order (bank account details, Paystack/Flutterwave link, or Pay on Delivery instructions) clearly in your reply."
    )

    clean_for_lang = re.sub(r"^\[Voice Note\]:\s*", "", incoming_text or "", flags=re.IGNORECASE).strip()
    has_yoruba_chars = bool(re.search(r"[ẹọṣàáèéìíòóùúÀÁÈÉÌÍÒÓÙÚẸỌṢ]", clean_for_lang))
    has_yoruba_words = bool(
        re.search(r"\b(bawo|yoruba|se|ni|kilode|eku|aro|osan|ale|jowo|e\s+se|o\s+se)\b", clean_for_lang.lower())
    )
    has_pidgin_words = bool(
        re.search(r"\b(dey|wetin|sabi|abeg|yarn|wahala|omo|gidigba|shebi|pidgin|una|abi|na\s+so)\b", clean_for_lang.lower())
    )
    if has_yoruba_chars or has_yoruba_words:
        detected_lang = "Yoruba"
    elif has_pidgin_words:
        detected_lang = "Nigerian Pidgin"
    else:
        detected_lang = "English"

    language_override = (
        f"CRITICAL LANGUAGE & TONE OVERRIDE: The customer's LATEST message is in {detected_lang}. "
        f"You MUST reply in {detected_lang} ONLY (do NOT copy a different language from older chat history) "
        f"while strictly following your configured TONE ({business['ai_tone']}: {tone_style}).\n\n"
    )

    prompt = (
        f"{summary_block}"
        f"BUSINESS CATALOG:\n{catalog_context}\n\n"
        f"EXISTING CUSTOMER ORDERS:\n{orders_text}\n\n"
        f"RECENT CHAT HISTORY:\n{history_text}\n\n"
        f"{language_override}"
        f"LATEST CUSTOMER MESSAGE:\n{incoming_text}"
    )

    candidate_models: list[str] = []
    for m in [GEN_MODEL, *FALLBACK_MODELS]:
        if m and m not in candidate_models:
            candidate_models.append(m)

    response = None
    last_err: Exception | None = None
    for idx, model_name in enumerate(candidate_models):
        for attempt in range(2):
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=system_instruction,
                        tools=[create_order, escalate_to_owner],
                        temperature=0.1,
                    ),
                )
                break
            except Exception as exc:
                last_err = exc
                if not _is_transient_ai_error(exc):
                    raise
                if idx == 0 and attempt == 0:
                    time.sleep(0.6)
                    continue
                break
        if response is not None:
            break

    if response is None:
        raise RuntimeError(
            "AI engine is temporarily busy right now. Please try sending your message again in a few seconds."
        ) from last_err

    reply_text = (response.text or "").strip() or "Thank you! A team member will follow up with you shortly."
    reply_timestamp = save_conversation_turn(
        business_id,
        customer_phone,
        incoming_text,
        reply_text,
        media_data=media_data,
        media_mime=media_mime,
        media_url=media_url,
        media_name=media_name,
    )

    return {
        "business_id": business_id,
        "customer_phone": customer_phone,
        "reply": reply_text,
        "created_at": reply_timestamp,
        "order_created": captured_order,
        "escalation_alert": escalation_alert,
    }


DEMO_STORE_CATALOG = """Sample Demo Store (UrbanTech Store):
- Wireless Earbuds Pro (USB-C, ANC): NGN 85,000 (In Stock)
- Fast Power Bank 20,000mAh (22.5W): NGN 35,000 (In Stock)
- Smartwatch Fit Series 4: NGN 120,000 (In Stock)
- Delivery: Same-day local delivery is NGN 4,000. Nationwide shipping takes 2 to 3 business days.
- Warranty: 6-month replacement warranty on all items."""


def handle_demo_whatsapp_message(
    incoming_text: str,
    history: list[dict] | None = None,
    ai_tone: str = "friendly_lagos",
) -> dict:
    """Stateless sandbox chat for Public Demo visitors: zero DB reads/writes and zero real WhatsApp/payment calls."""
    captured_order: dict | None = None

    def create_demo_order(customer_name: str, item_summary: str, amount_ngn: float) -> dict:
        """Simulate capturing a confirmed demo order when the visitor confirms a purchase and gives their name."""
        nonlocal captured_order
        captured_order = {
            "order_id": 9001,
            "customer_name": customer_name,
            "item_summary": item_summary,
            "amount_ngn": float(amount_ngn),
            "payment_status": "pending",
            "payment_method": "bank_transfer",
            "payment_url": None,
            "payment_instructions": "Demo Bank Transfer: Sample Bank | 0123456789 | Demo Store Ltd (Sandbox Only)",
        }
        return captured_order

    tone_style = TONE_INSTRUCTIONS.get(ai_tone, TONE_INSTRUCTIONS["friendly_lagos"])
    safe_history = (history or [])[-6:]
    history_text = (
        "\n".join(f"{str(m.get('role', 'user')).upper()}: {str(m.get('content', ''))[:300]}" for m in safe_history)
        or "None yet."
    )

    system_instruction = (
        "You are a sales representative on the team at UrbanTech Store (Public Demo Store). "
        f"TONE: {tone_style} "
        "SOUND LIKE A REAL HUMAN ON WHATSAPP: "
        "- Keep replies short and natural (1 to 3 short sentences max). "
        "- Follow the TONE rule for emojis strictly (at most 1 tasteful emoji only when it fits, never spam). "
        "- If RECENT DEMO CHAT already has previous messages, NEVER start your reply with 'Hi', 'Hey', 'Hello', or 'Welcome'. Answer the customer's question directly. "
        "- NEVER say 'add to cart', 'power up your tech', or 'hook you up'. "
        "- ONLY quote prices and items from the DEMO CATALOG below. "
        "- Only call create_demo_order when the customer explicitly confirms a purchase and provides their name."
    )

    prompt = (
        f"DEMO CATALOG:\n{DEMO_STORE_CATALOG}\n\n"
        f"RECENT DEMO CHAT:\n{history_text}\n\n"
        f"LATEST CUSTOMER MESSAGE:\n{incoming_text[:500]}"
    )

    candidate_models: list[str] = []
    for m in [GEN_MODEL, *FALLBACK_MODELS]:
        if m and m not in candidate_models:
            candidate_models.append(m)

    response = None
    last_err: Exception | None = None
    for idx, model_name in enumerate(candidate_models):
        for attempt in range(2):
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=system_instruction,
                        tools=[create_demo_order],
                        temperature=0.1,
                    ),
                )
                break
            except Exception as exc:
                last_err = exc
                if not _is_transient_ai_error(exc):
                    raise
                if idx == 0 and attempt == 0:
                    time.sleep(0.6)
                    continue
                break
        if response is not None:
            break

    if response is None:
        raise RuntimeError(
            "AI engine is temporarily busy right now. Please try again in a few seconds."
        ) from last_err

    return {
        "reply": (response.text or "").strip() or "Thanks for reaching out to UrbanTech Store! How can I help today?",
        "order_created": captured_order,
        "sandbox": True,
    }
