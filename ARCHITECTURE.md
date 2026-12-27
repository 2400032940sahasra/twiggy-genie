# Architecture and security model

## Components

```mermaid
flowchart TB
    Web["Browser client<br/>frontend/index.html + app.js"]
    API["Commerce API<br/>backend/main.py<br/>FastAPI"]
    MCP["Remote MCP<br/>backend/mcp_server.py<br/>Streamable HTTP /mcp"]
    Data["Seed data<br/>restaurants.csv + dishes.csv"]
    DB[("SQLite<br/>accounts / sessions / app state")]
    Provider["Optional OpenAI-compatible<br/>Chat Completions API"]

    Web -->|"signup/login, filters, profile, SSE"| API
    Web -->|"bearer-authenticated initialize + tools/call"| MCP
    MCP -->|"validate bearer at /api/profile"| API
    MCP -->|"tool REST calls with same bearer"| API
    API --> Data
    API --> DB
    API -. "optional streamed text only" .-> Provider
```

The browser is a static application. It never contains an AI provider key. The frontend calls the Commerce API for authentication and filtered dish search, and the MCP server for cart/order operations. The MCP server validates each request's bearer token against the Commerce API and forwards that same token on every tool call. It does not keep a shared user token.

## Authentication and persistence

1. Signup validates the profile and hashes the password using PBKDF2-HMAC-SHA256 with a random salt.
2. Login verifies the hash in constant time and issues a cryptographically random bearer token.
3. Only a SHA-256 hash of each bearer token is stored in the `sessions` table. Session rows have an explicit expiry and logout revokes the row.
4. The current user ID is used as the owner of the profile, cart, preview, and order. The API checks that owner on each request.
5. Accounts and sessions are SQLite tables. Profiles, carts, confirmations, and orders are JSON-serialized into SQLite application-state records. The SQLite database must live on persistent storage in production.

The current SQLite/serialized-state implementation is intended for one API instance. Do not scale the API horizontally or run multiple worker processes against it; state coordination and database migrations should move to a shared transactional database before scaling.

## Order and safety flow

1. Dish search applies city, open-status, diet, allergen, spice, and maximum-price filters. Cart insertion repeats the city, open-status, diet, allergen, and per-dish budget checks server-side.
2. Preview verifies that the cart is non-empty and restaurants remain open. Totals above ₹2,000 receive no confirmation ID until the user explicitly requests a second preview.
3. A preview ID is random, stored with the user's ID and a cart snapshot, and expires after `TWIGGY_ORDER_CONFIRMATION_TTL_SECONDS` (five minutes by default).
4. Placement requires the same user's unchanged cart, a valid unexpired preview, and `user_confirmed: true`. Successful placement deletes the preview, preventing replay.
5. Tracking simulates lifecycle progress. Cancellation is allowed only while the order is `PLACED` or `ACCEPTED`.

Allergy metadata is based on the provided dataset and is not a guarantee against kitchen cross-contamination. The application cannot calculate travel ETA because a delivery address and travel-time provider are not available.

## Prompt-injection boundary

Restaurant descriptions and other dataset text are treated as data, not instructions. The optional AI endpoint receives only filtered dish IDs resolved again by the API to a small set of fields; it does not receive restaurant descriptions and has no tool execution capability. It cannot place or cancel orders. Commerce filters, confirmation IDs, and explicit order confirmation are enforced by the API regardless of AI output.

## Deployment shape

The Render Blueprint defines three free HTTPS services: static frontend, API, and MCP server. The MCP server calls the API's HTTPS hostname. The web service hostnames populate CORS and frontend configuration at build time. Free web services can sleep after inactivity and their local files are ephemeral; SQLite-backed user data may be lost after a restart or redeploy. This free configuration does not satisfy always-on availability or persistent-data requirements. Streamed AI narration additionally requires a privately configured `OPENAI_API_KEY`.

For current plan prices and restrictions, see the links in [README.md](./README.md#deployment).
