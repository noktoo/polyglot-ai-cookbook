#!/usr/bin/env python3
"""Language-neutral check of the HTTP contract (docs/porting-guide.md, section 5) against a running server.

Start any implementation in demo mode (LLM_PROVIDER=mock: every recipe replays its first fixture's mock), then:
    python3 tools/contract_test.py http://127.0.0.1:3000 [--skip mcp-agent]
Standard library only, so it runs anywhere Python 3.11 does.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

RECIPES = Path(__file__).resolve().parent.parent / "recipes"
PREFIXES = {"evals": "eval-", "building-blocks": "bb-", "context": "ctx-", "agents": "agent-", "knowledge": "kb-", "mcp": "mcp-", "workflows": ""}
NOT_RECIPES = {"mcp/support-server"}  # tool fixtures of the MCP server, not a runnable recipe


def expected_recipes() -> dict[str, Path]:
    out = {}
    for cases in sorted(RECIPES.glob("*/*/fixtures/cases.json")):
        folder = cases.parent.parent
        area, name = folder.parent.name, folder.name
        if f"{area}/{name}" not in NOT_RECIPES:
            out[PREFIXES[area] + name] = folder
    return out


def request(base: str, method: str, path: str, body: bytes | None = None) -> tuple[int, str, str]:
    req = urllib.request.Request(base + path, data=body, method=method, headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.headers.get("content-type", ""), r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("content-type", ""), e.read().decode("utf-8")


def subset(expected: object, actual: object, path: str, errors: list[str]) -> None:
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            errors.append(f"{path}: expected object, got {actual!r}")
            return
        for key, value in expected.items():
            if key not in actual:
                if value is not None:
                    errors.append(f"{path}.{key}: missing")
            else:
                subset(value, actual[key], f"{path}.{key}", errors)
    elif isinstance(expected, list):
        if not isinstance(actual, list) or len(actual) != len(expected):
            errors.append(f"{path}: expected {expected!r}, got {actual!r}")
            return
        for i, (e, a) in enumerate(zip(expected, actual, strict=True)):
            subset(e, a, f"{path}[{i}]", errors)
    elif isinstance(expected, (int, float)) and not isinstance(expected, bool):
        if not isinstance(actual, (int, float)) or isinstance(actual, bool) or abs(expected - actual) > 1e-9:
            errors.append(f"{path}: expected {expected!r}, got {actual!r}")
    elif expected != actual:
        errors.append(f"{path}: expected {expected!r}, got {actual!r}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("base", help="e.g. http://127.0.0.1:3000")
    parser.add_argument("--skip", action="append", default=[], help="recipe id to skip in the run checks")
    parser.add_argument("--wait", type=float, default=60, help="seconds to wait for the server")
    args = parser.parse_args()
    base = args.base.rstrip("/")
    failures: list[str] = []

    deadline = time.time() + args.wait
    while True:
        try:
            status, _, text = request(base, "GET", "/api/recipes")
            break
        except OSError:
            if time.time() > deadline:
                print(f"server at {base} not reachable")
                return 1
            time.sleep(1)

    recipes = expected_recipes()
    listed = json.loads(text) if status == 200 else []
    if status != 200:
        failures.append(f"GET /api/recipes: {status}")
    ids = [r.get("id") for r in listed]
    if sorted(ids) != sorted(recipes):
        failures.append(f"GET /api/recipes ids: missing {sorted(set(recipes) - set(ids))}, extra {sorted(set(ids) - set(recipes))}")
    for r in listed:
        if not (isinstance(r.get("title"), str) and isinstance(r.get("input_example"), dict) and isinstance(r.get("streams"), bool)):
            failures.append(f"GET /api/recipes: bad entry {r!r}")
    if [r["id"] for r in listed if r.get("streams")] != ["bb-08-streaming"]:
        failures.append("GET /api/recipes: only bb-08-streaming streams")

    for rid, folder in recipes.items():
        if rid in args.skip:
            print(f"skip {rid}")
            continue
        case = json.loads((folder / "fixtures" / "cases.json").read_text("utf-8"))[0]
        status, _, text = request(base, "POST", f"/api/recipes/{rid}/run", json.dumps(case["input"]).encode())
        errors: list[str] = []
        if status != 200:
            errors.append(f"status {status}: {text[:200]}")
        else:
            subset(case["expect"], json.loads(text), "$", errors)
        print(("ok   " if not errors else "FAIL ") + f"run {rid}/{case['id']}")
        failures += [f"run {rid}: {e}" for e in errors]

    for path in ("/", "/api"):
        status, ctype, text = request(base, "GET", path)
        info = json.loads(text) if status == 200 else {}
        ok = status == 200 and "application/json" in ctype and info.get("service") == "polyglot-ai-cookbook"
        ok = ok and "GET /api/recipes" in info.get("endpoints", []) and info.get("demo_mode") is True
        print(("ok   " if ok else "FAIL ") + f"GET {path} -> service info")
        if not ok:
            failures.append(f"GET {path}: {status} {text[:120]}")

    checks = [
        ("POST", "/api/recipes/03-parallelization/run", b"{", 400, "invalid JSON"),
        ("POST", "/api/recipes/03-parallelization/run", b"[1]", 400, "body must be an object"),
        ("POST", "/api/recipes/03-parallelization/run", b'{"x": "' + b"a" * 70_000 + b'"}', 400, "body over 64 KiB"),
        ("POST", "/api/recipes/99-nope/run", b"{}", 404, "unknown recipe"),
        ("POST", "/api/recipes/bb-01-intelligence/stream", b"{}", 404, "recipe does not stream"),
        ("POST", "/api/recipes/bb-08-streaming/stream", b"{}", 400, "prompt missing"),
        ("GET", "/api/nothing", None, 404, "unknown route"),
    ]
    for method, path, body, want, what in checks:
        status, ctype, text = request(base, method, path, body)
        ok = status == want and "application/json" in ctype and "error" in json.loads(text or "{}")
        print(("ok   " if ok else "FAIL ") + f"{what} -> {want}")
        if not ok:
            failures.append(f"{what}: got {status} {ctype} {text[:120]}")

    case = json.loads((RECIPES / "building-blocks/08-streaming/fixtures/cases.json").read_text("utf-8"))[0]
    chunks = case["mock"]["stream"][0]
    want = "".join(f"event: delta\ndata: {json.dumps({'text': c}, separators=(',', ':'))}\n\n" for c in chunks)
    done = {"result": {"answer": "".join(chunks), "chunks": len(chunks)}}
    want += f"event: done\ndata: {json.dumps(done, separators=(',', ':'))}\n\n"
    status, ctype, text = request(base, "POST", "/api/recipes/bb-08-streaming/stream", json.dumps(case["input"]).encode())
    ok = status == 200 and ctype.startswith("text/event-stream") and text == want
    print(("ok   " if ok else "FAIL ") + "SSE stream")
    if not ok:
        failures.append(f"SSE: {status} {ctype} {text!r}")

    for f in failures:
        print("  " + f)
    print(f"{'PASS' if not failures else 'FAIL'}: {len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
