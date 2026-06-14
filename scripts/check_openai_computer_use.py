from __future__ import annotations

import os


MODEL = os.getenv("OPENAI_COMPUTER_USE_MODEL", "gpt-5.5")
TOOL_TYPE = "computer"


def main() -> int:
    api_key = os.getenv("OPENAI_API_KEY")
    live_check = os.getenv("OPENAI_COMPUTER_USE_LIVE_CHECK") == "1"

    print("OpenAI Computer Use capability check")
    print(f"model: {MODEL}")
    print(f"tool: {TOOL_TYPE}")
    print("api: Responses API")

    if not api_key:
        print("status: not checked")
        print("reason: OPENAI_API_KEY is not set")
        print("next: set OPENAI_API_KEY and rerun with OPENAI_COMPUTER_USE_LIVE_CHECK=1")
        return 2

    if not live_check:
        print("status: configured")
        print("reason: OPENAI_API_KEY is set, but live check is disabled")
        print("next: set OPENAI_COMPUTER_USE_LIVE_CHECK=1 to verify account/model access")
        return 0

    try:
        from openai import OpenAI
    except ImportError:
        print("status: not checked")
        print("reason: openai package is not installed")
        print("next: python -m pip install -r requirements.txt")
        return 2

    client = OpenAI(api_key=api_key)
    try:
        response = client.responses.create(
            model=MODEL,
            tools=[{"type": TOOL_TYPE}],
            input=(
                "Check whether the computer tool is available. "
                "If you need a screenshot first, request it with the computer tool."
            ),
        )
    except Exception as exc:
        print("status: unavailable")
        print(f"error: {type(exc).__name__}: {exc}")
        return 1

    output_types = [getattr(item, "type", "") for item in getattr(response, "output", [])]
    print("status: available")
    print(f"response_id: {getattr(response, 'id', '')}")
    print(f"output_types: {', '.join(output_types) if output_types else 'unknown'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
