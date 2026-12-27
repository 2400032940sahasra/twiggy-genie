import json
import os
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"


def secure_url(value, path=""):
    value = value.strip().rstrip("/")
    if "://" not in value:
        value = f"https://{value}"
    return value + path


def main():
    api_host = os.getenv(
        "TWIGGY_PUBLIC_API_HOST", "http://127.0.0.1:8000"
    )
    mcp_host = os.getenv(
        "TWIGGY_PUBLIC_MCP_HOST", "http://127.0.0.1:8001"
    )
    config = {
        "apiUrl": secure_url(api_host),
        "mcpUrl": secure_url(mcp_host, "/mcp"),
    }
    (FRONTEND / "config.js").write_text(
        "window.TWIGGY_CONFIG = "
        + json.dumps(config, separators=(",", ":"))
        + ";\n",
        encoding="utf-8",
    )
    print("Wrote frontend service URLs from deployment environment.")


if __name__ == "__main__":
    main()
