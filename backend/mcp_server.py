
import os
import json
import asyncio
import contextvars
import logging

from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode

import uvicorn
from starlette.responses import JSONResponse
from starlette.middleware.cors import CORSMiddleware
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings


API_URL = os.getenv(
    "TWIGGY_API_URL",
    "http://127.0.0.1:8000"
).rstrip("/")
if "://" not in API_URL:
    API_URL = f"https://{API_URL}"
logger = logging.getLogger(__name__)


def configured_cors_origins():
    origins = os.getenv(
        "TWIGGY_CORS_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173",
    ).split(",")
    return [
        origin.strip()
        if "://" in origin
        else f"https://{origin.strip()}"
        for origin in origins
        if origin.strip()
    ]


def configured_mcp_allowed_hosts():
    hosts = [
        "localhost:*",
        "127.0.0.1:*",
        "[::1]:*",
    ]
    hosts.extend(
        host.strip()
        for host in os.getenv("TWIGGY_MCP_ALLOWED_HOSTS", "").split(",")
        if host.strip()
    )
    render_hostname = os.getenv("RENDER_EXTERNAL_HOSTNAME", "").strip()
    if render_hostname:
        hosts.append(render_hostname)
    return list(dict.fromkeys(hosts))


current_token = contextvars.ContextVar(
    "current_token",
    default=None
)

mcp = FastMCP(
    "Twiggy Genie",
    stateless_http=True,
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=configured_mcp_allowed_hosts(),
        allowed_origins=configured_cors_origins(),
    ),
)


# =====================================
# CONNECT TO COMMERCE API
# =====================================

def api_request(
    method,
    path,
    token=None,
    params=None,
    body=None
):
    url = API_URL + path

    if params:
        url += "?" + urlencode(params, doseq=True)

    headers = {
        "Accept": "application/json"
    }

    if token:
        headers["Authorization"] = f"Bearer {token}"

    data = None

    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"

    request = Request(
        url,
        data=data,
        headers=headers,
        method=method
    )

    try:
        with urlopen(request, timeout=20) as response:
            return json.loads(
                response.read().decode("utf-8")
            )

    except HTTPError as error:
        message = error.read().decode("utf-8")
        raise APIError(
            error.code,
            f"Commerce API returned {error.code}: {message}"
        ) from error


class APIError(RuntimeError):
    def __init__(self, status_code, message):
        super().__init__(message)
        self.status_code = status_code


def get_token():
    token = current_token.get()

    if not token:
        raise RuntimeError("Authentication required")

    return token


# =====================================
# BEARER AUTHENTICATION MIDDLEWARE
# =====================================

class BearerAuthMiddleware:

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):

        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        if scope.get("method") == "OPTIONS":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")

        # OAuth is not configured
        if path.startswith("/.well-known/oauth-"):
            response = JSONResponse(
                {"detail": "OAuth is not configured"},
                status_code=404
            )
            await response(scope, receive, send)
            return

        headers = dict(scope.get("headers", []))

        auth = headers.get(
            b"authorization",
            b""
        ).decode("utf-8", errors="replace")

        if not auth.startswith("Bearer "):
            print("AUTH ERROR: Bearer header missing")

            response = JSONResponse(
                {"detail": "Bearer token required"},
                status_code=401
            )
            await response(scope, receive, send)
            return

        token = auth[7:].strip()

        if not token:
            print("AUTH ERROR: Empty bearer token")

            response = JSONResponse(
                {"detail": "Empty bearer token"},
                status_code=401
            )
            await response(scope, receive, send)
            return

        try:
            await asyncio.to_thread(
                api_request,
                "GET",
                "/api/profile",
                token
            )

        except APIError as error:
            if error.status_code not in (401, 403):
                logger.exception("Commerce API failed during MCP auth validation")
                response = JSONResponse(
                    {"detail": "Commerce API is unavailable"},
                    status_code=503
                )
                await response(scope, receive, send)
                return
            response = JSONResponse(
                {"detail": "Invalid bearer token"},
                status_code=401
            )
            await response(scope, receive, send)
            return

        except (URLError, TimeoutError):
            logger.exception("Commerce API could not validate MCP bearer token")
            response = JSONResponse(
                {"detail": "Commerce API is unavailable"},
                status_code=503
            )
            await response(scope, receive, send)
            return

        marker = current_token.set(token)

        try:
            await self.app(scope, receive, send)

        finally:
            current_token.reset(marker)


class HealthCheckMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope.get("path") == "/health":
            response = JSONResponse({"status": "healthy"})
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


# =====================================
# TOOL 1: SEARCH RESTAURANTS
# =====================================

@mcp.tool()
def search_restaurants(
    city: str = "",
    cuisine: str = "",
    min_rating: float = 0,
    open_only: bool = True
) -> dict:
    """Search restaurants by city, cuisine, rating and availability."""

    params = {
        "min_rating": min_rating,
        "open_only": str(open_only).lower()
    }

    if city:
        params["city"] = city

    if cuisine:
        params["cuisine"] = cuisine

    return api_request(
        "GET",
        "/restaurants",
        get_token(),
        params
    )


# =====================================
# TOOL 2: GET MENU
# =====================================

@mcp.tool()
def get_menu(restaurant_id: str) -> dict:
    """Get the menu of a restaurant."""

    return api_request(
        "GET",
        f"/restaurants/{restaurant_id}/menu",
        get_token()
    )


# =====================================
# TOOL 3: ADD TO CART
# =====================================

@mcp.tool()
def add_to_cart(
    dish_id: str,
    quantity: int = 1
) -> dict:
    """Add a dish to the authenticated user's cart."""

    if quantity < 1 or quantity > 20:
        raise ValueError(
            "Quantity must be between 1 and 20"
        )

    return api_request(
        "POST",
        "/api/cart/items",
        get_token(),
        body={
            "dish_id": dish_id,
            "quantity": quantity
        }
    )


# =====================================
# TOOL 4: VIEW CART
# =====================================

@mcp.tool()
def view_cart() -> dict:
    """View the authenticated user's cart and total."""

    return api_request(
        "GET",
        "/api/cart",
        get_token()
    )


# =====================================
# TOOL 5: PREVIEW ORDER
# =====================================

@mcp.tool()
def preview_order(
    allow_over_2000: bool = False
) -> dict:
    """Preview the cart and generate an expiring confirmation ID."""

    return api_request(
        "POST",
        "/api/orders/preview",
        get_token(),
        body={
            "allow_over_2000": allow_over_2000
        }
    )


# =====================================
# TOOL 6: PLACE ORDER
# =====================================

@mcp.tool()
def place_order(
    confirmation_id: str,
    user_confirmed: bool = False
) -> dict:
    """Place an order using a valid preview confirmation ID."""

    if not confirmation_id:
        raise ValueError(
            "A confirmation ID is required"
        )

    return api_request(
        "POST",
        "/api/orders/place",
        get_token(),
        body={
            "confirmation_id": confirmation_id,
            "user_confirmed": user_confirmed
        }
    )


# =====================================
# TOOL 7: TRACK ORDER
# =====================================

@mcp.tool()
def track_order(order_id: str) -> dict:
    """Track an order belonging to the authenticated user."""

    return api_request(
        "GET",
        f"/api/orders/{order_id}",
        get_token()
    )


# =====================================
# TOOL 8: CANCEL ORDER
# =====================================

@mcp.tool()
def cancel_order(order_id: str) -> dict:
    """Cancel an eligible order belonging to the authenticated user."""

    return api_request(
        "POST",
        "/api/orders/cancel",
        get_token(),
        body={
            "order_id": order_id
        }
    )


# =====================================
# MCP HTTP APPLICATION
# =====================================

mcp_app = BearerAuthMiddleware(
    mcp.streamable_http_app()
)

app = CORSMiddleware(
    HealthCheckMiddleware(mcp_app),
    allow_origins=configured_cors_origins(),
    allow_methods=[
        "GET",
        "POST",
        "DELETE",
        "OPTIONS"
    ],
    allow_headers=["*"],
    expose_headers=[
        "Mcp-Session-Id",
        "Mcp-Protocol-Version"
    ]
)


# =====================================
# START SERVER
# =====================================

if __name__ == "__main__":
    uvicorn.run(
        app,
        host=os.getenv("TWIGGY_HOST", "0.0.0.0"),
        port=int(os.getenv("PORT", "8001"))
    )
