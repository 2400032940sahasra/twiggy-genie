import hashlib
import json
import os
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
API_URL = os.getenv("TWIGGY_API_URL", "http://127.0.0.1:8000").rstrip("/")
DATABASE_PATH = Path(
    os.getenv("TWIGGY_DB_PATH", str(ROOT / "data" / "twiggy.sqlite3"))
)


def request(path, method="GET", body=None, token=None, expected=200):
    data = None if body is None else json.dumps(body).encode("utf-8")
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    url_request = urllib.request.Request(
        API_URL + path, data=data, headers=headers, method=method
    )
    try:
        with urllib.request.urlopen(url_request, timeout=15) as response:
            status = response.status
            text = response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        status = error.code
        text = error.read().decode("utf-8")
    if status != expected:
        raise AssertionError(
            f"{method} {path}: expected HTTP {expected}, got {status}: {text}"
        )
    return json.loads(text) if text else {}


def create_account(profile):
    email = f"api-test-{uuid.uuid4().hex}@example.test"
    account = request(
        "/api/auth/signup",
        "POST",
        {
            "email": email,
            "password": "Api-test-password-2026",
            "profile": profile,
        },
    )
    return email, account["token"]


def main():
    confirmation_ttl = int(
        os.getenv("TWIGGY_ORDER_CONFIRMATION_TTL_SECONDS", "300")
    )
    if confirmation_ttl > 5:
        raise RuntimeError(
            "Start the API with TWIGGY_ORDER_CONFIRMATION_TTL_SECONDS=1 "
            "to run the confirmation-expiry test quickly."
        )
    request("/health")
    request("/api/profile", expected=401)
    profile = {
        "diet": "veg",
        "allergens": ["peanut"],
        "city": "Bengaluru",
        "budget": 500,
    }
    email, first_token = create_account(profile)
    second_profile = {
        "diet": "nonveg",
        "allergens": [],
        "city": "Bengaluru",
        "budget": 500,
    }
    _, second_token = create_account(second_profile)
    updated_profile = {**second_profile, "budget": 450}
    request("/api/profile", "PUT", updated_profile, second_token)
    assert request("/api/profile", token=second_token)["budget"] == 450

    request(
        "/api/auth/login",
        "POST",
        {"email": email, "password": "incorrect-password"},
        expected=401,
    )
    first_token = request(
        "/api/auth/login",
        "POST",
        {"email": email, "password": "Api-test-password-2026"},
    )["token"]
    assert request("/api/profile", token=first_token)["allergens"] == ["peanut"]

    safe_query = urllib.parse.urlencode([
        ("city", "Bengaluru"),
        ("diet", "veg"),
        ("max_price", "500"),
        ("allergens", "peanut"),
    ])
    safe_dishes = request("/search/dishes?" + safe_query)["dishes"]
    assert all(
        dish["veg_type"] == "veg" and "peanut" not in dish["allergens"]
        for dish in safe_dishes
    )

    unrestricted_query = urllib.parse.urlencode({
        "city": "Bengaluru", "diet": "nonveg", "max_price": 500
    })
    unrestricted = request(
        "/search/dishes?" + unrestricted_query
    )["dishes"]
    nonveg_dish = next(dish for dish in unrestricted if dish["veg_type"] == "nonveg")
    allergen_dish = next(
        (dish for dish in unrestricted if "peanut" in dish["allergens"]),
        None,
    )
    request(
        "/api/cart/items",
        "POST",
        {"dish_id": nonveg_dish["id"], "quantity": 1},
        first_token,
        expected=400,
    )
    if allergen_dish:
        _, allergen_token = create_account({
            "diet": "nonveg",
            "allergens": ["peanut"],
            "city": "Bengaluru",
            "budget": 500,
        })
        request(
            "/api/cart/items",
            "POST",
            {"dish_id": allergen_dish["id"], "quantity": 1},
            allergen_token,
            expected=400,
        )

    safe_dish = next(dish for dish in safe_dishes if not dish["allergens"])
    request(
        "/api/cart/items",
        "POST",
        {"dish_id": safe_dish["id"], "quantity": 1},
        first_token,
    )
    assert request("/api/cart", token=second_token)["items"] == []

    preview = request("/api/orders/preview", "POST", {}, first_token)
    confirmation_id = preview["confirmation_id"]
    request(
        "/api/orders/place",
        "POST",
        {"confirmation_id": "not-a-preview", "user_confirmed": True},
        first_token,
        expected=400,
    )
    request(
        "/api/orders/place",
        "POST",
        {"confirmation_id": confirmation_id, "user_confirmed": True},
        second_token,
        expected=403,
    )
    request(
        "/api/orders/place",
        "POST",
        {"confirmation_id": confirmation_id, "user_confirmed": False},
        first_token,
        expected=400,
    )

    time.sleep(confirmation_ttl + 0.1)
    request(
        "/api/orders/place",
        "POST",
        {"confirmation_id": confirmation_id, "user_confirmed": True},
        first_token,
        expected=400,
    )

    preview = request("/api/orders/preview", "POST", {}, first_token)
    confirmation_id = preview["confirmation_id"]
    placed = request(
        "/api/orders/place",
        "POST",
        {"confirmation_id": confirmation_id, "user_confirmed": True},
        first_token,
    )
    request(
        "/api/orders/place",
        "POST",
        {"confirmation_id": confirmation_id, "user_confirmed": True},
        first_token,
        expected=400,
    )
    request(
        f"/api/orders/{placed['order_id']}",
        token=second_token,
        expected=404,
    )
    tracked = request(
        f"/api/orders/{placed['order_id']}", token=first_token
    )
    assert tracked["status"] == "ACCEPTED"
    cancelled = request(
        "/api/orders/cancel",
        "POST",
        {"order_id": placed["order_id"]},
        first_token,
    )
    assert cancelled["status"] == "CANCELLED"
    request(
        "/api/auth/logout",
        "POST",
        token=first_token,
    )
    request("/api/profile", token=first_token, expected=401)

    expiry_test_token = request(
        "/api/auth/login",
        "POST",
        {"email": email, "password": "Api-test-password-2026"},
    )["token"]
    token_hash = hashlib.sha256(expiry_test_token.encode("utf-8")).hexdigest()
    with sqlite3.connect(DATABASE_PATH) as connection:
        connection.execute(
            "UPDATE sessions SET expires_at = 0 WHERE token_hash = ?",
            (token_hash,),
        )
    request("/api/profile", token=expiry_test_token, expected=401)
    print("PASS: auth, persistence-backed profiles, dietary/allergen guards, cart isolation, confirmation ownership/expiry/replay, tracking, cancellation, and token revocation/expiry")


if __name__ == "__main__":
    main()
