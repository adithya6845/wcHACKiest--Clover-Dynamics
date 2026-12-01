"""Katha AI (Vyapaar AI) MCP Server.

Exposes all Katha AI business intelligence, collections, Excel ledger,
Bolna Voice AI, Fraud Guard, and advisory capabilities over:
  - stdio transport (for local Antigravity / desktop MCP clients)
  - Streamable HTTP transport mounted at /mcp inside api.py (for Render/remote)
"""

from __future__ import annotations

import builtins
import json
import logging
import os
import sys
from typing import Any

# In stdio mode, stdout carries JSON-RPC frames. Redirect any print() calls
# from imported modules (such as api.py) to stderr when running as __main__.
if __name__ == "__main__":
    def _stderr_print(*args: Any, **kwargs: Any) -> None:
        if "file" not in kwargs or kwargs["file"] is sys.stdout:
            kwargs["file"] = sys.stderr
        builtins._orig_print(*args, **kwargs)  # type: ignore[attr-defined]

    if not hasattr(builtins, "_orig_print"):
        builtins._orig_print = builtins.print  # type: ignore[attr-defined]
        builtins.print = _stderr_print  # type: ignore[assignment]

import httpx
from fastapi.responses import JSONResponse
from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

if hasattr(sys.modules.get("__main__"), "api_kpis"):
    api = sys.modules["__main__"]
else:
    import api

logger = logging.getLogger("katha_mcp")

mcp = MCPServer(
    name="katha-ai",
    instructions=(
        "Katha AI SME Business Operating System MCP Server. "
        "Provides tools for business KPIs, sales, inventory, customers, suppliers, "
        "collections recovery, double-entry Excel ledger, Bolna Voice AI calls, "
        "pricing/growth advisors, and email fraud detection."
    ),
)

_initialized = False


def _ensure_initialized() -> None:
    """Ensure SQLite tables exist when running standalone over stdio."""
    global _initialized
    if _initialized:
        return
    if not os.path.exists(api.DB_PATH) or os.path.getsize(api.DB_PATH) < 1000:
        api.init_db()
    api.init_bolna_tables()
    api.init_ledger_db()
    _initialized = True


def _unwrap(result: Any) -> Any:
    """Convert FastAPI JSONResponse or raw objects into plain Python dicts/lists."""
    if isinstance(result, JSONResponse):
        try:
            return json.loads(result.body.decode("utf-8"))
        except Exception:
            return {"status_code": result.status_code, "raw": result.body.decode("utf-8", errors="replace")}
    return result


async def _node_collections_request(
    method: str,
    path: str,
    json_body: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Forward collections/Excel-locked operations to the Node.js server.js gateway."""
    node_port = os.environ.get("NODE_PORT", "3000").strip()
    url = f"http://127.0.0.1:{node_port}/api/collections/{path.lstrip('/')}"
    headers: dict[str, str] = {}
    secret = os.environ.get("LEDGER_SECRET", "").strip()
    if secret:
        headers["Authorization"] = f"Bearer {secret}"
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.request(method, url, json=json_body, params=params, headers=headers)
            try:
                data = resp.json()
            except Exception:
                data = {"status_code": resp.status_code, "text": resp.text}
            if resp.status_code >= 400 and isinstance(data, dict) and "status_code" not in data:
                data["status_code"] = resp.status_code
            return data
    except Exception as exc:
        return {
            "status": "error",
            "message": f"Node.js collections engine unavailable at {url}: {exc}",
        }


# ─── KPIs & BUSINESS DATA TOOLS ──────────────────────────────────────────────

@mcp.tool()
def get_kpis(refresh: bool = False) -> dict[str, Any]:
    """Get full business KPIs and AI insights (recomputing cache if refresh=True)."""
    _ensure_initialized()
    return _unwrap(api.api_refresh() if refresh else api.api_kpis())


@mcp.tool()
def get_kpi_summary() -> dict[str, Any]:
    """Get a concise executive KPI summary (revenue, profit, udhaar, inventory alerts)."""
    _ensure_initialized()
    return _unwrap(api.api_summary())


@mcp.tool()
def get_sales() -> Any:
    """List recent sales transactions from the SME database."""
    _ensure_initialized()
    return _unwrap(api.api_sales())


@mcp.tool()
def get_products() -> Any:
    """List all products with pricing, margin, and category details."""
    _ensure_initialized()
    return _unwrap(api.api_products())


@mcp.tool()
def get_customers() -> Any:
    """List customers with balances, risk profiles, and contact details."""
    _ensure_initialized()
    return _unwrap(api.api_customers())


@mcp.tool()
def get_suppliers() -> Any:
    """List suppliers with product categories, lead times, and contact info."""
    _ensure_initialized()
    return _unwrap(api.api_suppliers())


@mcp.tool()
def get_inventory() -> Any:
    """Get current inventory stock levels and reorder status."""
    _ensure_initialized()
    return _unwrap(api.api_inventory())


@mcp.tool()
def get_expenses() -> Any:
    """List business operating expenses."""
    _ensure_initialized()
    return _unwrap(api.api_expenses())


@mcp.tool()
def get_pending_payments() -> Any:
    """List overdue and pending customer receivables (udhaar)."""
    _ensure_initialized()
    return _unwrap(api.api_pending())


@mcp.tool()
def get_purchase_orders() -> Any:
    """List supplier purchase orders."""
    _ensure_initialized()
    return _unwrap(api.api_po())


@mcp.tool()
def get_employees() -> Any:
    """List employees and payroll details."""
    _ensure_initialized()
    return _unwrap(api.api_employees())


# ─── AI CHAT, PRICING, GROWTH & FRAUD GUARD TOOLS ────────────────────────────

@mcp.tool()
def ask_business_advisor(message: str, context: str = "") -> Any:
    """Ask Katha AI's business advisor chat (Kavya) any question about the business."""
    _ensure_initialized()
    return _unwrap(api.api_chat(api.ChatRequest(message=message, context=context)))


@mcp.tool()
def get_pricing_advice(product_name: str) -> Any:
    """Get AI pricing recommendations and margin analysis for a specific product."""
    _ensure_initialized()
    return _unwrap(api.api_pricing_advisor(api.PricingRequest(product_name=product_name)))


@mcp.tool()
def ml_recommend_price(product_name: str = "", min_margin_pct: float = 12.0, limit: int = 6) -> Any:
    """Run the CatBoost + SHAP dynamic pricing optimizer for a product (or top products if omitted)."""
    _ensure_initialized()
    return _unwrap(api.api_pricing_recommend_get(product_name=product_name or None, min_margin_pct=min_margin_pct, limit=limit))


@mcp.tool()
def ml_simulate_price(
    product_name: str,
    candidate_price: float | None = None,
    competitor_price: float | None = None,
    stock_override: int | None = None,
    min_margin_pct: float = 12.0,
) -> Any:
    """Simulate predicted demand, revenue, profit, and SHAP drivers across candidate prices."""
    _ensure_initialized()
    return _unwrap(
        api.api_pricing_simulate(
            api.PricingSimulateRequest(
                product_name=product_name,
                candidate_price=candidate_price,
                competitor_price=competitor_price,
                stock_override=stock_override,
                min_margin_pct=min_margin_pct,
            )
        )
    )


@mcp.tool()
def approve_recommended_price(product_id: str, new_price: float, notes: str = "") -> Any:
    """Approve and persist a new selling price into products.DefaultSellingPrice in sme_data.db."""
    _ensure_initialized()
    return _unwrap(
        api.api_pricing_approve(
            api.PricingApproveRequest(product_id=product_id, new_price=new_price, notes=notes)
        )
    )


@mcp.tool()
def get_pricing_model_info() -> Any:
    """Get CatBoost pricing model evaluation metrics (MAE, RMSE, R2) and dataset inspection report."""
    _ensure_initialized()
    return _unwrap(api.api_pricing_model_info())


@mcp.tool()
def get_growth_advice(query: str) -> Any:
    """Get AI growth strategy recommendations for a business goal or question."""
    _ensure_initialized()
    return _unwrap(api.api_growth_advisor(api.GrowthRequest(query=query)))


@mcp.tool()
def analyze_email_fraud(email_text: str) -> Any:
    """Analyze a suspicious supplier/invoice email for fraud, IOCs, and risk score."""
    _ensure_initialized()
    return _unwrap(api.api_fraud_guard({"email_text": email_text}))


@mcp.tool()
def fetch_and_analyze_fraud_emails() -> Any:
    """Fetch incoming emails from the fraud-guard dataset and analyze them."""
    _ensure_initialized()
    return _unwrap(api.api_fraud_guard_fetch_email())


# ─── LEDGER & BOOKKEEPING TOOLS ──────────────────────────────────────────────

@mcp.tool()
def record_ledger_entry(
    customer_name: str,
    entry_type: str,
    amount: float,
    phone: str = "",
    notes: str = "",
    date_str: str = "",
) -> dict[str, Any]:
    """Record a ledger transaction in SQLite and data/ledger.xlsx.

    entry_type must be one of: 'credit_given', 'payment_received', 'payment_missed'.
    """
    _ensure_initialized()
    valid_types = {"credit_given", "payment_received", "payment_missed"}
    norm_type = entry_type.strip().lower()
    if norm_type not in valid_types:
        return {"status": "error", "message": f"entry_type must be one of {sorted(valid_types)}"}
    if amount <= 0:
        return {"status": "error", "message": "amount must be greater than 0"}

    import sqlite3
    from datetime import datetime

    date_val = date_str or datetime.now().strftime("%Y-%m-%d")
    conn = sqlite3.connect(api.DB_PATH)
    try:
        conn.execute(
            """
            INSERT INTO ledger_entries (customer_name, entry_type, amount, phone, notes, date_str, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (customer_name, norm_type, float(amount), phone, notes, date_val, datetime.now().isoformat()),
        )
        conn.commit()
    finally:
        conn.close()

    excel_result = api.update_excel_ledger(
        customer_name=customer_name,
        entry_type=norm_type,
        amount=float(amount),
        phone=phone,
        notes=notes,
        date_str=date_val,
    )
    return {
        "status": "success",
        "customer_name": customer_name,
        "entry_type": norm_type,
        "amount": float(amount),
        "date": date_val,
        "excel_updated": excel_result,
    }


@mcp.tool()
def parse_voice_ledger_entry(transcript: str) -> Any:
    """Parse a Hindi/Hinglish/English voice dictation into structured ledger fields."""
    _ensure_initialized()
    return api.parse_ledger_voice_transcript(transcript)


@mcp.tool()
def get_recent_ledger() -> Any:
    """Get recent bookkeeping entries from the ledger database."""
    _ensure_initialized()
    return _unwrap(api.get_recent_ledger())


@mcp.tool()
def get_latest_ledger_call() -> Any:
    """Get the latest Bolna ledger voice call details and extracted transactions."""
    _ensure_initialized()
    return _unwrap(api.get_latest_ledger_call())


@mcp.tool()
def sync_ledger_excel() -> Any:
    """Synchronize SQLite ledger entries with data/ledger.xlsx."""
    _ensure_initialized()
    return _unwrap(api.api_refresh_sync_ledger())


# ─── COLLECTIONS (NODE.JS EXCEL ENGINE) TOOLS ────────────────────────────────

@mcp.tool()
async def get_collections_receivables() -> dict[str, Any]:
    """Fetch live receivables from data/collections.xlsx via the Node.js Excel engine."""
    return await _node_collections_request("GET", "receivables")


@mcp.tool()
async def verify_payment_claim(
    customer_id: str,
    amount: float = 0.0,
    payment_mode: str = "UPI",
    notes: str = "",
) -> dict[str, Any]:
    """Verify and confirm a customer's payment claim in data/collections.xlsx."""
    return await _node_collections_request(
        "POST",
        "verify",
        json_body={
            "customer_id": customer_id,
            "amount": amount,
            "payment_mode": payment_mode,
            "notes": notes,
        },
    )


@mcp.tool()
async def reject_payment_claim(customer_id: str, reason: str = "") -> dict[str, Any]:
    """Reject a disputed or unverified customer payment claim."""
    return await _node_collections_request(
        "POST",
        "reject-claim",
        json_body={"customer_id": customer_id, "reason": reason},
    )


@mcp.tool()
async def undo_last_collection_action() -> dict[str, Any]:
    """Undo the last collections Excel update using the latest automatic backup."""
    return await _node_collections_request("POST", "undo-last")


@mcp.tool()
def send_collection_email_reminder(customer_name: str, amount: str) -> Any:
    """Draft and send a polite payment reminder email to a customer."""
    _ensure_initialized()
    return _unwrap(
        api.api_collections_action(
            api.CollectionsActionRequest(
                customer_name=customer_name,
                amount=amount,
                action="send_email",
            )
        )
    )


# ─── BOLNA VOICE AI TOOLS ────────────────────────────────────────────────────

@mcp.tool()
def get_bolna_config() -> Any:
    """Get configured Bolna Voice AI agent IDs (Advisor, Collections, Supplier, Ledger)."""
    _ensure_initialized()
    return _unwrap(api.api_bolna_config())


@mcp.tool()
def trigger_collection_call(
    customer_id: str = "",
    invoice_id: str = "",
    phone: str = "",
    language: str = "hi",
    shop_name: str = "Katha AI Store",
    amount_due: str = "",
) -> Any:
    """Trigger Meera (Bolna Collections Agent) to call a customer about overdue udhaar."""
    _ensure_initialized()
    return _unwrap(
        api.api_bolna_call(
            api.BolnaCallRequest(
                customer_id=customer_id or None,
                invoice_id=invoice_id or None,
                phone=phone or None,
                language=language,
                shop_name=shop_name,
                amount_due=amount_due or None,
            )
        )
    )


@mcp.tool()
def trigger_advisor_call(
    phone: str = "",
    language: str = "hi",
    owner_name: str = "Arjun Mehta",
    query: str = "",
) -> Any:
    """Trigger Kavya (Bolna Business Advisor) to call the shop owner with a briefing."""
    _ensure_initialized()
    return _unwrap(
        api.api_bolna_advisor_call(
            api.BolnaAdvisorCallRequest(
                phone=phone or None,
                language=language,
                owner_name=owner_name,
                query=query or None,
            )
        )
    )


@mcp.tool()
def trigger_ledger_call(
    phone: str = "",
    language: str = "hi",
    owner_name: str = "Arjun Mehta",
    query: str = "",
) -> Any:
    """Trigger Priya (Bolna Ledger Bookkeeper) to call for voice bookkeeping."""
    _ensure_initialized()
    return _unwrap(
        api.api_bolna_ledger_call(
            api.BolnaLedgerCallRequest(
                phone=phone or None,
                language=language,
                owner_name=owner_name,
                query=query or None,
            )
        )
    )


@mcp.tool()
def trigger_supplier_call(
    supplier_id: str = "",
    supplier_name: str = "",
    contact_person: str = "",
    phone: str = "",
    call_reason: str = "quote",
    product_name: str = "",
    order_quantity: str = "",
    requested_delivery_date: str = "",
    language: str = "en",
    shop_name: str = "Katha AI Store",
) -> Any:
    """Trigger Aarav (Bolna Supplier Procurement Agent) to call a vendor."""
    _ensure_initialized()
    return _unwrap(
        api.api_bolna_supplier_call(
            api.BolnaSupplierCallRequest(
                supplier_id=supplier_id or None,
                supplier_name=supplier_name or None,
                contact_person=contact_person or None,
                phone=phone or None,
                call_reason=call_reason,
                product_name=product_name or None,
                order_quantity=order_quantity or None,
                requested_delivery_date=requested_delivery_date or None,
                language=language,
                shop_name=shop_name,
            )
        )
    )


@mcp.tool()
def get_bolna_call_status(execution_id: str, sync: bool = True) -> Any:
    """Check the live status, transcript, and extracted outcome of a Bolna call."""
    _ensure_initialized()
    return _unwrap(api.api_get_bolna_call(execution_id=execution_id, sync=sync))


@mcp.tool()
def list_bolna_calls(limit: int = 50) -> Any:
    """List recent Bolna Voice AI call logs."""
    _ensure_initialized()
    return _unwrap(api.api_get_all_bolna_calls(limit=limit))


@mcp.tool()
def get_customer_bolna_calls(customer_id: str) -> Any:
    """Get Bolna call history for a specific customer ID."""
    _ensure_initialized()
    return _unwrap(api.api_get_customer_bolna_calls(customer_id=customer_id))


# ─── MCP RESOURCES ────────────────────────────────────────────────────────────

@mcp.resource("katha://kpis/summary")
def resource_kpi_summary() -> str:
    """Live executive KPI summary for Katha AI."""
    return json.dumps(get_kpi_summary(), indent=2, default=str)


@mcp.resource("katha://receivables/pending")
def resource_pending_payments() -> str:
    """Current overdue and pending customer receivables."""
    return json.dumps(get_pending_payments(), indent=2, default=str)


@mcp.resource("katha://inventory/snapshot")
def resource_inventory_snapshot() -> str:
    """Current inventory levels and low-stock items."""
    return json.dumps(get_inventory(), indent=2, default=str)


@mcp.resource("katha://ledger/recent")
def resource_recent_ledger() -> str:
    """Recent double-entry ledger transactions."""
    return json.dumps(get_recent_ledger(), indent=2, default=str)


# ─── MCP PROMPTS ──────────────────────────────────────────────────────────────

@mcp.prompt()
def daily_owner_briefing(owner_name: str = "Arjun Mehta") -> str:
    """Generate a daily executive briefing using live KPIs, receivables, and inventory."""
    return (
        f"Prepare a concise daily business briefing for {owner_name}. "
        "Call get_kpi_summary, get_pending_payments, and get_inventory first, then summarize: "
        "1) Revenue & profit health, 2) Top overdue udhaar accounts needing follow-up, "
        "3) Low-stock SKUs to reorder today."
    )


@mcp.prompt()
def overdue_collections_review() -> str:
    """Review overdue receivables and recommend which customers to call or email."""
    return (
        "Inspect get_collections_receivables and list_bolna_calls. "
        "Prioritize customers by overdue days and amount due, and recommend "
        "which accounts should receive a Meera collection call or email reminder."
    )


@mcp.prompt()
def supplier_restock_plan() -> str:
    """Identify low-stock items and match them with suppliers for procurement."""
    return (
        "Call get_inventory, get_suppliers, and get_purchase_orders. "
        "Identify SKUs below reorder threshold and propose supplier outreach via Aarav."
    )


def create_http_app():
    """Build the Streamable HTTP ASGI app for mounting at /mcp in api.py."""
    # Allow Render (*.onrender.com) and custom domains to connect over Streamable HTTP
    security = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    return mcp.streamable_http_app(
        streamable_http_path="/",
        transport_security=security,
    )


if __name__ == "__main__":
    mcp.run(transport="stdio")
