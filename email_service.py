from html import escape as html_escape
import os
import threading
from urllib.parse import quote as url_quote
import httpx


BREVO_API_URL = "https://api.brevo.com/v3/smtp/email"


def _security_support_note(support_email: str = "", whatsapp_number: str = "") -> str:
    cfg = _brevo_config()
    supp = (support_email or os.getenv("WHATSFLOW_SUPPORT_EMAIL", "") or cfg.get("sender_email") or "").strip()
    wa_raw = (
        whatsapp_number
        or os.getenv("WHATSAPP_PUBLIC_NUMBER", "")
        or os.getenv("ADMIN_WHATSAPP_NUMBER", "")
    ).strip()
    wa_digits = "".join(ch for ch in wa_raw if ch.isdigit())
    parts: list[str] = []
    if supp:
        safe_mail = html_escape(supp)
        parts.append(f'contact support at <a href="mailto:{safe_mail}" style="color:#059669;font-weight:700;">{safe_mail}</a>')
    else:
        parts.append("contact support")
    if wa_digits:
        wa_url = f"https://wa.me/{wa_digits}?text={url_quote('Hello, I received a WhatsFlow security/passkey email that I did not authorize. Please escalate and help secure my account.')}"
        parts.append(f'<a href="{wa_url}" style="color:#059669;font-weight:700;">Chat on WhatsApp</a>')
    contact_str = " or ".join(parts)
    return (
        f"Security Notice: If you did not request or authorize this action, please {contact_str} immediately so our team can escalate and secure your account."
    )


def _brevo_config() -> dict:
    return {
        "api_key": os.getenv("BREVO_API_KEY", "").strip(),
        "sender_email": os.getenv("BREVO_SENDER_EMAIL", "").strip(),
        "sender_name": os.getenv("BREVO_SENDER_NAME", "WhatsFlow AI").strip() or "WhatsFlow AI",
        "app_url": (
            os.getenv("APP_PUBLIC_URL")
            or os.getenv("WHATSFLOW_FRONTEND_URL")
            or "https://whatsflow-ai-auto.vercel.app"
        ).strip().rstrip("/"),
    }


def _build_html_shell(title: str, greeting: str, paragraphs: list[str], cta_label: str = "", cta_url: str = "", note: str = "") -> str:
    body_html = "".join(
        f'<p style="margin:0 0 14px;font-size:14px;line-height:1.6;color:#334155;">{p}</p>'
        for p in paragraphs
    )
    cta_html = (
        f'<div style="margin:22px 0;">'
        f'<a href="{html_escape(cta_url)}" style="display:inline-block;background:#059669;color:#ffffff;text-decoration:none;font-weight:700;font-size:14px;padding:12px 22px;border-radius:10px;">{html_escape(cta_label)}</a>'
        f"</div>"
        if cta_label and cta_url
        else ""
    )
    note_html = (
        f'<p style="margin:18px 0 0;padding-top:14px;border-top:1px solid #e2e8f0;font-size:12px;color:#64748b;">{html_escape(note)}</p>'
        if note
        else ""
    )
    return (
        '<div style="background:#f8fafc;padding:28px 16px;font-family:Inter,system-ui,-apple-system,sans-serif;">'
        '<div style="max-width:560px;margin:0 auto;background:#ffffff;border:1px solid #e2e8f0;border-radius:16px;overflow:hidden;">'
        '<div style="background:#0f172a;padding:20px 24px;color:#ffffff;">'
        '<div style="font-size:12px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:#34d399;">WhatsFlow AI</div>'
        f'<h1 style="margin:6px 0 0;font-size:19px;font-weight:800;color:#ffffff;">{html_escape(title)}</h1>'
        "</div>"
        f'<div style="padding:24px;">'
        f'<p style="margin:0 0 14px;font-size:15px;font-weight:700;color:#0f172a;">{html_escape(greeting)}</p>'
        f"{body_html}{cta_html}{note_html}"
        "</div></div></div>"
    )


def send_brevo_email(
    to_email: str,
    subject: str,
    html_content: str,
    text_content: str = "",
    to_name: str = "",
    async_send: bool = True,
) -> dict:
    """Send a transactional email via Brevo SMTP REST API without crashing caller flows."""
    clean_to = (to_email or "").strip().lower()
    if not clean_to or "@" not in clean_to:
        return {"ok": False, "skipped": True, "reason": "Missing recipient email."}
    if os.getenv("PYTEST_CURRENT_TEST"):
        return {"ok": True, "skipped": True, "reason": "pytest"}
    cfg = _brevo_config()
    if not cfg["api_key"] or not cfg["sender_email"]:
        return {"ok": False, "skipped": True, "reason": "BREVO_API_KEY or BREVO_SENDER_EMAIL is not configured."}

    payload = {
        "sender": {"name": cfg["sender_name"], "email": cfg["sender_email"]},
        "to": [{"email": clean_to, "name": (to_name or clean_to.split("@", 1)[0]).strip()}],
        "subject": subject,
        "htmlContent": html_content,
    }
    if text_content.strip():
        payload["textContent"] = text_content.strip()

    def _deliver() -> dict:
        try:
            res = httpx.post(
                BREVO_API_URL,
                headers={"api-key": cfg["api_key"], "Content-Type": "application/json", "Accept": "application/json"},
                json=payload,
                timeout=10.0,
            )
            ok = 200 <= res.status_code < 300
            if not ok:
                print(f"[BREVO ERROR] HTTP {res.status_code}: {res.text[:250]}")
            return {"ok": ok, "status_code": res.status_code}
        except Exception as exc:
            print(f"[BREVO EXCEPTION] {exc}")
            return {"ok": False, "error": str(exc)}

    if async_send:
        threading.Thread(target=_deliver, daemon=True).start()
        return {"ok": True, "queued": True}
    return _deliver()


def send_verification_email(to_email: str, full_name: str, raw_token: str) -> dict:
    cfg = _brevo_config()
    verify_url = f"{cfg['app_url']}/?verify_token={raw_token}"
    html = _build_html_shell(
        "Confirm Your Email Address",
        f"Hi {full_name or 'there'},",
        [
            "Welcome to WhatsFlow AI. Please confirm your email address before administration reviews and approves your account.",
            "Click the button below to verify your email address:",
        ],
        cta_label="Confirm My Email",
        cta_url=verify_url,
        note="After confirming your email, your account will enter Admin Review and you will receive another email once approved.",
    )
    return send_brevo_email(
        to_email,
        "Confirm your WhatsFlow AI email address",
        html,
        f"Confirm your WhatsFlow AI email here: {verify_url}",
        to_name=full_name,
    )


def send_email_change_confirmation(
    new_email: str,
    full_name: str,
    raw_token: str,
    support_email: str = "",
    whatsapp_number: str = "",
) -> dict:
    cfg = _brevo_config()
    confirm_url = f"{cfg['app_url']}/?confirm_email_token={raw_token}"
    html = _build_html_shell(
        "Confirm Your New Email Address",
        f"Hi {full_name or 'there'},",
        [
            "A request was made to update your WhatsFlow AI account email to this address.",
            "Your email will not change until you confirm it using the button below.",
            _security_support_note(support_email, whatsapp_number),
        ],
        cta_label="Confirm Email Change",
        cta_url=confirm_url,
        note="If you did not request this change, ignore this message and change your password immediately.",
    )
    return send_brevo_email(
        new_email,
        "Confirm your new WhatsFlow AI email address",
        html,
        f"Confirm your new WhatsFlow AI email address: {confirm_url}",
        to_name=full_name,
    )


def send_password_reset_email(
    to_email: str,
    full_name: str,
    raw_token: str,
    temp_password: str = "",
    admin_initiated: bool = False,
    support_email: str = "",
    whatsapp_number: str = "",
) -> dict:
    cfg = _brevo_config()
    reset_url = f"{cfg['app_url']}/?reset_token={raw_token}"
    if temp_password and admin_initiated:
        paragraphs = [
            "WhatsFlow Administration triggered an account password reset for you as requested.",
            f"To prove ownership of this email address, click the confirmation button below before using your temporary password: <strong>{html_escape(temp_password)}</strong>",
            "Once confirmed, sign in with that temporary password and update your password inside My Account.",
        ]
        cta_label = "Confirm & Activate New Password"
    else:
        paragraphs = [
            "We received a request to reset your WhatsFlow AI password.",
            "Click the button below to confirm this email address and set your new password (valid for 1 hour).",
        ]
        cta_label = "Reset My Password"
    paragraphs.append(_security_support_note(support_email, whatsapp_number))
    html = _build_html_shell(
        "Password Reset Request",
        f"Hi {full_name or 'there'},",
        paragraphs,
        cta_label=cta_label,
        cta_url=reset_url,
        note="For security, your new password will only work after confirming via this email link.",
    )
    return send_brevo_email(
        to_email,
        "WhatsFlow AI password reset confirmation",
        html,
        f"Confirm your WhatsFlow AI password reset here: {reset_url}",
        to_name=full_name,
    )


def send_account_approved_email(to_email: str, full_name: str) -> dict:
    cfg = _brevo_config()
    html = _build_html_shell(
        "Your Account Is Approved",
        f"Congratulations {full_name or 'there'},",
        [
            "Your WhatsFlow AI account has been approved by Administration.",
            "You can now sign in, create your first business workspace, and configure your WhatsApp Number ID, AI tone, and APIs.",
        ],
        cta_label="Sign In to WhatsFlow AI",
        cta_url=cfg["app_url"],
    )
    return send_brevo_email(to_email, "Your WhatsFlow AI account is approved", html, to_name=full_name)


def send_login_alert_email(
    to_email: str,
    full_name: str,
    role_label: str,
    ip_addr: str,
    timestamp_str: str,
    support_email: str = "",
    whatsapp_number: str = "",
) -> dict:
    cfg = _brevo_config()
    html = _build_html_shell(
        "New Sign-In Detected",
        f"Hi {full_name or 'there'},",
        [
            f"Your WhatsFlow AI account (<strong>{html_escape(role_label)}</strong>) just signed in.",
            f"Time (UTC): <strong>{html_escape(timestamp_str)}</strong><br/>IP Address: <strong>{html_escape(ip_addr or 'unknown')}</strong>",
            _security_support_note(support_email, whatsapp_number),
        ],
        cta_label="Open Dashboard",
        cta_url=cfg["app_url"],
        note="You can manage login email alerts anytime from My Account -> Email Alerts inside your dashboard.",
    )
    return send_brevo_email(to_email, "WhatsFlow AI security alert: new sign-in", html, to_name=full_name)


def send_new_business_email(to_email: str, full_name: str, business_name: str, store_code: str, is_pending: bool) -> dict:
    cfg = _brevo_config()
    status_line = (
        f"Your new business <strong>{html_escape(business_name)}</strong> (#{html_escape(store_code)}) has been submitted and is currently <strong>Pending Admin Approval</strong>."
        if is_pending
        else f"Your new business <strong>{html_escape(business_name)}</strong> (#{html_escape(store_code)}) is active and ready."
    )
    html = _build_html_shell(
        "New Business Registered",
        f"Hi {full_name or 'there'},",
        [status_line],
        cta_label="View My Businesses",
        cta_url=cfg["app_url"],
    )
    return send_brevo_email(to_email, f"New business registered: {business_name}", html, to_name=full_name)


def send_business_approved_email(to_email: str, full_name: str, business_name: str, store_code: str) -> dict:
    cfg = _brevo_config()
    html = _build_html_shell(
        "Business Approved",
        f"Hi {full_name or 'there'},",
        [
            f"Your business <strong>{html_escape(business_name)}</strong> (#{html_escape(store_code)}) has been approved by Administration and AI is now enabled.",
            "Sign in to plug in your WhatsApp Phone Number ID, AI tone, Knowledge Base, and Live Database APIs.",
        ],
        cta_label="Open Business Dashboard",
        cta_url=cfg["app_url"],
    )
    return send_brevo_email(to_email, f"Business approved: {business_name}", html, to_name=full_name)


def _sanitize_email_paragraph(raw_html: str) -> str:
    """Allow only harmless formatting tags (strong, code, br) while escaping all arbitrary HTML/scripts."""
    import re as _re
    escaped = html_escape(str(raw_html or ""))
    # Restore only explicit safe inline tags produced by trusted internal templates
    for tag in ("strong", "code"):
        escaped = escaped.replace(f"&lt;{tag}&gt;", f"<{tag}>").replace(f"&lt;/{tag}&gt;", f"</{tag}>")
    escaped = _re.sub(r"&lt;br\s*/?&gt;", "<br/>", escaped, flags=_re.IGNORECASE)
    return escaped


def send_admin_notification_email(to_email: str, admin_name: str, subject: str, headline: str, details: list[str]) -> dict:
    cfg = _brevo_config()
    safe_details = [_sanitize_email_paragraph(d) for d in details]
    html = _build_html_shell(
        headline,
        f"Hi {admin_name or 'Admin'},",
        safe_details,
        cta_label="Open Admin Console",
        cta_url=f"{cfg['app_url']}/admin",
    )
    return send_brevo_email(to_email, subject, html, to_name=admin_name)


def send_account_activity_email(to_email: str, full_name: str, subject: str, headline: str, message: str) -> dict:
    cfg = _brevo_config()
    html = _build_html_shell(
        headline,
        f"Hi {full_name or 'there'},",
        [_sanitize_email_paragraph(message)],
        cta_label="Open Account Settings",
        cta_url=cfg["app_url"],
        note="You can toggle notification preferences anytime inside My Account -> Email Notifications.",
    )
    return send_brevo_email(to_email, subject, html, to_name=full_name)


def send_vault_passcode_email(
    to_email: str,
    full_name: str,
    business_name: str,
    new_passcode: str,
    reset_by_admin: bool = True,
    support_email: str = "",
    whatsapp_number: str = "",
) -> dict:
    cfg = _brevo_config()
    actor_text = "WhatsFlow Administration" if reset_by_admin else "your Primary Business Owner account"
    safe_biz = html_escape(business_name or "your Business")
    safe_code = html_escape(new_passcode or "")
    html = _build_html_shell(
        f"New Security Vault Passcode for {business_name}",
        f"Hi {full_name or 'there'},",
        [
            f"A new Security Vault Passcode was generated for <strong>{safe_biz}</strong> by {actor_text}.",
            f"Your new Vault Passcode is: <strong style='font-size:16px;letter-spacing:1px'>{safe_code}</strong>",
            "Use this passcode inside Business Owner Console -> Unified AI & Business APIs to unlock Meta WhatsApp Phone IDs, Sync URLs, Webhooks, and Widget controls. Please keep it confidential and only share it with trusted co-owners.",
            _security_support_note(support_email, whatsapp_number),
        ],
        cta_label="Open Business Console",
        cta_url=f"{cfg['app_url']}/business",
    )
    return send_brevo_email(to_email, f"Security Vault Passcode for {business_name}", html, to_name=full_name)


def send_co_owner_invite_email(
    to_email: str,
    full_name: str,
    business_name: str,
    invited_by_name: str,
    reset_token: str = "",
) -> dict:
    cfg = _brevo_config()
    cta_url = (
        f"{cfg['app_url']}/?reset_token={reset_token}"
        if reset_token
        else f"{cfg['app_url']}/business"
    )
    cta_label = "Set Password & Open Business Console" if reset_token else "Open Business Owner Console"
    extra = (
        "Click the button below to confirm your account and set your login password."
        if reset_token
        else "Sign in to WhatsFlow AI anytime and switch into the Business Owner Console."
    )
    safe_inviter = html_escape(invited_by_name or "A Business Owner")
    safe_biz = html_escape(business_name or "your Business")
    html = _build_html_shell(
        f"Co-Owner Access Granted: {business_name}",
        f"Hi {full_name or 'there'},",
        [
            f"<strong>{safe_inviter}</strong> added your account as a Co-Owner for <strong>{safe_biz}</strong> on WhatsFlow AI.",
            "As a Co-Owner, you can manage synced stores, send upgrade invites, assist store owners, and adjust Unified AI Name, brand tone, and greetings.",
            extra,
        ],
        cta_label=cta_label,
        cta_url=cta_url,
    )
    return send_brevo_email(to_email, f"Co-Owner Access: {business_name}", html, to_name=full_name)


def send_store_passkey_email(
    to_email: str,
    full_name: str,
    store_name: str,
    store_code: str,
    passkey: str,
    support_email: str = "",
    whatsapp_number: str = "",
    ttl_minutes: int = 15,
    expires_at_str: str = "",
) -> dict:
    cfg = _brevo_config()
    safe_store = html_escape(store_name or "your store")
    safe_code = html_escape(store_code or "")
    safe_pass = html_escape(passkey or "")
    code_lbl = f" (#{safe_code})" if safe_code else ""
    ttl_lbl = f"{ttl_minutes} minute(s)" if ttl_minutes < 60 else (f"{ttl_minutes // 60} hour(s)" if ttl_minutes % 60 == 0 else f"{ttl_minutes} minute(s)")
    exp_detail = f" (expires at {html_escape(expires_at_str)})" if expires_at_str else ""
    html = _build_html_shell(
        f"Store Verification OTP for {store_name}",
        f"Hi {full_name or 'there'},",
        [
            f"A one-time Store Verification OTP was requested for <strong>{safe_store}{code_lbl}</strong> on WhatsFlow AI.",
            f"Your 6-digit Store OTP is: <strong style='font-size:20px;letter-spacing:3px'>{safe_pass}</strong>",
            f"<strong>Valid for:</strong> {ttl_lbl}{exp_detail}. Once used or expired, this code will no longer work.",
            _security_support_note(support_email, whatsapp_number),
        ],
        cta_label="Open Store Dashboard",
        cta_url=cfg["app_url"],
    )
    return send_brevo_email(to_email, f"Store OTP for {store_name}", html, to_name=full_name)


def send_store_claimed_security_email(
    to_email: str,
    full_name: str,
    store_name: str,
    store_code: str,
    actor_email: str,
    actor_name: str,
    action_label: str = "linked to",
    support_email: str = "",
    whatsapp_number: str = "",
    is_peer_notice: bool = False,
) -> dict:
    cfg = _brevo_config()
    safe_store = html_escape(store_name or "your store")
    safe_code = html_escape(store_code or "")
    safe_actor = html_escape(actor_name or actor_email or "an authenticated user")
    safe_actor_email = html_escape(actor_email or "")
    safe_action = html_escape(action_label or "linked to")
    code_lbl = f" (#{safe_code})" if safe_code else ""
    actor_desc = f"<strong>{safe_actor}</strong> ({safe_actor_email})" if safe_actor_email else f"<strong>{safe_actor}</strong>"
    if is_peer_notice:
        main_sentence = (
            f"Your WhatsFlow account was {safe_action} <strong>{safe_store}{code_lbl}</strong> (Owner: {actor_desc})."
        )
    else:
        main_sentence = (
            f"Your store <strong>{safe_store}{code_lbl}</strong> was {safe_action} the WhatsFlow account of {actor_desc}."
        )
    html = _build_html_shell(
        f"Security Alert: {store_name}",
        f"Hi {full_name or 'there'},",
        [
            main_sentence,
            "If this was you or an authorized co-owner, no further action is needed.",
            _security_support_note(support_email, whatsapp_number),
        ],
        cta_label="Review Store Security",
        cta_url=cfg["app_url"],
    )
    return send_brevo_email(to_email, f"Security Alert: {store_name}", html, to_name=full_name)
