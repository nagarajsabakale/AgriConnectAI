# AgriConnect AI — Initial Architecture

**Project title:** AgriConnect AI – An Intelligent Farmer-to-Market Direct Trading and Bidding Platform

This document describes the intended architecture at project initialization. It is a plan, not an implementation inventory.

## Components

### React/Vite frontend (`frontend/`)

The browser client will provide role-appropriate farmer, buyer and administrator experiences, marketplace discovery, listing and offer interactions, notifications, market visualizations and accessible language controls as they are implemented. It will call the Flask API and subscribe to authorized Socket.IO events. It will not contain API credentials or determine authoritative bidding outcomes.

### Flask backend (`backend/`)

The Flask service will own authentication and role authorization, API validation, listing lifecycle, bid submission/revision, offer decisions, allocation, transaction records, notifications, rewards and integration boundaries. Flask-JWT-Extended is the planned token mechanism; Flask-SocketIO will support realtime updates. Backend checks remain authoritative even when realtime events are used.

### PostgreSQL data layer

SQLAlchemy models and Flask-Migrate/Alembic migrations are planned. The relational model will include users and role profiles, listings and image metadata, bids and immutable revision history, transactions, notifications, market prices, reward records, products and sponsored offers. Foreign keys, constraints and indexes will support consistency and lookup needs.

For allocation, acceptance will run transactionally with appropriate row locking. It will check listing state/expiry, bid state, duplicate acceptance, and that accepted quantity plus the requested quantity does not exceed remaining inventory. Only explicit farmer acceptance reduces availability. The buyer's requested quantity is never silently changed. Database schema implementation belongs to a later task.

### Realtime and notifications

Socket.IO will communicate new/revised bids, relevant highest-price/quantity changes, farmer offer notifications, buyer decision notifications, expiry and accepted-allocation availability changes. Buyer-facing payloads must not reveal competing buyer identities; farmer views can show offer-maker details. Every mutating event maps to backend authorization and validation.

### AI and market information

Gemini calls, when implemented, will be made from the backend using `GEMINI_API_KEY`. Failures or exhausted quota will leave non-AI marketplace features usable. The assistant may explain information or recommendations but cannot finalize bids. Deterministic Python logic will perform calculations such as estimated net return. Market records will carry provenance and sample/live labels; no sample data will be represented as live. Agmarknet and data.gov.in are potential sources pending access and licensing checks.

### Deployment

The intended deployment is a Vite static site on Render, Flask/Socket.IO on a Render Web Service and PostgreSQL on Supabase. Deployment secrets belong in provider environment settings. Socket.IO transport configuration and CORS need to match deployment origins. Persistent image storage must be selected before production-style uploads; the web-service filesystem is not assumed persistent.

## Planned request flow

1. The user interacts with the React client.
2. The client makes an authenticated HTTP request or authorized Socket.IO connection to Flask.
3. Flask authenticates the user, checks role and validates the action.
4. SQLAlchemy persists changes in PostgreSQL inside a transaction where consistency requires it.
5. The service emits authorized updates and creates notifications after successful state changes.
6. Optional AI and external market-source calls are isolated so their unavailability does not block core trading.

## Security and integrity boundaries

- Keep credentials in environment configuration; never send secrets to the browser or commit them.
- Enforce farmer/buyer/admin authorization on the server.
- Expose anonymous competitor bid data to buyers while withholding identities.
- Enforce minimum prices, increment, listing expiry, allocation limits and bid states on the backend.
- Keep historical bid revisions and prevent duplicate allocation/overselling with transaction-safe database logic.
- Do not automatically accept offers. Payment processing is explicitly deferred.
