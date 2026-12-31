# WhatsFlow AI

**WhatsFlow AI** is a multi-tenant AI customer support, sales, and operations automation platform built with **FastAPI**, **PostgreSQL (`pgvector` + full-text search)**, **Google Gemini**, and **Next.js**. It unifies **Meta WhatsApp Cloud API**, **Twilio WhatsApp**, and an **embeddable Website Chatbox Widget** for platform operators, parent businesses, multi-branch retail/service stores, and end customers.

---

## Key Capabilities

### 1. Multi-Tenant Hierarchy (Platform → Business → Store)
- **Super Admin Console (`/admin`)**: Manages platform-wide settings, the single Global AI Assistant Name, WhatsFlow SaaS pricing plans (`WhatsFlow Core`, `WhatsFlow Pro`, `WhatsFlow Scale`), categorized role & feature permissions, Registered Business approvals, help requests, global message/escalation logs, and AI memory revisions.
- **Business Owner Console (`/business`)**: Allows parent businesses and SaaS networks to connect live tenant sync APIs, Webhooks, Security Vault passcodes, Co-Owners, custom Chatbox branding, Public Knowledge hooks, and monitor connected stores.
- **Store Owner Dashboard (`/`)**: Supports store-level catalog uploads, live API table connections, branch management, order capture, human agent takeover inbox, missed-demand tracking, and Team/Role permissions.

### 2. Omnichannel Messaging & Embeddable Chatbox Widget
- **WhatsApp Cloud API & Twilio (`/webhook/whatsapp`, `/webhook/twilio`)**: Role-aware routing across store owners, staff, business admins, platform super admins, and public customers, with interactive `#Code` workspace switching and store-vs-business separation.
- **Embeddable Chat Widget (`/embed/widget.js`)**: Lightweight script embed with live `/health` Online/Offline status detection, Settings modal (toggleable reply chime persisted in browser `localStorage`, Dark Mode, workspace-isolated Contact Help), starter suggestions, image upload preview, and playable voice notes with collapsible transcript display.

### 3. Multimodal Search & Hybrid RAG Knowledge Base
- **Visual Product Search**: Customers can upload product photos (`JPG`, `PNG`, `WebP`, `JFIF`, `HEIC`) matched against live catalog photos via SHA-256 caching and Gemini Vision verification (`POST /api/v1/widget/upload` and WhatsApp media).
- **Voice Notes & Transcription**: Built-in audio recording on web (`POST /api/v1/widget/audio`) and WhatsApp voice-note transcription with playback support. *(Note: `voice_worker/` contains optional real-time SIP telephony code that is currently paused while voice-note AI runs live.)*
- **Hybrid Knowledge Engine (`catalog_rag.py`)**: Combines PostgreSQL `pgvector` semantic similarity and `tsvector` keyword ranking across uploaded PDFs, pasted FAQ text, crawled URLs, and live REST API/Webhook feeds.

### 4. Orders, Payments & Safety Controls
- **Checkout & Webhooks**: Supports Bank Transfer, Pay on Delivery, Paystack (`/webhook/paystack`), and Flutterwave (`/webhook/flutterwave`) verification.
- **Human Takeover & Escalations**: Pause AI per conversation, capture unresolved escalations and missed customer demands, and export operational tables in **PDF**, **Excel (`.xlsx`)**, or **CSV**.
- **2-Step Admin AI Teaching**: Super Admins can teach or revert AI knowledge rules via the console or WhatsApp with explicit **Previous vs. New** `YES`/`NO` confirmation and revision rollback.

### 5. Installable Mobile, iPhone & Desktop Apps (`/downloads`)
- **Touch & Go Instant Install (PWA)**: Manifest (`manifest.json`), service worker (`sw.js`), and cross-browser install prompts supporting Android Chrome/Edge, iPhone/iPad Safari (*Share -> Add to Home Screen*), and Desktop Chrome/Edge.
- **Android APK (`frontend/android/`, `frontend/public/downloads/WhatsFlow.apk`)**: Capacitor 6 live-hosted Android wrapper targeting the live frontend URL with offline fallback, mic/camera/media permissions, and native file sharing/export hooks.
- **Windows Desktop App (`desktop/`)**: Electron desktop wrapper with single-instance lock, media permissions, native save dialogs for exports, and NSIS installer build scripts (`npm run build:win`).

---

## Repository Structure

```text
whatsflow-ai/
├── api.py                  # FastAPI application, webhooks, REST endpoints & /embed/widget.js
├── sales_agent.py          # Gemini AI orchestration, WhatsApp/Widget routing & live API tools
├── catalog_rag.py          # Hybrid RAG (pgvector + tsvector) ingestion, search & AI memory rules
├── db.py                   # PostgreSQL connection pool, schema DDL & SaaS plan/permission catalogs
├── auth.py                 # JWT auth, password hashing, IP rate limiting & role guards
├── payment_providers.py    # Paystack / Flutterwave payment link & top-up integrations
├── cloudinary_storage.py   # Media upload & retention cleanup helpers
├── email_service.py        # Verification, OTP passkey, escalation & digest email delivery
├── test_api.py             # Backend unit & integration test suite (pytest)
├── requirements.txt        # Python backend dependencies
├── .env.example            # Environment variable template
├── voice_worker/           # Optional real-time telephony worker (currently paused)
├── desktop/                # Electron Windows desktop wrapper & NSIS installer config
└── frontend/               # Next.js 16 + React 19 + TypeScript + Tailwind CSS UI
    ├── android/            # Capacitor 6 Android native project
    ├── public/downloads/   # Signed standalone WhatsFlow.apk distribution
    └── app/
        ├── page.tsx        # Store Owner Dashboard
        ├── business/       # Business Owner Console
        ├── admin/          # Super Admin Console
        └── downloads/      # Mobile, iPhone & Desktop Apps Hub (/downloads)
```

---

## Local Setup

### Prerequisites
- Python (tested on Python 3.14)
- Node.js (tested with `@types/node` ^20 / Next.js 16.5)
- PostgreSQL database (with `pgvector` extension enabled)
- Google Gemini API key (`GEMINI_API_KEY`)

### 1. Backend Setup
```bash
# Clone the repository
git clone https://github.com/hayZedTech/whatsflow-ai.git
cd whatsflow-ai

# Create and activate a virtual environment
python -m venv venv
# Windows (PowerShell):
.\venv\Scripts\Activate.ps1
# macOS / Linux:
source venv/bin/activate

# Install Python dependencies
pip install -r requirements.txt

# Configure environment variables
cp .env.example .env
# Edit .env with your DATABASE_URL, GEMINI_API_KEY, and optional payment/WhatsApp keys

# Start the FastAPI server
uvicorn api:app --reload --host 0.0.0.0 --port 8000
```

### 2. Frontend Setup
```bash
cd frontend
npm install
npm run dev
```

Open [http://localhost:3000](http://localhost:3000) in your browser (`/` for Store Dashboard, `/business` for Business Owner Console, and `/admin` for Super Admin Console).

---

## Running Tests

Run the backend test suite from the repository root:

```bash
pytest test_api.py -q
```

---

## Environment Variables

Refer to [`.env.example`](.env.example) for required and optional configuration values:
- `GEMINI_API_KEY` — Google AI Studio / Gemini API key
- `DATABASE_URL` — PostgreSQL connection string
- `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_ACCESS_TOKEN` — Meta WhatsApp Cloud API credentials
- `PAYSTACK_SECRET_KEY`, `FLUTTERWAVE_SECRET_KEY`, `FLUTTERWAVE_WEBHOOK_HASH` — Payment gateway secrets
- `CLOUDINARY_URL` (or cloud name/key/secret) — Media hosting for chatbox images and voice notes
