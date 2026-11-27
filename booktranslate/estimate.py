from __future__ import annotations

from pathlib import Path
from typing import Any

from .util import now_iso, read_json, token_estimate, write_json
from .translate import chunk_paragraphs


def _cost(input_tokens: int, output_tokens: int, price_in: float | None, price_out: float | None) -> float | None:
    if price_in is None or price_out is None:
        return None
    return (input_tokens / 1_000_000.0) * price_in + (output_tokens / 1_000_000.0) * price_out


def estimate(
    project: str | Path,
    price_in: float | None = None,
    price_out: float | None = None,
    output_ratio: float = 1.3,
    retry_factor: float = 1.15,
    currency: str = "USD",
) -> dict[str, Any]:
    """Estimate token usage and cost for the remaining translation work.

    This is an estimate based on the parsed source text and the supplied unit
    prices; it is not a quotation. Actual usage depends on the model, chunk
    boundaries, glossary size, and retries.
    """
    project = Path(project)
    manifest = read_json(project / "manifest.json", {}) or {}
    chapters = manifest.get("chapters", [])

    source_tokens = 0
    paragraph_tokens: list[int] = []
    for chapter in chapters:
        path = project / "work" / "text" / (chapter["id"] + ".json")
        for para in read_json(path, []) or []:
            text = para.get("marked") or para.get("text") or ""
            n = token_estimate(text)
            source_tokens += n
            paragraph_tokens.append(n)

    # Extraction: input is the whole source text; output is the term JSON.
    extract_input = source_tokens
    extract_output = max(200, int(source_tokens * 0.2))

    # Translation: per-chunk input (chunk + glossary subset + context + system)
    # and output (chunk * output_ratio).
    translate_input = 0
    translate_output = 0
    system_overhead = 250
    for chapter in chapters:
        path = project / "work" / "text" / (chapter["id"] + ".json")
        paragraphs = read_json(path, []) or []
        for chunk in chunk_paragraphs(paragraphs):
            chunk_tokens = sum(token_estimate(p.get("marked") or p.get("text") or "") for p in chunk)
            glossary_tokens = int(chunk_tokens * 0.25)
            translate_input += chunk_tokens + glossary_tokens + system_overhead
            translate_output += int(chunk_tokens * output_ratio)

    stages = {
        "extract": {"input_tokens": extract_input, "output_tokens": extract_output},
        "translate": {"input_tokens": translate_input, "output_tokens": translate_output},
        "qa": {"input_tokens": 0, "output_tokens": 0},
    }
    base_input = extract_input + translate_input
    base_output = extract_output + translate_output

    def scenario(factor: float) -> dict[str, Any]:
        inp = int(base_input * factor)
        out = int(base_output * factor)
        return {
            "input_tokens": inp,
            "output_tokens": out,
            "cost_usd": _cost(inp, out, price_in, price_out),
        }

    result = {
        "currency": currency,
        "prices": {"input": price_in, "output": price_out},
        "assumptions": {
            "output_ratio": output_ratio,
            "retry_factor": retry_factor,
            "system_overhead_per_chunk": system_overhead,
            "glossary_subset_ratio": 0.25,
        },
        "stages": stages,
        "totals": scenario(retry_factor),
        "scenarios": {
            "low": scenario(1.0),
            "expected": scenario(retry_factor),
            "high": scenario(retry_factor * 1.3),
        },
        "source_tokens": source_tokens,
        "estimated_at": now_iso(),
    }
    if price_in is None or price_out is None:
        result["note"] = "unit prices not provided; cost figures are null (token figures only)"
    return result


def save_estimate(project: str | Path, result: dict[str, Any]) -> dict[str, Any]:
    project = Path(project)
    manifest = read_json(project / "manifest.json", {}) or {}
    manifest["pricing"] = result
    write_json(project / "manifest.json", manifest)
    return result
