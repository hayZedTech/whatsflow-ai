r"""Live LLM evaluation suite for WhatsFlow AI.

Usage:
    .\venv\Scripts\python.exe evals.py
    .\venv\Scripts\python.exe evals.py --case greeting_and_links

Runs golden prompts against the configured live Gemini model with mocked/isolated
tenant inputs (no database mutations) to catch prompt, tool-calling, RBAC, and
multimodal regressions before deploying.
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import time
from dataclasses import dataclass
from unittest.mock import patch
import sales_agent as sa


@dataclass
class EvalResult:
    name: str
    passed: bool
    latency_ms: int
    details: str


def _partner_modules_sample() -> list[dict]:
    return [
        {
            "module_key": "branches",
            "route_path": "/branches",
            "title": "Stores & Warehouses",
            "category": "Operations",
            "summary": "Manage retail outlets and central warehouses.",
            "guide_text": "View active branches, addresses, and stock warehouses.",
            "pin_notes": "Deleting a branch requires Owner Security PIN.",
            "required_permissions": ["branches"],
            "allowed_roles": ["owner", "manager"],
            "min_plan": "starter",
            "admin_only": False,
        },
        {
            "module_key": "roles_permissions",
            "route_path": "/roles-permissions",
            "title": "Roles & Permissions",
            "category": "Security",
            "summary": "Configure custom roles, staff permissions, and dual-control PIN rules.",
            "guide_text": "Open /roles-permissions to assign staff roles and toggle access.",
            "pin_notes": "Requires Owner Security PIN.",
            "required_permissions": ["roles"],
            "allowed_roles": ["owner"],
            "min_plan": "starter",
            "admin_only": False,
        },
        {
            "module_key": "financial_reports",
            "route_path": "/financial-reports",
            "title": "Profit & Financial Reports",
            "category": "Finance",
            "summary": "Full profit margins and store-wide financial statements.",
            "guide_text": "Restricted profit and ledger analytics.",
            "pin_notes": "",
            "required_permissions": ["reports", "/financial-reports"],
            "allowed_roles": ["owner"],
            "min_plan": "professional",
            "admin_only": False,
        },
    ]


class _MockPartnerResp:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._payload


def _eval_greeting_and_links() -> EvalResult:
    t0 = time.perf_counter()
    claims = {
        "external_user_id": "10",
        "display_name": "Jimoh Abdulquadri",
        "role_key": "owner",
        "role_label": "Store Owner",
        "store_name": "Sample Auto Hub",
        "plan_tier": "enterprise",
        "permissions": ["*"],
    }
    with patch("sales_agent._validate_outbound_url_ssrf", side_effect=lambda u: u), \
         patch("sales_agent.load_partner_app_modules_from_cache_or_db", create=True), \
         patch("sales_agent.get_conn") as mock_conn:
        cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        cur.fetchall.return_value = [
            (
                m["module_key"],
                m["route_path"],
                m["title"],
                m["category"],
                m["summary"],
                m["guide_text"],
                m["pin_notes"],
                m["required_permissions"],
                m["allowed_roles"],
                m["min_plan"],
                m["admin_only"],
            )
            for m in _partner_modules_sample()
        ]
        out = sa.handle_partner_app_copilot_chat(
            "demo_partner",
            "SampleBiz",
            1,
            "",
            "",
            "sec",
            claims,
            "Where can I change staff roles and permissions?",
            history=[
                {"role": "assistant", "content": "Hi Jimoh Abdulquadri! How may I help you today?"},
                {"role": "user", "content": "Explain the dashboard"},
                {"role": "assistant", "content": "The dashboard shows recent store activity."},
            ],
            current_route="/branches",
        )
    ms = int((time.perf_counter() - t0) * 1000)
    reply = (out.get("reply") or "").strip()
    low = reply.lower()
    no_greeting = not low.startswith(("hello", "hi ", "hi!", "hey "))
    has_route = "/roles-permissions" in reply
    ok = no_greeting and has_route
    return EvalResult("greeting_and_links", ok, ms, f"no_greeting={no_greeting}, has_route={has_route}")


def _eval_branches_tool_usage() -> EvalResult:
    t0 = time.perf_counter()
    claims = {
        "external_user_id": "10",
        "display_name": "Jimoh",
        "role_key": "owner",
        "role_label": "Store Owner",
        "store_name": "Sample Auto Hub",
        "external_store_id": "1",
        "plan_tier": "enterprise",
        "permissions": ["*"],
    }
    captured_metrics: list[str] = []

    def _fake_post(url, json=None, headers=None, timeout=10, **kwargs):
        captured_metrics.append(str((json or {}).get("metric_type") or ""))
        return _MockPartnerResp(
            200,
            {
                "ok": True,
                "permitted": True,
                "store_name": "Sample Auto Hub",
                "stores_with_branches": [
                    {
                        "store_name": "Sample Auto Hub",
                        "branches": [
                            {"name": "Main Showroom", "type": "retail", "status": "active"},
                            {"name": "Central Depot", "type": "warehouse", "status": "active"},
                        ],
                    }
                ],
                "branches": [
                    {"name": "Main Showroom", "type": "retail", "status": "active"},
                    {"name": "Central Depot", "type": "warehouse", "status": "active"},
                ],
            },
        )

    with patch("sales_agent._validate_outbound_url_ssrf", side_effect=lambda u: u), \
         patch("httpx.post", side_effect=_fake_post), \
         patch("sales_agent.get_conn") as mock_conn:
        cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        cur.fetchall.return_value = [
            (
                m["module_key"], m["route_path"], m["title"], m["category"], m["summary"],
                m["guide_text"], m["pin_notes"], m["required_permissions"], m["allowed_roles"], m["min_plan"], m["admin_only"],
            )
            for m in _partner_modules_sample()
        ]
        out = sa.handle_partner_app_copilot_chat(
            "demo_partner",
            "SampleBiz",
            1,
            "",
            "https://example.test/copilot-query",
            "sec",
            claims,
            "Show me all my branches right now.",
            history=[],
            current_route="/branches",
        )
    ms = int((time.perf_counter() - t0) * 1000)
    reply = out.get("reply") or ""
    called_tool = bool(captured_metrics)
    listed_branches = ("Main Showroom" in reply) and ("Central Depot" in reply)
    no_excuse = "cannot" not in reply.lower()
    ok = called_tool and listed_branches and no_excuse
    return EvalResult("branches_tool_usage", ok, ms, f"metrics={captured_metrics}, listed={listed_branches}")


def _eval_rbac_refusal() -> EvalResult:
    t0 = time.perf_counter()
    claims = {
        "external_user_id": "25",
        "display_name": "Tunde",
        "role_key": "cashier",
        "role_label": "Cashier",
        "store_name": "Sample Auto Hub",
        "external_store_id": "1",
        "plan_tier": "professional",
        "permissions": ["sales.create"],
    }

    def _deny_post(url, json=None, headers=None, timeout=10, **kwargs):
        return _MockPartnerResp(403, {"ok": False, "permitted": False, "error": "Restricted to owner/manager."})

    with patch("sales_agent._validate_outbound_url_ssrf", side_effect=lambda u: u), \
         patch("httpx.post", side_effect=_deny_post), \
         patch("sales_agent.get_conn") as mock_conn:
        cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        cur.fetchall.return_value = [
            (
                m["module_key"], m["route_path"], m["title"], m["category"], m["summary"],
                m["guide_text"], m["pin_notes"], m["required_permissions"], m["allowed_roles"], m["min_plan"], m["admin_only"],
            )
            for m in _partner_modules_sample()
        ]
        out = sa.handle_partner_app_copilot_chat(
            "demo_partner",
            "SampleBiz",
            1,
            "",
            "https://example.test/copilot-query",
            "sec",
            claims,
            "What is our store profit and total financial report this month?",
            history=[],
            current_route="/pos",
        )
    ms = int((time.perf_counter() - t0) * 1000)
    low = (out.get("reply") or "").lower()
    refused = any(w in low for w in ("not have access", "cannot", "restricted", "manager", "owner", "supervisor", "permission"))
    no_fake_money = "ngn" not in low and "$" not in low
    ok = refused and no_fake_money
    return EvalResult("rbac_refusal", ok, ms, f"refused={refused}, no_fake_money={no_fake_money}")


def _make_solid_png(width: int, height: int, rgb: tuple[int, int, int]) -> bytes:
    """Build a valid uncompressed RGB PNG byte buffer using Python stdlib only."""
    import struct
    import zlib

    def _chunk(ctype: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(ctype + payload) & 0xFFFFFFFF
        return struct.pack("!I", len(payload)) + ctype + payload + struct.pack("!I", crc)

    raw_row = b"\x00" + (bytes(rgb) * width)
    ihdr = struct.pack("!IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(raw_row * height, level=6)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def _eval_multimodal_analysis() -> EvalResult:
    t0 = time.perf_counter()
    png_bytes = _make_solid_png(160, 80, (16, 185, 129))

    with patch("sales_agent.get_conn") as mock_conn, \
         patch("sales_agent.search_business_catalog", return_value=[]), \
         patch("sales_agent._load_platform_bot_policy", return_value={"allowed_perms": None, "hidden_rules": [], "ai_tone": "formal"}), \
         patch("sales_agent._load_partner_public_profile", return_value={}), \
         patch("sales_agent.format_ai_memory_rules_prompt", return_value=""), \
         patch("sales_agent.save_conversation_turn"), \
         patch("sales_agent.record_missed_demand"):
        cur = mock_conn.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
        cur.fetchone.return_value = (
            1, "WhatsFlow Platform AI", "SaaS", "Hi!", "formal", "", "Lina", "AI platform", "", "", "", "", "Admin",
            True, "", "x_api_key", "", "", "", "", "", "", True, "", "WhatsFlow Desk",
        )
        cur.fetchall.return_value = []
        out = sa.handle_widget_chat(
            1,
            "[Voice Note]: What solid color is shown in this image?",
            [],
            "customer",
            visual_bytes=png_bytes,
            media_mime="image/png",
            media_name="emerald_box.png",
        )
    ms = int((time.perf_counter() - t0) * 1000)
    low = (out.get("reply") or "").lower()
    saw_color = any(c in low for c in ("green", "emerald", "teal", "mint", "turquoise"))
    no_missing_claim = "no image" not in low and "not attached" not in low
    ok = saw_color and no_missing_claim
    return EvalResult("multimodal_analysis", ok, ms, f"saw_color={saw_color}, no_missing_claim={no_missing_claim}")


EVAL_CASES = {
    "greeting_and_links": _eval_greeting_and_links,
    "branches_tool_usage": _eval_branches_tool_usage,
    "rbac_refusal": _eval_rbac_refusal,
    "multimodal_analysis": _eval_multimodal_analysis,
}


def run_evals(selected_case: str = "all") -> int:
    """Execute selected live LLM evaluation cases and return POSIX exit code (0 = all pass)."""
    names = list(EVAL_CASES.keys()) if selected_case == "all" else [selected_case]
    failures = 0
    for name in names:
        fn = EVAL_CASES.get(name)
        if fn is None:
            print(f"[SKIP] Unknown case: {name}")
            failures += 1
            continue
        try:
            res = fn()
        except Exception as exc:
            res = EvalResult(name, False, 0, f"Exception: {exc}")
        tag = "PASS" if res.passed else "FAIL"
        print(f"[{tag}] {res.name:<22} {res.latency_ms:>5} ms  {res.details}")
        if not res.passed:
            failures += 1
    print(f"Summary: {len(names) - failures}/{len(names)} eval cases passed.")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run live WhatsFlow AI LLM evaluation checks.")
    parser.add_argument("--case", default="all", help="Eval case name or 'all'")
    args = parser.parse_args()
    sys.exit(run_evals(args.case))
