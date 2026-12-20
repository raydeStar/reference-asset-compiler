# SPDX-License-Identifier: MIT
"""Let a small loopback chat model propose sprint parameters, never commands or acceptance."""

import argparse
import http.client
import json
from pathlib import Path
import sys

import sprint_take

PROMPT = """You select parameters for a forward sprint at 8.4 metres/sec.
Return exactly one JSON object with these three fields. Example:
{"action":"sprint","cycle_frames":32,"width_cm":22}
Use integers only. cycle_frames must be 30, 32, 34 or 36. Fewer frames give quicker steps.
width_cm must be 16 through 26. It is the distance between feet. Default to 22.
Use 32 frames unless a different cadence is requested. Return only JSON, no explanation."""


def ask(port, model, messages, *, response_format=None):
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=90)
    try:
        payload = dict(model=model, messages=messages, temperature=0, max_tokens=128, stream=False)
        if response_format is not None:
            payload["response_format"] = response_format
        client.request(
            "POST",
            "/v1/chat/completions",
            json.dumps(payload),
            {"Content-Type": "application/json"},
        )
        response = client.getresponse()
        if response.status != 200:
            raise ValueError(f"Local model returned HTTP {response.status}")
        answer = json.loads(response.read(65536))["choices"][0]["message"]["content"]
        if not isinstance(answer, str):
            raise ValueError("Expected a JSON response as text")
        return answer.encode("utf-8")
    finally:
        client.close()


def direct(rig, brief, generate):
    messages = [dict(role="system", content=PROMPT), dict(role="user", content=brief)]
    attempts = []
    for _ in range(2):
        try:
            raw = generate(messages)
        except (
            OSError,
            http.client.HTTPException,
            ValueError,
            IndexError,
            TypeError,
            KeyError,
        ) as exc:
            return dict(
                status="blocked",
                next_action="check_local_model",
                reasons=[str(exc)[:200]],
                attempts=attempts,
                human_approved=False,
                production_ready=False,
            )
        result = sprint_take.run(rig, raw)
        attempts.append(
            {k: result[k] for k in ("directory", "status", "spec", "reasons") if k in result}
        )
        if result["status"] != "rejected" or result["spec"]["cycle_frames"] == 32:
            break
        messages.extend(
            [
                dict(role="assistant", content=raw.decode("utf-8")),
                dict(
                    role="user",
                    content="Rejected. "
                    + ", ".join(result["reasons"])
                    + ". Retry with cycle_frames 32 and the same width. Return only JSON.",
                ),
            ]
        )
    return dict(result, attempts=attempts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rig", type=Path, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--port", type=int, default=1235, choices=range(1, 65536), metavar="PORT")
    parser.add_argument("brief")
    args = parser.parse_args()
    report = direct(args.rig.resolve(), args.brief, lambda m: ask(args.port, args.model, m))
    print(json.dumps(dict(report, model=args.model)))
    sys.exit(0 if report["status"] == "portable_verified" else 2)
