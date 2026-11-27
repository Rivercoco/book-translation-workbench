from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .budget import BudgetExceeded, BudgetLedger, nonnegative
from .util import strip_code_fence, token_estimate

from .glossary import _split_aliases

MOCK_TERMS: dict[str, tuple[str, str]] = {
    "Kaladin Stormblessed": ("卡拉丁·风暴庇佑", "person"),
    "Kaladin": ("卡拉丁", "person"),
    "Shallan": ("沙兰", "person"),
    "Shattered Plains": ("破碎平原", "place"),
    "Stormlight": ("风暴光", "invented"),
    "Warcamp": ("战营", "place"),
    "Broken Bridge": ("断桥", "place"),
}

MOCK_CN_TO_EN = {
    "卡拉丁": "Kaladin",
    "沙兰": "Shallan",
    "破碎平原": "Shattered Plains",
    "风暴光": "Stormlight",
    "战营": "Warcamp",
    "断桥": "Broken Bridge",
}

STOPWORDS = {
    "the", "a", "an", "and", "or", "but", "if", "then", "than", "so", "yet",
    "he", "she", "it", "they", "we", "you", "i", "his", "her", "their", "our",
    "this", "that", "these", "those", "there", "here", "when", "where", "why",
    "what", "who", "whom", "which", "chapter", "one", "two", "three", "four",
    "five", "six", "seven", "eight", "nine", "ten", "said", "asked", "looked",
    "walked", "met", "was", "were", "is", "are", "had", "have", "has", "not",
    "with", "from", "into", "over", "under", "after", "before", "about",
}


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = 0.0

    def add(self, other: "Usage") -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        if self.cost_usd is None or other.cost_usd is None:
            self.cost_usd = None
        else:
            self.cost_usd += other.cost_usd

    def as_dict(self) -> dict[str, Any]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_usd": round(self.cost_usd, 9) if self.cost_usd is not None else None,
        }


class ProviderError(RuntimeError):
    pass


class InvalidModelOutput(ProviderError):
    """The response was received, but retrying a smaller input may fix its shape."""


class Provider:
    name = "base"

    def __init__(self, model: str = "") -> None:
        self.model = model
        self.usage = Usage()
        self.target_lang = "zh-Hans"

    def target_language_name(self) -> str:
        # Retain the original name for existing Simplified Chinese projects.
        return {"zh-Hans": "Simplified Chinese", "zh-Hant": "Traditional Chinese"}.get(
            self.target_lang, f"the language specified by BCP 47 tag {self.target_lang}"
        )

    def configure_budget(self, project: Path, limit: float | None) -> None:
        """Validate a local provider's budget; it makes no billable requests."""
        nonnegative(limit, "budget")

    def budget_summary(self) -> dict[str, Any] | None:
        return None

    def extract_terms(self, text: str, known: list[str]) -> list[dict[str, Any]]:
        raise NotImplementedError

    def translate(self, paragraphs: list[dict[str, str]], glossary: list[str], context: str) -> list[dict[str, str]]:
        raise NotImplementedError

    def example(self, term: str, candidate: str, source_context: str) -> str:
        raise NotImplementedError

    def extract_pairs(self, pairs: list[tuple[str, str]]) -> list[dict[str, Any]]:
        raise NotImplementedError

    def extract_target_terms(self, text: str) -> list[dict[str, Any]]:
        raise NotImplementedError

    def infer_sources(self, targets: list[dict[str, Any]], source_text: str) -> list[dict[str, Any]]:
        raise NotImplementedError

    def align_paragraphs(self, source: list[str], target: list[str]) -> list[dict[str, Any]]:
        raise NotImplementedError


class MockProvider(Provider):
    """Deterministic provider used for tests and for a no-key demo."""

    name = "mock"

    def __init__(self, model: str = "mock") -> None:
        super().__init__(model=model)

    def extract_terms(self, text: str, known: list[str]) -> list[dict[str, Any]]:
        candidates: dict[str, dict[str, Any]] = {}
        pattern = re.compile(r"\b[A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+){0,2}\b")
        # Never let a name span a paragraph boundary.
        for segment in re.split(r"\n+", text or ""):
            for match in pattern.finditer(segment):
                term = re.sub(r"^(The|A|An)\s+", "", match.group(0).strip(), flags=re.IGNORECASE)
                words = term.split()
                if not words or words[0].lower() in STOPWORDS or len(term) < 3:
                    continue
                key = term.lower()
                if key not in candidates:
                    start = max(0, match.start() - 45)
                    end = min(len(segment), match.end() + 45)
                    evidence = re.sub(r"\s+", " ", segment[start:end]).strip()
                    target, kind = MOCK_TERMS.get(term, ("译-" + term, "other"))
                    if term in MOCK_TERMS:
                        kind = MOCK_TERMS[term][1]
                    candidates[key] = {
                        "source": term,
                        "target": target,
                        "type": kind,
                        "gender": "",
                        "aliases": "",
                        "confidence": 0.9 if term in MOCK_TERMS else 0.55,
                        "evidence": evidence,
                    }
                candidates[key]["_count"] = candidates[key].get("_count", 0) + 1

        # Collapse "Kaladin" into "Kaladin Stormblessed" as an alias.
        for key in list(candidates):
            for other in list(candidates):
                if other != key and other.startswith(key + " "):
                    aliases = _split_aliases(candidates[other].get("aliases", ""))
                    if candidates[key]["source"] not in aliases:
                        aliases.append(candidates[key]["source"])
                    candidates[other]["aliases"] = ", ".join(aliases)
                    candidates.pop(key, None)
                    break

        rows = []
        for item in candidates.values():
            count = item.pop("_count", 0)
            if count < 2 and item["source"] not in MOCK_TERMS:
                continue
            rows.append(item)
        rows.sort(key=lambda r: (-len(r["source"].split()), r["source"]))
        return rows

    def translate(self, paragraphs: list[dict[str, str]], glossary: list[str], context: str) -> list[dict[str, str]]:
        mapping: list[tuple[str, str]] = []
        for line in glossary:
            if "=>" not in line:
                continue
            src, tgt = [part.strip() for part in line.split("=>", 1)]
            if src and tgt:
                mapping.append((src, tgt))
        mapping.sort(key=lambda pair: len(pair[0]), reverse=True)
        out = []
        for para in paragraphs:
            text = para.get("marked", "")
            for src, tgt in mapping:
                text = re.sub(r"(?<![A-Za-z])" + re.escape(src) + r"(?![A-Za-z])", tgt, text, flags=re.IGNORECASE)
            out.append({"id": para["id"], "text": "【译】" + text})
        return out

    def example(self, term: str, candidate: str, source_context: str) -> str:
        return (
            "（AI 生成示例，非原文/非译文证据）"
            + candidate + "："
            + (source_context or term)
            + "——此句为演示占位，不代表真实用法。"
        )

    def extract_pairs(self, pairs: list[tuple[str, str]]) -> list[dict[str, Any]]:
        out = []
        for pair_index, (source, target) in enumerate(pairs):
            src = ""
            tgt = ""
            for cn, en in MOCK_CN_TO_EN.items():
                if cn in target and en.casefold() in source.casefold():
                    src, tgt = en, cn
                    break
            if not src:
                en = re.findall(r"\b[A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+){0,2}\b", source)
                zh = re.findall(r"[\u3400-\u9fff]{2,3}", target)
                if not en or not zh:
                    continue
                src, tgt = en[0], zh[0]
            out.append({
                "source": src,
                "target": tgt,
                "pair_index": pair_index,
                "type": "other",
                "confidence": 0.6,
                "evidence": (source + " / " + target)[:200],
            })
        return out

    def extract_target_terms(self, text: str) -> list[dict[str, Any]]:
        counts: dict[str, int] = {}
        contexts: dict[str, str] = {}
        for cn in MOCK_CN_TO_EN:
            count = (text or "").count(cn)
            if count:
                counts[cn] = count
                idx = (text or "").find(cn)
                contexts[cn] = text[max(0, idx - 30): idx + len(cn) + 30].replace("\n", " ")
        for match in re.finditer(r"[\u3400-\u9fff]{2,3}", text or ""):
            term = match.group(0)
            if term in counts:
                continue
            if term in {"一个", "什么", "因为", "所以", "这个", "那个", "他们", "我们", "你们", "自己", "已经", "还是", "就是", "没有", "可以"}:
                continue
            counts[term] = counts.get(term, 0) + 1
            if term not in contexts:
                contexts[term] = text[max(0, match.start() - 30): match.end() + 30].replace("\n", " ")
        out = []
        for term, count in counts.items():
            out.append({"target": term, "type": "other", "count": count, "context": contexts.get(term, "")})
        out.sort(key=lambda item: (-item["count"], item["target"]))
        return out[:200]

    def align_paragraphs(self, source: list[str], target: list[str]) -> list[dict[str, Any]]:
        count = min(len(source), len(target))
        return [
            {"source_index": i, "target_index": i, "confidence": 0.8, "evidence": "mock positional alignment"}
            for i in range(count)
        ]

    def infer_sources(self, targets: list[dict[str, Any]], source_text: str) -> list[dict[str, Any]]:
        out = []
        lower = (source_text or "").casefold()
        for item in targets:
            target = str(item.get("target", ""))
            source = MOCK_CN_TO_EN.get(target)
            if not source or source.casefold() not in lower:
                continue
            out.append({
                "source": source,
                "target": target,
                "confidence": 0.7,
                "evidence": "mapped by mock transliteration table",
            })
        return out


class OpenAIProvider(Provider):
    """OpenAI-compatible chat completions provider (DeepSeek, OpenAI, etc.)."""

    name = "openai"
    max_tokens = 8192

    def __init__(
        self,
        model: str = "",
        api_key: str = "",
        base_url: str = "",
        price_in: float | None = None,
        price_out: float | None = None,
    ) -> None:
        self.base_url = (base_url or os.environ.get("BT_BASE_URL", "https://api.deepseek.com/v1")).rstrip("/")
        self.host = urlsplit(self.base_url).hostname
        super().__init__(model=model or os.environ.get("BT_MODEL") or ("deepseek-flash" if self.host == "api.deepseek.com" else ""))
        if not self.model:
            raise ProviderError("set BT_MODEL or --model for a custom endpoint")
        self.api_key = api_key or os.environ.get("BT_API_KEY", "")
        self.price_in = self._price(price_in, "BT_PRICE_INPUT")
        self.price_out = self._price(price_out, "BT_PRICE_OUTPUT")
        self.ledger: BudgetLedger | None = None
        if not self.api_key:
            raise ProviderError("BT_API_KEY is required for the openai provider (or use --provider mock)")

    @staticmethod
    def _price(value: float | None, env_name: str) -> float | None:
        configured = os.environ.get(env_name)
        if value is None and configured:
            value = float(configured)
        return nonnegative(value, env_name)

    def configure_budget(self, project: Path, limit: float | None) -> None:
        nonnegative(limit, "budget")
        if limit and (self.price_in is None or self.price_out is None):
            raise BudgetExceeded("set both input and output unit prices before using --budget")
        self.ledger = BudgetLedger(project, limit)

    def budget_summary(self) -> dict[str, Any] | None:
        return self.ledger.summary() if self.ledger else None

    def _chat(self, system: str, user: str) -> str:
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        if self.host == "api.openai.com":
            # The current OpenAI parameter includes both visible and reasoning tokens.
            payload["max_completion_tokens"] = self.max_tokens
        else:
            payload.update(max_tokens=self.max_tokens, temperature=0.2)
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        # Byte count plus a chat-framing allowance is deliberately conservative.
        # The remote endpoint must honor the output limit and configured rate ceiling.
        bound = self._cost(len(data) + 256, self.max_tokens)
        last_error = ""
        for attempt in range(3):
            req = urllib.request.Request(
                self.base_url + "/chat/completions",
                data=data,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": "Bearer " + self.api_key,
                },
                method="POST",
            )
            reservation = self.ledger.reserve(bound) if self.ledger else None
            try:
                with urllib.request.urlopen(req, timeout=180) as resp:
                    raw = resp.read()
            except urllib.error.HTTPError as exc:
                if reservation is not None and 400 <= exc.code < 500 and exc.code != 408:
                    self.ledger.release(reservation)
                last_error = "HTTP %s: %s" % (exc.code, exc.read().decode("utf-8", "replace")[:300])
                if exc.code not in (429, 500, 502, 503, 504):
                    break
            except (OSError, HTTPException) as exc:
                last_error = str(exc)
            else:
                # A response can be billable even if its JSON or translation is unusable.
                # Do not retry an HTTP success at this level or release its reservation.
                return self._account_response(raw, reservation, bound, system + user)
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1))
        raise ProviderError("LLM request failed: " + last_error)

    def _account_response(self, raw: bytes, reservation: int | None, bound: float | None, prompt: str) -> str:
        try:
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise ValueError("response must be an object")
        except (ValueError, UnicodeError) as exc:
            raise ProviderError("invalid response from model endpoint; usage could not be recovered") from exc
        usage = body.get("usage") or {}
        if not isinstance(usage, dict):
            usage = {}
        input_tokens, output_tokens = usage.get("prompt_tokens"), usage.get("completion_tokens")
        reported = all(type(count) is int and count >= 0 for count in (input_tokens, output_tokens))
        cost = self._cost(input_tokens, output_tokens) if reported else None
        if reservation is not None:
            self.ledger.settle(reservation, cost, input_tokens if reported else 0, output_tokens if reported else 0)
        choices = body.get("choices") or []
        choice = choices[0] if isinstance(choices, list) and choices else {}
        choice = choice if isinstance(choice, dict) else {}
        message = choice.get("message") or {}
        content = message.get("content") if isinstance(message, dict) else ""
        content = content if isinstance(content, str) else ""
        self.usage.add(Usage(
            input_tokens if reported else token_estimate(prompt),
            output_tokens if reported else token_estimate(content),
            cost,
        ))
        if self.ledger and self.ledger.limit is not None and cost is not None and cost > bound + 1e-12:
            raise BudgetExceeded("endpoint usage exceeded the reserved upper estimate; the reported charge was recorded")
        if choice.get("finish_reason") == "length":
            raise InvalidModelOutput("model response was truncated at its token limit")
        return content

    def _cost(self, input_tokens: int, output_tokens: int) -> float | None:
        if self.price_in is None or self.price_out is None:
            return None
        return (input_tokens / 1_000_000.0) * self.price_in + (output_tokens / 1_000_000.0) * self.price_out

    def example(self, term: str, candidate: str, source_context: str) -> str:
        system = (
            f"You are a translation assistant. Write ONE or TWO short sentences in {self.target_language_name()} "
            "that use the given candidate rendering naturally, in the genre and tone suggested by the "
            "source context. Do not invent plot. Prefix your answer with: "
            "（AI 生成示例，非原文/非译文证据）."
        )
        user = (
            "Term: " + term + "\n"
            + "Candidate rendering: " + candidate + "\n"
            + "Source context: " + (source_context or "(none)") + "\n"
        )
        return self._chat(system, user).strip()

    def extract_pairs(self, pairs: list[tuple[str, str]]) -> list[dict[str, Any]]:
        system = (
            "You align source/target paragraph pairs from a bilingual book and extract term pairs. "
            "Return ONLY a JSON array. Each item has keys: pair_index, source, target, type, confidence. "
            "Use the input pair_index and copy both terms verbatim from that pair. "
            "Only include pairs that are clearly the same entity. Confidence is 0..1."
        )
        payload = [{"pair_index": index, "source": s, "target": t} for index, (s, t) in enumerate(pairs)]
        data = self._json(system, json.dumps(payload, ensure_ascii=False))
        if not isinstance(data, list):
            raise ProviderError("extract_pairs expected a JSON array")
        out = []
        for item in data:
            if not isinstance(item, dict):
                continue
            source = str(item.get("source", "")).strip()
            target = str(item.get("target", "")).strip()
            if not source or not target:
                continue
            out.append({
                "source": source,
                "target": target,
                "pair_index": item.get("pair_index"),
                "type": str(item.get("type", "other") or "other"),
                "confidence": float(item.get("confidence", 0.6) or 0.6),
                "evidence": str(item.get("evidence", "")),
            })
        return out

    def extract_target_terms(self, text: str) -> list[dict[str, Any]]:
        system = (
            "You extract Chinese proper nouns and recurring terms from a translated book. "
            "Return ONLY a JSON array. Each item has keys: target, type, count, context. "
            "type is one of person, place, org, work, invented, title, other. "
            "Skip ordinary words and one-off mentions."
        )
        data = self._json(system, (text or "")[:30000])
        if not isinstance(data, list):
            raise ProviderError("extract_target_terms expected a JSON array")
        out = []
        for item in data:
            if not isinstance(item, dict) or not item.get("target"):
                continue
            out.append({
                "target": str(item.get("target", "")).strip(),
                "type": str(item.get("type", "other") or "other"),
                "count": int(item.get("count", 1) or 1),
                "context": str(item.get("context", "")),
            })
        return out

    def infer_sources(self, targets: list[dict[str, Any]], source_text: str) -> list[dict[str, Any]]:
        system = (
            "You infer the source-language term for each Chinese term, using the English source text sample. "
            "ONLY return a source term that appears verbatim in the English sample. "
            "Return ONLY a JSON array. Each item has keys: target, source, confidence, evidence. "
            "If you cannot find a matching source term, omit the item. confidence is 0..1."
        )
        payload = [{"target": t.get("target", ""), "context": t.get("context", "")} for t in targets[:200]]
        user = (
            "Chinese terms:\n" + json.dumps(payload, ensure_ascii=False)
            + "\n\nEnglish source sample:\n" + (source_text or "")[:20000]
        )
        data = self._json(system, user)
        if not isinstance(data, list):
            raise ProviderError("infer_sources expected a JSON array")
        out = []
        for item in data:
            if not isinstance(item, dict):
                continue
            source = str(item.get("source", "")).strip()
            target = str(item.get("target", "")).strip()
            if not source or not target:
                continue
            out.append({
                "source": source,
                "target": target,
                "confidence": float(item.get("confidence", 0.4) or 0.4),
                "evidence": str(item.get("evidence", "")),
            })
        return out

    def align_paragraphs(self, source: list[str], target: list[str]) -> list[dict[str, Any]]:
        system = (
            "Align only the two supplied windows of previously unresolved bilingual paragraphs. "
            "Return a JSON array with source_span, target_span, confidence. A span is [start, end) "
            "with zero-based indices and covers one to three consecutive paragraphs. "
            "Keep both sides in order. Omit gaps and uncertain matches. Do not reuse a paragraph."
        )
        user = json.dumps({"source": source, "target": target}, ensure_ascii=False)
        data = self._json(system, user)
        if not isinstance(data, list):
            raise ProviderError("align_paragraphs expected a JSON array")
        # The window adjudicator validates the whole response together; filtering
        # invalid elements here would hide overlapping or out-of-range proposals.
        return data

    def _json(self, system: str, user: str) -> Any:
        content = strip_code_fence(self._chat(system, user))
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            start = content.find("[")
            end = content.rfind("]")
            if start >= 0 and end > start:
                try:
                    return json.loads(content[start : end + 1])
                except json.JSONDecodeError:
                    pass
            raise InvalidModelOutput("model did not return valid JSON")

    def extract_terms(self, text: str, known: list[str]) -> list[dict[str, Any]]:
        system = (
            "You extract proper nouns and recurring terms from a book for a translation glossary. "
            "Return ONLY a JSON array. Each item: {\"source\",\"target\",\"type\",\"gender\","
            "\"aliases\",\"confidence\",\"evidence\"}. "
            "type is one of person, place, org, work, invented, title, other. "
            "confidence is 0..1. evidence is a short verbatim quote from the text. "
            "Skip ordinary words, sentence-initial words that are not names, and one-off mentions. "
            f"Propose a rendering in {self.target_language_name()}. "
            "If you have insufficient evidence for a rendering, use a plausible transliteration and lower confidence."
        )
        user = "Known terms (already decided, do not contradict):\n" + ("\n".join(known[:200]) or "(none)") + "\n\nText:\n" + text
        data = self._json(system, user)
        if not isinstance(data, list):
            raise ProviderError("extract_terms expected a JSON array")
        rows = []
        for item in data:
            if not isinstance(item, dict) or not item.get("source"):
                continue
            rows.append({
                "source": str(item.get("source", "")).strip(),
                "target": str(item.get("target", "")).strip(),
                "type": str(item.get("type", "other")).strip() or "other",
                "gender": str(item.get("gender", "")).strip(),
                "aliases": item.get("aliases", "") if isinstance(item.get("aliases", ""), str) else ", ".join(item.get("aliases", [])),
                "confidence": float(item.get("confidence", 0.5) or 0.5),
                "evidence": str(item.get("evidence", "")).strip(),
            })
        return rows

    def translate(self, paragraphs: list[dict[str, str]], glossary: list[str], context: str) -> list[dict[str, str]]:
        system = (
            f"You are a careful literary translator. Translate each paragraph into {self.target_language_name()}. "
            "Rules: (1) keep every <xN>...</xN> or <xN/> placeholder exactly once and never translate it; "
            "(2) use the glossary exactly for the listed source terms; (3) keep paragraph ids; "
            "(4) do not merge or split paragraphs; (5) return ONLY a JSON array of {\"id\",\"text\"}. "
            "Translate meaning, not word-for-word; keep dialogue natural."
        )
        payload = []
        for para in paragraphs:
            payload.append({"id": para["id"], "text": para.get("marked", "")})
        user = (
            "Glossary (source => target):\n"
            + ("\n".join(glossary) or "(none)")
            + "\n\nContext (previous paragraphs, do not translate):\n"
            + (context or "(none)")
            + "\n\nParagraphs to translate:\n"
            + json.dumps(payload, ensure_ascii=False)
        )
        data = self._json(system, user)
        if not isinstance(data, list):
            raise InvalidModelOutput("translate expected a JSON array")
        out = []
        for item in data:
            if isinstance(item, dict) and item.get("id") and isinstance(item.get("text"), str):
                out.append({"id": str(item["id"]), "text": item["text"]})
        return out


def make_provider(
    kind: str = "mock",
    model: str = "",
    api_key: str = "",
    base_url: str = "",
    price_in: float | None = None,
    price_out: float | None = None,
) -> Provider:
    if kind == "mock":
        return MockProvider(model=model or "mock")
    if kind in ("openai", "deepseek"):
        return OpenAIProvider(model=model, api_key=api_key, base_url=base_url, price_in=price_in, price_out=price_out)
    raise ProviderError("unknown provider: " + kind)
