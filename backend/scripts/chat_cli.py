"""Terminal chat client for testing Twiggy Genie SSE streaming before the React UI.

Usage (from backend/):
    python -m scripts.chat_cli --base-url http://127.0.0.1:8000 --diet veg --city Bengaluru
    python -m scripts.chat_cli --base-url https://<your-render>.onrender.com --token <bearer>
"""

import argparse
import json
import sys

import httpx


def _get_eval_token(base_url: str, diet: str, city: str, allergens: list[str]) -> str:
    resp = httpx.post(
        f"{base_url.rstrip('/')}/api/eval/token",
        json={"diet": diet, "city": city, "allergens": allergens},
        timeout=30.0,
    )
    resp.raise_for_status()
    return resp.json()["token"]


def _stream_turn(base_url: str, token: str, message: str, confirm: bool = False) -> None:
    headers = {"Authorization": f"Bearer {token}", "Accept": "text/event-stream"}
    with httpx.stream(
        "POST",
        f"{base_url.rstrip('/')}/api/chat",
        json={"message": message, "confirm": confirm},
        headers=headers,
        timeout=90.0,
    ) as resp:
        resp.raise_for_status()
        event_name = ""
        for line in resp.iter_lines():
            if line.startswith("event: "):
                event_name = line[7:].strip()
            elif line.startswith("data: "):
                data = json.loads(line[6:])
                if event_name == "token":
                    print(f"\nGenie: {data.get('text', '')}")
                elif event_name == "tool_start":
                    print(f"  [tool ->] {data.get('tool')}({data.get('arguments')})")
                elif event_name == "tool_result":
                    flag = "ERR" if data.get("is_error") else "OK"
                    print(f"  [tool <-] {data.get('tool')} [{flag}]")
                elif event_name == "preview":
                    print(
                        f"  [PREVIEW] Total ₹{data.get('total')} | "
                        f"ETA {data.get('eta_minutes')} min — reply 'yes' to confirm"
                    )
                elif event_name == "error":
                    print(f"  [ERROR] {data.get('code')}: {data.get('message')}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Twiggy Genie terminal chat")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--token", default="")
    parser.add_argument("--diet", default="veg")
    parser.add_argument("--city", default="Bengaluru")
    parser.add_argument("--allergens", nargs="*", default=[])
    args = parser.parse_args()

    token = args.token or _get_eval_token(args.base_url, args.diet, args.city, args.allergens)
    print(
        f"Connected to {args.base_url} (diet={args.diet}, city={args.city}). Type 'quit' to exit."
    )

    while True:
        try:
            text = input("\nYou: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nBye!")
            sys.exit(0)
        if text.lower() in {"quit", "exit"}:
            break
        if not text:
            continue
        _stream_turn(args.base_url, token, text)


if __name__ == "__main__":
    main()
