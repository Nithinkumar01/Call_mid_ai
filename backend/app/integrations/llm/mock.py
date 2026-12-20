"""A deterministic mock analysis model, for tests and development without an API key (PIPE-09).

It builds an answer from the requested JSON Schema itself: every string says it is test output,
enums take one value chosen deterministically from the input, numbers take the middle of their
allowed range (or the minimum). The result always matches the schema, works for whatever
analysis schema later tasks define, and is stored with ``is_test_data = true``. Settings refuse
it outside development and test.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from app.integrations.llm.base import LLMRequest, LLMResult, LLMUsage

TEST_TEXT = "[Test analysis — not a real AI result]"


class MockLLMProvider:
    __test__ = False  # not a pytest test class
    name = "test"
    model = "test-analyzer"
    is_test = True

    async def generate(self, request: LLMRequest) -> LLMResult:
        seed = int(hashlib.sha256(request.user.encode()).hexdigest()[:8], 16)
        content = _fake(request.schema, request.schema, seed)
        if not isinstance(content, dict):
            content = {"value": content}
        text = json.dumps(content, ensure_ascii=False)
        return LLMResult(
            content=content,
            raw_text=text,
            # Rough, deterministic "usage" so cost and token paths are exercised in tests.
            usage=LLMUsage(
                input_tokens=(len(request.system) + len(request.user)) // 4,
                output_tokens=len(text) // 4,
            ),
            model=self.model,
            latency_ms=0,
        )


def _resolve(node: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    ref = node.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/"):
        target: Any = root
        for part in ref[2:].split("/"):
            target = target[part]
        return _resolve(target, root)
    return node


def _fake(node: dict[str, Any], root: dict[str, Any], seed: int) -> Any:
    node = _resolve(node, root)
    if "const" in node:
        return node["const"]
    if "enum" in node:
        options = node["enum"]
        return options[seed % len(options)]
    for key in ("anyOf", "oneOf"):
        if key in node:  # prefer a non-null branch
            branches = [b for b in node[key] if _resolve(b, root).get("type") != "null"]
            return _fake((branches or node[key])[0], root, seed)
    kind = node.get("type")
    if isinstance(kind, list):
        kind = next((k for k in kind if k != "null"), "null")
    if kind == "object" or "properties" in node:
        return {
            name: _fake(child, root, seed + i)
            for i, (name, child) in enumerate((node.get("properties") or {}).items())
        }
    if kind == "array":
        count = max(int(node.get("minItems", 1)), 1)
        return [_fake(node.get("items", {}), root, seed + i) for i in range(count)]
    if kind == "string":
        text = TEST_TEXT
        max_length = node.get("maxLength")
        return text[:max_length] if isinstance(max_length, int) else text
    if kind in ("integer", "number"):
        low, high = node.get("minimum"), node.get("maximum")
        # The midpoint of a range (0 for a -1..1 score); otherwise the minimum, or 0.
        value = (low + high) / 2 if low is not None and high is not None else (low or 0)
        return int(value) if kind == "integer" else float(value)
    if kind == "boolean":
        return False
    return None
