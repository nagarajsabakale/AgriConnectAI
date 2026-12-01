# AgriConnect AI – An Intelligent Farmer-to-Market Direct Trading and Bidding Platform

AgriConnect AI is an AI-powered agricultural marketplace and direct farmer-to-buyer trading platform. This repository is being initialized for a 24-hour hackathon prototype built by a two-person team. The first development priority is a reliable, demonstrable local application with transparent bidding and farmer-controlled offer decisions.

## Problem statement

Farmers can lose bargaining power when they depend on intermediaries and may have difficulty finding genuine buyers or comparing prices. Buyers need a straightforward way to discover available produce, compare offers and communicate directly with farmers. AgriConnect AI plans to connect these groups in one marketplace, with transparent competitive bidding and clearly identified market information.

## Project objectives

- Give farmers a direct channel to publish produce and evaluate buyer offers.
- Help buyers find and compare available agricultural products.
- Keep quantity allocation and offer acceptance under explicit farmer control.
- Provide useful agricultural guidance and market context without presenting sample data as live data.
- Make the prototype understandable, accessible and feasible to demonstrate within the hackathon.

## Planned features

These are project goals, not claims that the features are implemented yet.

- Farmer, buyer and administrator registration, authentication, role authorization and profiles.
- Separate farmer and buyer dashboards with listings, offers, sales, earnings, notifications and relevant summaries.
- Produce listings with crop/category, images, quantity/unit, quality, harvest date, expected and minimum prices, location, expiry and status.
- Buyer marketplace search and filters for crop, category, location and price.
- Ascending competitive bids; buyers see competing prices and quantities anonymously, while farmers can identify offer makers.
- Bid revisions with history, minimum-price and increment validation, expiry checks, and farmer-controlled acceptance or rejection.
- Partial-quantity allocations with transaction records, database transaction/locking protections, and no overselling. Bids are offers, not inventory reservations; only accepted quantities reduce availability. The server must never silently reduce a requested quantity or automatically accept the highest bid.
- Listing expiry, closure and relisting of remaining produce.
- Flask-SocketIO updates and notifications, backed by server-side validation.
- Optional Gemini agricultural assistant that explains information and recommendations; deterministic backend logic remains responsible for calculations and decisions. The app should remain usable when the API is unavailable.
- Market intelligence with clearly labelled sample data when verified live data is unavailable; potential sources include Agmarknet and data.gov.in.
- English and Kannada accessibility goals, with only actually implemented/tested translations and voice features represented as supported.
- Backend reward balances and history, agricultural equipment/products, and clearly labelled sponsored/sample offers.
- Administrator tools for users, listings, bidding activity, products, offers and basic statistics.
- Meaningful Chart.js views for market comparisons, trends, bidding, sales and platform activity where the data supports them.

Farmer-specific gateway integration is implemented for local use, while genuine provider sandbox transactions and real-money processing remain unverified. Advanced logistics, native mobile applications, blockchain and unnecessary enterprise infrastructure are outside the current prototype scope.

## Technology stack

| Area | Planned technology |
|---|---|
| Frontend | React.js, HTML, CSS, JavaScript, Vite |
| Backend | Python 3.11, Flask, Flask-SocketIO |
| Database | PostgreSQL, SQLAlchemy, Flask-Migrate/Alembic |
| Authentication | Flask-JWT-Extended |
| AI assistant | Google Gemini API via backend environment configuration |
| Charts | Chart.js |
| API verification | Postman |
| Source control | Git and GitHub |
| Hosting target | Render Static Site, Render Web Service, Supabase PostgreSQL |
| Optional later packaging | Docker |

No alternative backend/database framework is planned. scikit-learn is considered only if a defensible feature can be built from suitable data within the project timeframe.

## Planned architecture

- `frontend/`: React/Vite client; user-facing screens and browser capabilities. Secrets and business-rule authority stay on the backend.
- `backend/`: Flask API and Socket.IO server; authentication/role checks, listing and bid validation, transaction handling, notifications, rewards and integrations.
- PostgreSQL: relational storage for users/profiles, listings/images metadata, bids/history, transactions, notifications, market data, rewards, products and sponsored offers. Schema and migrations will be added with the database implementation task.
- Realtime: Socket.IO emits relevant bid and availability updates; emitted events never replace server-side authorization or validation.
- AI: server-side Gemini integration through an environment variable, with a graceful unavailable/quota-exhausted path. Deterministic application logic computes financial and allocation results.
- Deployment: Render-hosted frontend and Flask service with Supabase PostgreSQL. Persistent image storage and production deployment settings need a deliberate design before production-style uploads.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the initial component and data-flow outline.

## Development environment

The target development environment is Windows 11. The project brief reports Python 3.11.9, Node.js 26.13.1, npm 11.20.0, Git 2.56.0, PostgreSQL 18.7, and an existing project virtual environment at `.venv`. During initialization, the `.venv` Python executable reported Python 3.11.9; Node, npm and Git reported the versions above. The repository was not previously initialized as a Git repository.

PowerShell execution policy should not be changed. Use the virtual environment's direct executable path and `npm.cmd` where needed. Never put secrets in source control; `.env.example` contains variable names and safe placeholder values only.

## Backend setup

The backend provides a Flask application factory, PostgreSQL-backed SQLAlchemy setup, Flask-Migrate, health and authentication routes, farmer listings, buyer marketplace, bidding and partial allocations. The root `.env` file is not included in Git; `.env.example` contains placeholders only. If `.env` is absent, create it locally and fill in values privately. Do not paste credentials into source files or commit `.env`.

From PowerShell at the project root:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env } else { Write-Output '.env already exists; leaving it unchanged.' }
notepad .env
& 'C:\AgriConnectAI\.venv\Scripts\python.exe' -m pip install -r backend\requirements.txt
```

Edit `.env` locally. Set `SECRET_KEY` and `JWT_SECRET_KEY` to separate private random values. Set `DATABASE_URL` to the connection URL for the existing `agriconnect_db` database, using the `postgresql+psycopg://` SQLAlchemy driver form. Set `FRONTEND_ORIGIN` to the frontend origin for later browser integration. Keep credentials private. `GEMINI_API_KEY` is not used by the authentication foundation.

Run the development server from the project root:

```powershell
& 'C:\AgriConnectAI\.venv\Scripts\python.exe' backend\run.py
```

In another PowerShell window, check the API:

```powershell
Invoke-RestMethod http://127.0.0.1:5000/api/health
```

When `DATABASE_URL` is configured and PostgreSQL is reachable, the response reports `database: connected`. If configuration or connectivity is unavailable, the endpoint returns HTTP 503 with a safe `database: unavailable` response. The endpoint performs `SELECT 1`; it does not create or modify tables.

### Registration and login APIs

Register a farmer or buyer with `POST /api/auth/register` and a JSON body containing `full_name`, `email`, `phone`, `password`, and `role`. The role must be explicitly `FARMER` or `BUYER`; public `ADMIN` registration is rejected. Emails are normalized to lowercase, phone numbers must contain exactly 10 digits, and passwords must contain at least 8 characters.

```json
{
  "full_name": "Example Farmer",
  "email": "farmer@example.com",
  "phone": "9876543210",
  "password": "ExamplePassword123",
  "role": "FARMER"
}
```

Login with `POST /api/auth/login` and `email` and `password`. A successful response includes a JWT access token and a safe user record. Password hashes are stored in PostgreSQL and are never included in API responses.

### JWT and role authorization

Send the access token on protected requests as `Authorization: Bearer <access_token>`. Tokens expire after 30 minutes. The server reloads the user and checks that the account is active for every protected request. `GET /api/auth/me` returns the current safe user record. Temporary verification routes are `GET /api/auth/admin-test`, `/api/auth/farmer-test`, and `/api/auth/buyer-test`; they require the matching role. Missing or invalid tokens return 401, and insufficient roles return 403.

### Initial administrator setup

After database migrations are applied, run the one-time CLI command from the backend directory. It prompts for the name, email, phone and a hidden, confirmed password. It refuses to create an administrator if one already exists. There is no automatic administrator creation at app startup.

```powershell
Push-Location backend
& 'C:\AgriConnectAI\.venv\Scripts\python.exe' -m flask --app run create-admin
Pop-Location
```

### Database migrations

The migrations create the `users`, `crop_listings`, `bids`, `bid_history` and `trade_allocations` tables, with role, quantity, price and status constraints. The bidding migration adds indexes and does not alter the existing users or crop-listing columns. To apply pending revisions to the configured database:

The current migration head is `20261201_06`.

```powershell
Push-Location backend
& 'C:\AgriConnectAI\.venv\Scripts\python.exe' -m flask --app run db upgrade
Pop-Location
```

For later schema changes, use `flask db migrate -m "describe change"`, inspect the generated file, then apply it with `flask db upgrade`. Do not use a test URL that points at the development database.

### Farmer crop listing API

All listing routes except image retrieval require a bearer token. Creating, listing your own records, updating and cancelling require the `FARMER` role. A farmer ID always comes from the verified token. Authenticated users of any role can view a listing by ID.

Create a listing with `POST /api/listings` using JSON (image omitted) or `multipart/form-data` (file field named `image`). A multipart form can use the same field names as this example:

```json
{
  "crop_name": "Tomato",
  "variety": "Roma",
  "description": "Freshly harvested tomatoes",
  "total_quantity": "125.500",
  "quantity_unit": "kg",
  "quality_grade": "A",
  "harvest_date": "2026-11-25",
  "expected_price": "24.50",
  "minimum_price": "20.00",
  "location": "Mysuru, Karnataka",
  "expiry_time": "2026-12-15T18:00:00+05:30"
}
```

`harvest_date` is optional and, when supplied, uses `YYYY-MM-DD`. `expiry_time` is required, must include a timezone, and must be in the future. Supported quantity units are `kg`, `g`, `quintal`, `ton`, and `piece`. Quantities are stored as PostgreSQL `NUMERIC(14,3)` and prices as `NUMERIC(12,2)`; API responses serialize them as decimal strings. New listings start with zero accepted quantity, remaining quantity equal to total quantity, and `OPEN` status.

Available routes:

- `GET /api/listings/my` — farmer's own listings, newest first; refreshes expired `OPEN` or partially sold listings to `EXPIRED` while preserving sold-out state.
- `GET /api/listings/<listing_id>` — retrieve an authenticated listing; also refreshes expiry status.
- `PUT /api/listings/<listing_id>` — update supplied editable fields while the owned listing is `OPEN` and has no accepted quantity. Omitted fields retain their current values. Server-managed fields such as owner, status and quantities are rejected.
- `PATCH /api/listings/<listing_id>/cancel` — set an owned, unallocated `OPEN` listing to `CANCELLED`; records are not deleted.
- `GET /api/listings/images/<generated_filename>` — retrieve an uploaded listing image.

Images are optional and limited to JPEG, PNG, or WEBP, with a 5 MB request limit. The backend checks the extension and file signature, stores files under `uploads/crop-listings` using random server-generated names, and keeps only that name in PostgreSQL. Local disk storage is for the prototype; persistent hosted image storage still needs to be selected before production deployment.

### Buyer marketplace

The buyer interface uses these authenticated endpoints:

- `GET /api/marketplace/listings` — eligible `OPEN` and `PARTIALLY_SOLD` listings with remaining quantity and future expiry.
- `GET /api/marketplace/listings/<listing_id>` — one eligible listing and the farmer's display name, without email or phone.

Browse filters are `search` (crop/variety), `location`, `min_price`, `max_price`, `quality`, and `sort` (`newest`, `price_low`, `price_high`). Pagination uses `page` (default 1) and `per_page` (default 12, maximum 50). Results are filtered and sorted in PostgreSQL. For example:

```text
GET /api/marketplace/listings?search=tomato&location=Mysuru&min_price=10&max_price=40&quality=A&sort=price_low&page=1&per_page=12
```

The response `data` includes `items`, `page`, `per_page`, `total`, and `pages`. Public listing data omits farmer contact and account credentials. The React app includes buyer login/registration, marketplace filters, pagination, listing detail and bidding. Farmer login provides listing creation/editing, personal listings and received bid decisions; admin registration is not offered.

### Bidding and allocations

Buyer routes require a `BUYER` bearer token. `POST /api/bids` creates an active offer with `listing_id`, `bid_price` (₹ per unit) and `requested_quantity`. The minimum is the listing's minimum price when no active offer exists, otherwise the highest active price plus ₹1 per unit. A buyer can revise the same active bid with `PUT /api/bids/<bid_id>`; each revision is recorded in `bid_history`. `PATCH /api/bids/<bid_id>/withdraw` withdraws an active bid. `GET /api/bids/buyer` returns that buyer's bid history, and `GET /api/bids/listing/<listing_id>` shows competing offers without buyer identity.

Farmers can use `GET /api/bids/farmer` to review offers on their own listings and see buyer contact details. `PATCH /api/bids/<bid_id>/accept` or `/reject` records the farmer's decision. Accepting allocates the bid's requested quantity only if it still fits the remaining inventory; it never silently truncates a quantity. Listing and bid rows are locked during allocation, and each accepted bid has a unique `trade_allocations` record. Active bids can still be decided after listing expiry, while new bids and revisions are blocked. Payment is a separate event and does not mean crop delivery is complete. The React client refreshes bid feeds by polling; Socket.IO is not currently used.

### Payment foundation and gateway integration

The additive `20261201_04` migration extends the allocation-linked payment ledger with encrypted, administrator-reviewed farmer gateway credentials and signed webhook audit records. The payment API and React workflow are described in [Farmer-specific gateway payments](#farmer-specific-gateway-payments) below. Amount and parties are derived from the accepted allocation. Manual UTRs, screenshots, browser redirects, and webhook status alone do not mark a payment paid; AgriConnect checks the authenticated gateway order-status API. Payment is separate from delivery. Refunds and payouts are not implemented. Invoice generation and reporting are described in [Invoices and transaction reports](#invoices-and-transaction-reports). Genuine provider sandbox transactions have not been performed, and direct settlement depends on each farmer's separately provisioned and ownership-verified merchant account.

### Agricultural assistant

The authenticated, farmer-only `POST /api/assistant/chat` endpoint accepts a `message`, optional `history` (up to 12 user/assistant messages), and optional `language` (`en`, `kn`, or `hi`). It returns `data.reply` and `data.language`. Conversation history is supplied by the current chat and is not stored in PostgreSQL. Configure `GEMINI_API_KEY` on the Flask backend; `GEMINI_MODEL` defaults to `gemini-3.8-flash`, and `GEMINI_TIMEOUT_SECONDS` defaults to 20. Transient 500/502/503/504 and network failures are retried at most twice; retry delays use exponential backoff, jitter and a capped `Retry-After` when provided. `GEMINI_MAX_RETRIES`, `GEMINI_RETRY_BASE_SECONDS`, and `GEMINI_RETRY_MAX_DELAY_SECONDS` tune the policy within hard safety limits. If the key is missing or the provider remains unavailable, the API returns a clear error instead of a simulated answer. The React farmer workspace includes the chat, language selector, example questions and new-chat control. The assistant provides general information only, does not make selling decisions, and has no connected live market, scheme, or weather source.

#### Voice interaction

The farmer assistant optionally supports browser-native speech recognition and speech synthesis for **English (`en` → `en-IN`), Kannada (`kn` → `kn-IN`), and Hindi (`hi` → `hi-IN`) only**. Voice input uses `SpeechRecognition` or `webkitSpeechRecognition`, and places recognized words in the editable composer; the farmer must review and press Send. Voice playback is started manually per new assistant response and requires a device/browser voice in the selected language. Kannada or Hindi text is not read using an unrelated English voice when a suitable voice is missing.

Support varies by browser and operating system. The interface checks API availability at runtime; text chat remains available when speech APIs are unsupported. Browser speech recognition may require an internet connection and a browser-provided recognition service, so this is not an offline speech feature. Microphone access is requested only when the farmer starts listening; browsers generally require a secure context (HTTPS or local development on localhost). Speech synthesis voices depend on voices installed or exposed by the browser/OS and may load asynchronously.

If the microphone control is unavailable, try a browser with Web Speech recognition support, check site microphone permission and OS input-device settings, and use the text composer as a fallback. If playback reports that a Kannada or Hindi voice is unavailable, install/enable that language voice in the OS/browser, restart the browser, and try again. This feature does not add support for all 22 scheduled Indian languages.

### React frontend

The frontend uses JavaScript, React and Vite. Its API base URL defaults to `http://127.0.0.1:5000/api`; override it in `frontend/.env.local` using `VITE_API_BASE_URL` if needed. Tokens are kept in `localStorage` for this demo and sent as bearer tokens. No database or AI secrets are exposed to Vite.

Start Flask in one PowerShell window from the project root:

```powershell
& 'C:\AgriConnectAI\.venv\Scripts\python.exe' backend\run.py
```

Start Vite in a second PowerShell window:

```powershell
if (-not (Test-Path frontend\.env.local)) { Copy-Item frontend\.env.example frontend\.env.local }
Push-Location frontend
npm.cmd install
npm.cmd run dev
Pop-Location
```

Open the local URL Vite prints (normally `http://127.0.0.1:5173`). Flask allows browser requests from the configured `FRONTEND_ORIGIN` and permits the `Authorization` and `Content-Type` headers. On a 401 the interface clears the expired session and returns to sign-in; 403, API and network errors are shown in the interface.

Run automated tests and check dependency consistency from the project root:

```powershell
Push-Location backend
& 'C:\AgriConnectAI\.venv\Scripts\python.exe' -m pytest -q
Pop-Location
& 'C:\AgriConnectAI\.venv\Scripts\python.exe' -m pip check
```

Authentication and crop-listing API tests use an in-memory repository fake and test-only JWT signing keys; image tests use a temporary directory. They do not connect to or modify PostgreSQL. Health connectivity success and failure tests use mocks; the optional `TEST_DATABASE_URL` health test performs only `SELECT 1`. Never point tests at the development database if they may write to it.

## Project roadmap

1. Project foundation and configuration (completed).
2. Authentication and role authorization (implemented and verified against PostgreSQL).
3. Farmer crop listing API and interface (implemented).
4. Buyer marketplace API and React interface (implemented).
5. Bidding, bid history, partial allocation, listing expiry and transaction safety (implemented and integration-verified).
6. Realtime events and notifications.
7. Text agricultural assistant and market-intelligence interface with an official-data synchronization boundary (implemented; provider access remains unverified).
8. Rewards ledger and farmer-facing policy/history view (implemented); equipment marketplace and sponsored offers remain future work.
9. Administrator dashboard, meaningful analytics, deployment and GitHub submission preparation.

Each development task will be implemented and reported independently. The bidding invariants above remain mandatory throughout implementation. Payment integration is now present behind reviewed farmer-merchant mappings; the current local gateway webhook restriction and lack of actual provider credentials still limit end-to-end sandbox verification.

## Repository status

Current implementation includes the Flask backend foundation, health check, authentication and role authorization, editable farmer and buyer account profiles, farmer crop listing APIs, buyer marketplace, bids, bid history, partial trade allocations, a Gemini-powered text agricultural assistant, browser voice controls, a transactional rewards ledger and a React/Vite interface. Agricultural Market Intelligence includes an additive data model and migration, authenticated observation/analysis APIs, an admin-only provider synchronization boundary, and a React dashboard. Official API access and genuine market records remain unverified because the data.gov.in API details page currently reports that the identified endpoint does not exist. Migration head is `20261201_06`. Allocation payments use separate reviewed farmer gateway credentials, a gateway REST client, authenticated status refresh, and a signed webhook receiver. Immutable invoices and role-scoped transaction reports are available for verified payment records. Genuine provider transactions have not been performed. The assistant requires a backend `GEMINI_API_KEY`.

## Agricultural Market Intelligence

The Market Intelligence view shows only imported observations. It does not seed sample prices, claim live prices, calculate demand, or predict future prices. Available recorded values are normalized to ₹/quintal only when the source unit is identified as Rs/Quintal; other units are rejected without conversion.

### Official source review and access status

The selected source is the Department of Agriculture and Farmers Welfare / Directorate of Marketing and Inspection Agmarknet-derived dataset on the Government of India's data.gov.in platform. The catalog title is **Current Daily Price of Various Commodities from Various Markets (Mandi)**. The API details page identifies resource ID `9ef84268-d588-465a-a308-a864a43d0070` and the resource path `/resource/9ef84268-d588-465a-a308-a864a43d0070`, but it currently states that the API for this resource does not exist and offers “Request API.” Thus this implementation includes a guarded provider adapter, but live API access has **not** been established and no genuine records have been imported. Obtain the API/resource access from data.gov.in before treating the adapter as operational. A key is required by the data.gov.in API convention and must be supplied privately; never put it in frontend configuration or source control. The API resource is paginated (`offset`, `limit`) in the data.gov.in API pattern; the adapter caps a synchronization at 20 pages of 100 records and uses a 15-second request timeout. No provider rate limit or precise update interval was documented on the resource page, so do not infer one. The catalog says daily granularity; it does not guarantee that every market reports each day.

Official references: [data.gov.in dataset catalog](https://www.data.gov.in/resource/variety-wise-daily-market-prices-data-commodity), [data.gov.in API details for current daily mandi prices](https://www.data.gov.in/apis/9ef84268-d588-465a-a308-a864a43d0070), [Agmarknet-derived catalog description](https://kerala.data.gov.in/catalog/current-daily-price-various-commodities-various-markets-mandi), [eNAM Trading Details](https://www.enam.gov.in/web/trading-details), and [Government Open Data License India](https://www.data.gov.in/sites/default/files/GODL.pdf). eNAM presents trading details, including price and commodity arrival/traded quantities, but this review did not establish a documented unrestricted public API suitable for this backend; it was not selected. The data.gov.in catalog describes Government Open Data License-India attribution.

### Configuration and synchronization

Set these values in the project-root `.env` after obtaining source access:

```text
DATA_GOV_IN_API_KEY=your-private-data-gov-in-key
DATA_GOV_IN_RESOURCE_ID=9ef84268-d588-465a-a308-a864a43d0070
```

Restart Flask after configuration changes. An authenticated ADMIN can initiate a manual refresh with `POST /api/market-intelligence/sync`. A missing key or provider/API failure returns an error; it does not report success or delete existing observations. Synchronization is capped and protected by a PostgreSQL transaction advisory lock. Source credentials are sent only to the backend provider request and are not logged or returned. API key quota/rate-limit policies need confirmation from the data.gov.in account/API page before repeated synchronization.

### Database and units

Migration `20261201_01` adds `market_price_observations` and `market_sync_state`; it leaves existing users, listings, bids, and allocations untouched. Apply it from `backend` with `python -m flask --app run db upgrade` after reviewing the migration. The observation table stores source, retrieval timestamp, original record, original unit, and a normalized ₹/quintal unit. A natural key based on source, commodity, variety, state, district, market, and arrival date upserts a changed record for the same market/day while retaining older arrival dates. Duplicate rows within one provider response resolve to the final upsert for that key.

### API endpoints

All read endpoints require a valid JWT (farmer, buyer, or admin). Manual sync requires ADMIN.

- `GET /api/market-intelligence/summary` — counts, latest arrival date, last successful sync and sync status.
- `GET /api/market-intelligence/commodities` — commodities actually present in stored observations.
- `GET /api/market-intelligence/locations?state=...&district=...` — recorded locations.
- `GET /api/market-intelligence/prices` — filters: `commodity`, `state`, `district`, `market`, `date` or `start_date`/`end_date`, `sort_by`, `sort_order`, `page`, `per_page`.
- `GET /api/market-intelligence/trends` — same location and date filters; includes mean modal price and first-to-last observed change. Missing dates are not interpolated; a trend requires at least two observations.
- `GET /api/market-intelligence/compare?commodity=...&markets=Market%20A,Market%20B` — latest observation per market, limited to observations within seven days and compatible units.
- `GET /api/market-intelligence/recommendations?commodity=...&state=...&district=...&expected_price=...` — price-only comparison. Quantity is not used to imply capacity or profitability.
- `POST /api/market-intelligence/sync` — admin-only controlled provider refresh.

Recommendations are sorted by recent observed modal price and explicitly exclude transport, fees, quality differences and other costs. The highest observed price is not represented as the most profitable outcome. The selected dataset does not expose a reliable demand-volume field through the reviewed resource, so demand is reported unavailable. No price prediction is provided. The page uses data-driven inline SVG charts because this repository does not currently include Chart.js or a React Chart.js package; only returned observations are drawn.

Until data.gov.in activates/provides access for the resource and a valid key is configured, the empty-state interface is expected and appropriate. No real market records or live provider access were verified in this implementation phase.

### Rewards and points

Rewards are internal demo credits. They are not money, cannot be transferred, and currently cannot be exchanged for products. `GET /api/rewards/summary`, `GET /api/rewards/transactions?page=1&per_page=20`, and `GET /api/rewards/policy` require a bearer token and return only the authenticated user's own information. The farmer dashboard's **Rewards** section displays balance, totals, activity, the current policy, and the future equipment marketplace notice. Buyers may query the same authenticated read APIs, but there is no buyer rewards dashboard.

| Activity | Points | Status and condition |
| --- | ---: | --- |
| Farmer completes initial profile | 20 | Disabled: there is no separate profile-completion flow; signup alone is not treated as completion. |
| Farmer creates first valid crop listing | 10 | Enabled after the validated listing is persisted. |
| Farmer's first trade allocation accepted | 25 | Enabled after the accepted allocation is persisted. This is not a payment or completed sale. |
| Buyer completes initial profile | 20 | Disabled: there is no separate profile-completion flow. |
| Buyer places first valid bid | 5 | Enabled after the first valid bid is persisted; revisions do not qualify. |

Points are calculated as the sum of an append-only `reward_transactions` ledger; there is no mutable user balance. Each record stores signed points, transaction type, reason, optional related entity, timestamp, and a unique idempotency key. Credits are written inside the same database transaction as the qualifying listing, bid, or allocation. PostgreSQL user-row locks serialize first-activity awards, while the unique ledger key is the database-level duplicate guard. A PostgreSQL trigger rejects ledger updates and deletes. Accepted allocations have no cancellation or modification workflow, so no allocation reversal trigger is enabled. Invalid listing or bid requests do not qualify. The policy values live in `backend/app/rewards_policy.py`.

The service includes an internal debit primitive with balance checks and idempotency for a future trusted redemption workflow. No public API can debit points or create/adjust ledger entries. There is no admin adjustment endpoint, redemption catalog, fulfilment, sponsor offer, or actual equipment marketplace. Migration `20261201_02` adds only the new ledger table, index, constraints, and append-only trigger; it preserves existing business records.

### Farmer-specific gateway payments

An accepted buyer allocation is the sole source of payment parties and amount. AgriConnect creates one stable payment record per allocation, authenticates to the separately running Laravel gateway with that farmer's own merchant API key and secret, selects only an active PhonePe PG or Paytm PG account, and rejects the gateway's account-less internal simulator. Repeated requests reconcile by the stable `client_order_id`; a timeout with an unconfirmed order is put under review and is never retried as a new order.

Farmers can submit a gateway merchant reference at `POST /api/payments/merchant-profile`. That mapping remains `PENDING_VERIFICATION` until an administrator supplies gateway credentials and explicitly confirms out-of-band that the merchant identity and settlement arrangement belong to the farmer. Administrator entry does not itself prove settlement ownership. Merchant API and optional webhook secrets are encrypted with Fernet using the dedicated `GATEWAY_CREDENTIAL_ENCRYPTION_KEY`; only a keyed fingerprint is used to prevent one gateway API key from being assigned to multiple farmers. The key is required at runtime and must be generated and stored privately in the root `.env`:

```powershell
& 'C:\AgriConnectAI\.venv\Scripts\python.exe' -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Copy the generated value privately to `.env` as `GATEWAY_CREDENTIAL_ENCRYPTION_KEY`, then restart Flask. Do not place the generated value in `.env.example`, source control, frontend configuration or chat. Configure `GATEWAY_BASE_URL=http://127.0.0.1:8000`, `GATEWAY_TIMEOUT_SECONDS=10`, and `GATEWAY_WEBHOOK_TOLERANCE_SECONDS=300` as needed. Sandbox mappings require the gateway's `test_key_` API key. The gateway account must have an active PhonePe PG or Paytm PG provider account, preferably marked default. Provider credentials remain only in the gateway.

Buyers can view accepted allocations at `GET /api/payments/allocations/eligible`, initiate at `POST /api/payments/allocations/<allocation_id>`, and request an authenticated status refresh at `POST /api/payments/<payment_id>/refresh`. A signed webhook receiver is available at `POST /api/payments/webhook`; it checks the exact raw-body HMAC-SHA256 signature (`timestamp.body`), timestamp tolerance, merchant-specific secret, event ID and sequence, then confirms status through the authenticated gateway order-status API before changing a payment to `PAID`. Webhook audit rows omit customer details and secrets. Payment state is separate from delivery state; paid allocations are not automatically closed or marked delivered.

The gateway API sends `X-Api-Key` and `X-Api-Secret` and returns order fields including `order_id`, `client_order_id`, `amount`, `currency`, `status`, `environment`, `payment_provider`, `sandbox_mode`, and `payment_url`. Authenticated API credentials bind gateway responses to the admin-reviewed merchant mapping; gateway response bodies do not include a separate merchant ID. Provider sandbox mode is accepted only when the gateway response says `sandbox_mode=provider`. An actual PhonePe or Paytm sandbox login/payment remains unverified until the owner supplies and tests that merchant's authorized sandbox account.

Local demo startup order:

1. Start the gateway at `http://127.0.0.1:8000` using its own Laravel/MySQL setup.
2. Start AgriConnect Flask with the configured PostgreSQL database and private gateway encryption key using the command above in the React section.
3. Start Vite as documented above and sign in to AgriConnect.

The intended gateway callback URL is `http://127.0.0.1:5000/api/payments/webhook`. The currently installed gateway's `SafeUrl` webhook validator rejects loopback/private addresses, including localhost, so it cannot deliver webhooks to this local callback. No gateway source change or tunnel was made. Local status refresh works through authenticated order-status requests; webhook delivery needs a separately authorized gateway-side sandbox-safe local callback capability before it can be demonstrated. If webhook delivery is later enabled to a permitted HTTPS endpoint, gateway outbox delivery requires its queue worker; no worker was started for this implementation.

### Invoices and transaction reports

The additive `20261201_05` migration adds a unique invoice snapshot per payment and a PostgreSQL trigger that rejects invoice updates and deletes. A final invoice is written in the same transaction as the server-side, gateway-verified `PAID` transition. It captures buyer and farmer contact details, crop/listing details, accepted quantity and price, payment references, currency, invoice number and issue date. Later profile or listing edits do not alter the snapshot. Invoice PDFs are rendered from that snapshot on demand; filenames use the generated invoice number. No pro-forma invoices are issued.

`GET /api/invoices` lists final invoices visible to the authenticated buyer, farmer, or administrator. `GET /api/invoices/<invoice_id>` returns the immutable snapshot and `/api/invoices/<invoice_id>/pdf` downloads it. `GET /api/transactions/report` returns role-scoped transaction activity and summary. Use `period=daily`, `weekly`, `monthly` (default), or `custom&start_date=YYYY-MM-DD&end_date=YYYY-MM-DD`. Matching CSV and PDF downloads are available at `/api/transactions/export.csv` and `/api/transactions/export.pdf` with the same filters. Reports are filtered by UTC payment activity date (verified paid time, otherwise payment creation time). Only verified provider `PAID` records count toward completed value; pending, unverified and simulator records are excluded from completed totals, and simulator records are omitted from transaction reports. Provider sandbox results remain labelled as sandbox and are not represented as real transfers.

Invoices are transaction records, not tax documents. No GSTIN, tax rate, tax calculation, GST-compliance claim, refund, or credit note is included.

### Farmer and buyer account management

`GET /api/auth/profile` returns the authenticated farmer or buyer's editable profile and a role-specific completion checklist. `PATCH /api/auth/profile` accepts only `full_name`, `email`, and `phone`; email and phone must be unique, and phone is exactly 10 digits. Profile photos use `POST /api/auth/profile/photo` with multipart field `photo`; JPEG, PNG, and WEBP images up to 2 MB are decoded, orientation-corrected, re-encoded as JPEG, and stripped of embedded metadata. `GET` and `DELETE /api/auth/profile/photo` are authenticated and return/remove only the current user's photo.

`POST /api/auth/password/change` requires the current password and a new password of at least 12 characters with uppercase, lowercase, and a number. Password changes and resets invalidate existing JWT sessions. `POST /api/auth/password/forgot` returns the same account-neutral response for known and unknown addresses, applies a per-IP request limit, and sends a single-use link only when private SMTP configuration is available. `POST /api/auth/password/reset` accepts the emailed token and new password; only the token hash is stored, tokens expire after 30 minutes, and used/replaced tokens are invalidated. Reset links use the URL fragment so the token is not sent in HTTP request paths or referrer headers. Configure `MAIL_SERVER`, `MAIL_PORT`, optional `MAIL_USERNAME` and `MAIL_PASSWORD`, `MAIL_DEFAULT_SENDER`, `MAIL_USE_TLS=true`, and `PUBLIC_APP_URL` privately in the root `.env`. SMTP TLS is required. Reset email delivery has not been tested against a real mail provider.

Buyer profile completion covers name, email, phone, and photo. Farmer completion also requires an approved, ownership-verified gateway mapping with credentials configured; a submitted reference alone never counts as complete. Payment mapping statuses are presented as Not submitted, Pending verification, Approved, Rejected, or Suspended. Profile photos are stored under the ignored local uploads directory; configure private persistent storage before deploying beyond local development.
