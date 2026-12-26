"""Optional local Ollama tool selection. No generated prose reaches the customer."""

import asyncio
import os
import threading

import httpx

_slots = threading.BoundedSemaphore(2)
FUNCTIONS = {
    "get_tracking": "Where is the order or rider? Status, location, arrival and ETA questions.",
    "classify_delay": "Why is the order late, delayed or taking so long? Find evidence.",
    "clarify": "The request is unrelated to delivery tracking or delay.",
}
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": name,
            "description": text,
            "parameters": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        },
    }
    for name, text in FUNCTIONS.items()
]


def parse(payload):
    calls = payload["message"]["tool_calls"]
    if not isinstance(calls, list) or not 1 <= len(calls) <= 2:
        raise ValueError("Bad call count")
    names = set()
    for call in calls:
        function = call["function"]
        name = function["name"]
        if name not in FUNCTIONS or function["arguments"] != {} or name in names:
            raise ValueError("Invalid tool or unexpected argument")
        names.add(name)
    if "clarify" in names:
        if len(names) > 1:
            raise ValueError("Conflicting calls")
        return "unknown"
    return (
        "both"
        if len(names) == 2
        else ("delay" if "classify_delay" in names else "location")
    )


async def choose(question, baseline):
    model = os.getenv("SUPPORT_MODEL", "").strip()
    if not model:
        return baseline, "local"
    if not _slots.acquire(blocking=False):
        return baseline, "fallback"
    try:
        # No identifiers, credentials, locations or order records are supplied by the server.
        body = {
            "model": model,
            "stream": False,
            "think": False,
            "tools": TOOLS,
            "options": {"temperature": 0, "num_predict": 120, "num_ctx": 2048},
            "messages": [
                {
                    "role": "system",
                    "content": "You are a function calling agent. Return only <tool_call> with JSON. You must use the available tools to retrieve actual details about the already authenticated order.",
                },
                {"role": "user", "content": question},
            ],
        }
        async with (
            asyncio.timeout(4),
            httpx.AsyncClient(trust_env=False, timeout=3.8) as client,
        ):
            host = "ollama" if os.getenv("OLLAMA_SIDECAR") == "1" else "127.0.0.1"
            response = await client.post(f"http://{host}:11434/api/chat", json=body)
            selected = parse(response.raise_for_status().json())
        if baseline != "unknown" and selected != baseline:
            return baseline, "fallback"
        return selected, "ollama"
    except (httpx.HTTPError, TimeoutError, ValueError, KeyError, TypeError):
        return baseline, "fallback"
    finally:
        _slots.release()
