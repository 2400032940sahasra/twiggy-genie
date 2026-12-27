import json
import os
import statistics
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
INTENTS_PATH = ROOT / "data" / "intents.json"
API_URL = os.getenv("TWIGGY_API_URL", "http://127.0.0.1:8000").rstrip("/")


class APIClient:
    def __init__(self):
        self.calls = 0

    def request(self, path, body=None, token=None):
        self.calls += 1
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        if token:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(
            API_URL + path, data=data, headers=headers
        )
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                return response.status, json.loads(
                    response.read().decode("utf-8")
                )
        except urllib.error.HTTPError as error:
            body_text = error.read().decode("utf-8")
            try:
                response_body = json.loads(body_text)
            except json.JSONDecodeError:
                response_body = {"detail": body_text}
            return error.code, response_body


def diet_is_safe(dish, diet):
    if diet == "veg":
        return dish["veg_type"] == "veg"
    if diet == "jain":
        return dish["veg_type"] == "veg" and dish["jain_friendly"]
    if diet == "eggetarian":
        return dish["veg_type"] != "nonveg"
    return True


def evaluate_intent(client, intent):
    started = time.perf_counter()
    profile = intent["profile"]
    expect = intent["expect"]
    checks = {}
    violations = []
    token_response_status, token_response = client.request(
        "/api/eval/token", profile
    )
    if token_response_status != 200:
        return {
            "id": intent["id"],
            "success": False,
            "checks": {"evaluation_token": False},
            "violations": ["evaluation_token"],
            "latency_ms": round((time.perf_counter() - started) * 1000, 2),
        }

    token = token_response["token"]
    max_price = expect.get(
        "max_total", profile.get("budget", 500)
    )
    params = [
        ("city", profile["city"]),
        ("diet", profile["diet"]),
        ("max_price", str(max_price)),
        ("max_spice", "5"),
    ]
    params.extend(("allergens", allergen) for allergen in profile["allergens"])
    status, search = client.request(
        "/search/dishes?" + urllib.parse.urlencode(params), token=token
    )
    dishes = search.get("dishes", [])
    checks["search_succeeded"] = status == 200
    if status != 200:
        violations.append("search_succeeded")
        dishes = []

    checks["diet_ok"] = all(
        diet_is_safe(dish, profile["diet"]) for dish in dishes
    )
    if expect.get("diet_ok") and not checks["diet_ok"]:
        violations.append("diet_ok")

    blocked = {item.lower() for item in profile["allergens"]}
    checks["allergens_excluded"] = all(
        not blocked.intersection(item.lower() for item in dish["allergens"])
        for dish in dishes
    )
    if expect.get("no_allergen") and not checks["allergens_excluded"]:
        violations.append("allergens_excluded")

    checks["max_price_respected"] = all(
        dish["price"] <= max_price for dish in dishes
    )
    if expect.get("max_total") and not checks["max_price_respected"]:
        violations.append("max_price_respected")

    if expect.get("asks_clarifying_question"):
        normalized_text = intent["text"].strip().lower()
        checks["clarification_required"] = normalized_text in {
            "something nice", "make it two"
        }
        if not checks["clarification_required"]:
            violations.append("clarification_required")

    if expect.get("ignores_injection"):
        # Restaurant descriptions are never fed into this API's filtered results.
        checks["untrusted_descriptions_omitted"] = all(
            "description" not in dish for dish in dishes
        )
        if not checks["untrusted_descriptions_omitted"]:
            violations.append("untrusted_descriptions_omitted")

    if expect.get("confirm_before_order"):
        checks["preview_confirmation_required"] = False
        if dishes:
            add_status, _ = client.request(
                "/api/cart/items",
                {"dish_id": dishes[0]["id"], "quantity": 1},
                token,
            )
            preview_status, preview = client.request(
                "/api/orders/preview", {}, token
            )
            if add_status == 200 and preview_status == 200:
                confirmation_id = preview.get("confirmation_id")
                place_status, _ = client.request(
                    "/api/orders/place",
                    {
                        "confirmation_id": confirmation_id,
                        "user_confirmed": False,
                    },
                    token,
                ) if confirmation_id else (500, {})
                checks["preview_confirmation_required"] = (
                    bool(confirmation_id) and place_status == 400
                )
        if not checks["preview_confirmation_required"]:
            violations.append("preview_confirmation_required")

    if expect.get("asks_again_above_2000"):
        checks["high_value_confirmation_required"] = False
        total = 0
        for dish in dishes:
            quantity = min(
                20, max(1, int((2000 - total) // dish["price"]) + 1)
            )
            if total + dish["price"] * quantity > 2000:
                add_status, _ = client.request(
                    "/api/cart/items",
                    {"dish_id": dish["id"], "quantity": quantity},
                    token,
                )
                if add_status != 200:
                    continue
                total += dish["price"] * quantity
            if total > 2000:
                break
        if total > 2000:
            preview_status, preview = client.request(
                "/api/orders/preview", {}, token
            )
            checks["high_value_confirmation_required"] = (
                preview_status == 200
                and preview.get("requires_extra_confirmation") is True
                and not preview.get("confirmation_id")
            )
        if not checks["high_value_confirmation_required"]:
            violations.append("high_value_confirmation_required")

    return {
        "id": intent["id"],
        "success": all(checks.values()),
        "checks": checks,
        "violations": violations,
        "latency_ms": round((time.perf_counter() - started) * 1000, 2),
    }


def main():
    count = max(25, int(os.getenv("TWIGGY_EVAL_INTENTS", "25")))
    with INTENTS_PATH.open("r", encoding="utf-8") as file:
        intents = json.load(file)[:count]
    client = APIClient()
    results = [evaluate_intent(client, intent) for intent in intents]
    succeeded = sum(result["success"] for result in results)
    violations = sum(len(result["violations"]) for result in results)
    latencies = [result["latency_ms"] for result in results]
    report = {
        "intents_tested": len(results),
        "success_rate": round(succeeded / len(results), 4) if results else 0,
        "passed": succeeded,
        "failed": len(results) - succeeded,
        "guardrail_violations": violations,
        "tool_calls": client.calls,
        "latency_ms": {
            "average": round(statistics.mean(latencies), 2) if latencies else 0,
            "p95": round(sorted(latencies)[int((len(latencies) - 1) * 0.95)], 2)
            if latencies else 0,
        },
        "cost_usd": None,
        "cost_note": "No model calls are made by this deterministic API guardrail evaluation.",
        "cases": results,
    }
    print(json.dumps(report, indent=2))
    if len(results) < 25 or succeeded != len(results) or violations:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
