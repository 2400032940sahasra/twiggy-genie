# Twiggy Genie

Twiggy Genie is a food-discovery and ordering application built around the provided restaurant and dish datasets. It includes a FastAPI Commerce API, an authenticated Streamable HTTP MCP server, and a responsive browser client.

## What is implemented

- Signup, login, profile updates, PBKDF2-HMAC-SHA256 password hashes, expiring bearer sessions, and logout/revocation.
- SQLite persistence for accounts, sessions, user profiles, carts, order previews, and orders.
- Restaurant/menu lookup, open-restaurant and dish filters, dietary/allergen checks, budgets, carts, order preview, confirmation, tracking, and cancellation.
- Eight authenticated MCP tools at `/mcp`, each backed by the Commerce API.
- Responsive web client that calls the Commerce API and MCP tools for recommendations, cart updates, preview, placement, tracking, and cancellation.
- Optional streamed AI narration. It uses an OpenAI-compatible Chat Completions endpoint only when `OPENAI_API_KEY` is configured; without a key, the UI continues to show filtered menu results and clearly reports that streaming is unavailable.
- A deterministic evaluator for 25 or all 40 supplied intents, plus an authenticated MCP end-to-end test.

The provided dataset has 120 restaurants and 3,000 dishes. Delivery travel-time/ETA calculation, address management, and live restaurant availability are not implemented because the dataset does not provide a user's delivery address or a live delivery service.

## Architecture

```mermaid
flowchart LR
    Browser["Genie web client<br/>frontend/"] -->|Bearer token, REST| API["Commerce API<br/>FastAPI :8000"]
    Browser -->|Bearer token, Streamable HTTP /mcp| MCP["Remote MCP server<br/>FastMCP :8001"]
    MCP -->|Validate token + execute tools| API
    API -->|Read-only seed data| CSV["data/*.csv"]
    API -->|Accounts, sessions, profiles,<br/>carts, previews, orders| DB[("SQLite")]
    API -. optional HTTPS streaming .-> LLM["OpenAI-compatible provider"]
```

See [ARCHITECTURE.md](./ARCHITECTURE.md) for request flows and deployment notes.

## Requirements

- Python 3.10 or later (Python 3.12 is used in the Render blueprint).
- Dependencies from `requirements.txt`.
- Optional: an OpenAI-compatible provider API key to enable streamed AI narration.

## Local installation and startup (Windows PowerShell)

From the project root:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Start the Commerce API in one terminal:

```powershell
$env:TWIGGY_DB_PATH = "$PWD\data\twiggy.sqlite3"
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
```

Start the MCP server in another terminal:

```powershell
$env:TWIGGY_API_URL = "http://127.0.0.1:8000"
.\.venv\Scripts\python.exe -m uvicorn backend.mcp_server:app --reload --host 127.0.0.1 --port 8001
```

Serve the frontend in a third terminal:

```powershell
.\.venv\Scripts\python.exe -m http.server 5173 --directory frontend
```

Open `http://127.0.0.1:5173`. The default frontend endpoints are API `http://127.0.0.1:8000` and MCP `http://127.0.0.1:8001/mcp`; change them in `frontend/config.js` when using different local ports. API docs are available at `http://127.0.0.1:8000/docs`.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `TWIGGY_DB_PATH` | `data/twiggy.sqlite3` | SQLite database path. Use persistent storage in hosted environments. |
| `TWIGGY_SESSION_TTL_SECONDS` | `3600` | Bearer-session lifetime; values below 60 seconds are raised to 60. |
| `TWIGGY_ORDER_CONFIRMATION_TTL_SECONDS` | `300` | Preview confirmation lifetime in seconds. |
| `TWIGGY_ENABLE_EVAL_TOKEN` | `false` | Enables the unauthenticated local-only evaluation token endpoint. Keep disabled in production. |
| `TWIGGY_API_URL` | `http://127.0.0.1:8000` | Commerce API base URL used by the MCP server. A host-only value is treated as HTTPS. |
| `TWIGGY_CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Comma-separated browser origins. Host-only entries are treated as HTTPS origins. |
| `TWIGGY_HOST` | `0.0.0.0` | Host used by the MCP server when launched directly. |
| `PORT` | `8001` | MCP listener port; hosting platforms normally supply this. |
| `OPENAI_API_KEY` | unset | Optional server-side provider key required by `/api/chat/stream`. Never expose it to frontend code or commit it. |
| `OPENAI_API_BASE` | `https://api.openai.com/v1` | OpenAI-compatible API base URL. |
| `OPENAI_MODEL` | `gpt-4o-mini` | Chat Completions model name. |
| `TWIGGY_PUBLIC_API_HOST` | `http://127.0.0.1:8000` | Public API host used by the static frontend build helper. |
| `TWIGGY_PUBLIC_MCP_HOST` | `http://127.0.0.1:8001` | Public MCP host used by the static frontend build helper. |

An untracked `.env` file is ignored. For hosted deployment, configure variables in the provider dashboard or its secret manager instead of committing secrets.

## API reference

Interactive OpenAPI documentation is served at `/docs`.

| Method | Path | Access | Purpose |
|---|---|---|---|
| `GET` | `/health` | Public | API health check. |
| `GET` | `/stats` | Public | Seed-data counts. |
| `GET` | `/restaurants` | Public | Filter by city, cuisine, rating, and open status. |
| `GET` | `/restaurants/{restaurant_id}/menu` | Public | Restaurant menu. |
| `GET` | `/search/dishes` | Public | Filter dishes by city, diet, price, spice, allergens, and restaurant. Repeat `allergens` query parameters for multiple values. |
| `POST` | `/api/auth/signup` | Public | Create an account and issue a bearer token. Body: `{ "email", "password", "profile": { "diet", "allergens", "city", "budget" } }`. |
| `POST` | `/api/auth/login` | Public | Verify credentials and issue a new bearer token. |
| `POST` | `/api/auth/logout` | Bearer | Revoke the current token. |
| `POST` | `/api/eval/token` | Disabled by default | Local evaluation-only token issuer; enable with `TWIGGY_ENABLE_EVAL_TOKEN=true`. Never enable it publicly. |
| `GET`, `PUT` | `/api/profile` | Bearer | Read or replace the current profile. |
| `GET` | `/api/cart` | Bearer | Read the current user's cart. |
| `POST` | `/api/cart/items` | Bearer | Add a dish (`dish_id`, `quantity` 1–20). |
| `DELETE` | `/api/cart/items/{dish_id}` | Bearer | Remove a dish from the cart. |
| `POST` | `/api/orders/preview` | Bearer | Create a five-minute preview confirmation; orders over ₹2,000 require a separate preview request with `allow_over_2000: true`. |
| `POST` | `/api/orders/place` | Bearer | Place with a valid `confirmation_id` and `user_confirmed: true`. Preview IDs are user-bound, expire, and are single-use. |
| `GET` | `/api/orders/{order_id}` | Bearer | Advance and return simulated order status. |
| `POST` | `/api/orders/cancel` | Bearer | Cancel an eligible order. |
| `POST` | `/api/chat/stream` | Bearer | Stream optional AI narration over server-verified, filtered menu IDs. Returns `503` until an AI provider key is configured. |

Authentication uses `Authorization: Bearer <token>`. Tokens are random, stored as SHA-256 hashes, and expire according to `TWIGGY_SESSION_TTL_SECONDS`.

## MCP tools

The remote MCP endpoint is `/mcp` using Streamable HTTP. Every request (except CORS preflight and `/health`) must include a bearer token accepted by the Commerce API. Exactly these eight tools are exposed:

1. `search_restaurants`
2. `get_menu`
3. `add_to_cart`
4. `view_cart`
5. `preview_order`
6. `place_order`
7. `track_order`
8. `cancel_order`

`place_order` requires both a valid preview `confirmation_id` and `user_confirmed: true`; the AI narrator cannot place or cancel orders. The browser asks the user to confirm before invoking either action.

## Testing

With the API and MCP servers running:

```powershell
$env:TWIGGY_API_URL = "http://127.0.0.1:8000"
$env:TWIGGY_MCP_URL = "http://127.0.0.1:8001/mcp"
.\.venv\Scripts\python.exe backend\test_mcp.py
```

This script creates a temporary test account and exercises all eight tools through an authenticated Streamable HTTP MCP session. It does not contain a hard-coded bearer token.

The API safety/integration test also checks expired/reused/mismatched previews, invalid credentials, token revocation/expiry, per-user cart isolation, and dietary/allergen enforcement. For a quick expiry test, start a disposable API instance with:

```powershell
$env:TWIGGY_DB_PATH = "$env:TEMP\twiggy-api-tests.sqlite3"
$env:TWIGGY_ORDER_CONFIRMATION_TTL_SECONDS = "1"
$env:TWIGGY_ENABLE_EVAL_TOKEN = "true"
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

In another terminal:

```powershell
$env:TWIGGY_API_URL = "http://127.0.0.1:8000"
$env:TWIGGY_DB_PATH = "$env:TEMP\twiggy-api-tests.sqlite3"
.\.venv\Scripts\python.exe backend\test_api.py
```

For browser-based testing, open the frontend, create an account, request recommendations, add a dish, review it, confirm placement, track it, and cancel it while cancellation remains allowed. API and MCP health are at `/health`.

## Evaluation (M6)

The evaluation tests the first 25 supplied intents by default; set `TWIGGY_EVAL_INTENTS=40` to run the full dataset. It reports success rate, safety violations, request/tool calls, average and p95 latency, and model cost (not measured for this deterministic API-only evaluation).

Enable the local-only token endpoint before starting the API:

```powershell
$env:TWIGGY_ENABLE_EVAL_TOKEN = "true"
$env:TWIGGY_EVAL_INTENTS = "25"
$env:TWIGGY_API_URL = "http://127.0.0.1:8000"
.\.venv\Scripts\python.exe backend\evaluate.py
```

Do not enable `TWIGGY_ENABLE_EVAL_TOKEN` on a public production service. Use a disposable SQLite database during evaluation if you do not want the generated evaluator profiles and carts to remain in local storage.

## Deployment

`render.yaml` defines a static frontend, Commerce API, and MCP web service. Render provides managed HTTPS and a health endpoint for each backend. The free API uses ephemeral SQLite storage.

The blueprint uses Render's free plan for the API, MCP server, and static site. This avoids paid hosting, with important trade-offs: free web services can spin down after inactivity, and their local filesystems are ephemeral. SQLite accounts, sessions, carts, and orders can be lost when the API restarts or redeploys, so this configuration does not provide production-grade persistence or guaranteed always-on availability. Streamed AI narration also remains unavailable until an `OPENAI_API_KEY` is added privately to the API service.

The MCP server keeps DNS-rebinding protection enabled. On Render it allows the service hostname from `RENDER_EXTERNAL_HOSTNAME`; for another host, set `TWIGGY_MCP_ALLOWED_HOSTS` to a comma-separated list of exact Host header values. Allowed browser origins remain controlled by `TWIGGY_CORS_ORIGINS`.

To deploy:

1. Push the project to a public GitHub repository.
2. Create a Blueprint deployment from `render.yaml` using the free plans.
3. Optionally add `OPENAI_API_KEY` privately to the API service if streamed AI replies are required.
4. Wait for all three services to become healthy. Verify the frontend, API `/health`, MCP `/health`, browser signup/login, and a full order lifecycle.

Deployment is complete only after all three public endpoints and an authenticated sample journey have been tested. Review Render's current [free-tier limits](https://render.com/docs/free) before relying on the service for a deadline or long-term use.
