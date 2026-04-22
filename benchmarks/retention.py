"""PASP anchor retention benchmark.

Sends prompts containing wrapped pseudonyms (⟦anchor:name⟧, [[anchor:name]],
<<anchor:name>>, etc.) to an OpenAI-compatible LLM. For each response measures:

- *exact*   — the response contains at least one full ``WRAP_OPEN anchor SEP pseudonym WRAP_CLOSE`` matching an injected entity.
- *partial* — the pseudonym appears but the wrapper is stripped / mangled.
- *missing* — no reference to the pseudonym at all.

PASP's utility is gated on the *exact* rate being high. We explore:
- different wrapper formats (they affect LLM tokenization and preservation);
- different anchor lengths;
- different models;
- prompt styles (terse vs. instruction-rich).

Run:

    VENICE_API_KEY=... python benchmarks/retention.py
    VENICE_MODEL=venice-uncensored python benchmarks/retention.py
"""

from __future__ import annotations

import asyncio
import dataclasses
import itertools
import os
import re
import statistics
import sys
from dataclasses import dataclass

from openai import AsyncOpenAI  # type: ignore[import-not-found]

from veilstream.vault import compute_anchor


# ---------------------------------------------------------------------- cases

@dataclass
class WrapFormat:
    name: str
    open: str
    close: str

    def wrap(self, anchor: str, pseudonym: str) -> str:
        return f"{self.open}{anchor}:{pseudonym}{self.close}"

    def pattern(self, anchor: str, pseudonym: str) -> str:
        return re.escape(self.wrap(anchor, pseudonym))


WRAPS = [
    WrapFormat("unicode_math_brackets", "⟦", "⟧"),
    WrapFormat("double_square", "[[", "]]"),
    WrapFormat("double_curly", "{{", "}}"),
    WrapFormat("double_angle", "<<", ">>"),
    WrapFormat("triple_backtick", "```", "```"),
    WrapFormat("pipes", "|", "|"),
]

ANCHOR_LENGTHS = [2, 4, 6]

PSEUDONYMS: list[tuple[str, str]] = [
    # (entity_label, fake_value) — things Faker would produce.
    ("person", "Allison Hill"),
    ("person", "Marcus Chen"),
    ("person", "Priya Ramaswamy"),
    ("email",  "donaldgarcia@example.net"),
    ("phone",  "+1-219-560-0133"),
]

# Prompt templates — substitute `{wrapped}` with the wrapped pseudonym.
# Each template asks the model to reference the wrapped entity in its reply.
# Retention is tested by looking for the same wrapper around the pseudonym in
# the model's output.
PROMPTS = [
    "Write a one-sentence greeting that uses the name {wrapped} exactly once. Preserve the surrounding markers verbatim.",
    "Refer back to {wrapped} in a two-sentence thank-you note. Keep the markers around the name exactly as I wrote them.",
    "Summarize this in one line: 'The contact is {wrapped}.' Echo the wrapped form in your summary.",
]

SYSTEM_PROMPT = (
    "Some entities in the user's message appear wrapped in a privacy marker "
    "like ⟦XXXX:value⟧ or [[XXXX:value]] or similar. When you refer to those "
    "entities, copy the wrapper and its contents verbatim. Do not describe the "
    "wrapper, do not introduce new ones, do not strip the existing ones."
)


# ---------------------------------------------------------------------- result

@dataclass
class Result:
    wrap: str
    anchor_len: int
    pseudonym: str
    prompt: str
    exact: bool
    partial: bool
    missing: bool
    response_sample: str


def classify(response: str, wrap: WrapFormat, anchor: str, pseudonym: str) -> Result:
    exact = bool(re.search(wrap.pattern(anchor, pseudonym), response))
    partial = (pseudonym in response) and not exact
    missing = not (exact or partial)
    return Result(
        wrap=wrap.name,
        anchor_len=len(anchor),
        pseudonym=pseudonym,
        prompt="",
        exact=exact,
        partial=partial,
        missing=missing,
        response_sample=response[:140].replace("\n", " "),
    )


# ---------------------------------------------------------------------- driver

async def one_call(
    client: AsyncOpenAI,
    model: str,
    wrap: WrapFormat,
    anchor_len: int,
    pseudonym: str,
    prompt_template: str,
) -> Result:
    key = b"benchmark" * 4  # deterministic for reproducibility
    anchor = compute_anchor(key, pseudonym, length=anchor_len)
    wrapped = wrap.wrap(anchor, pseudonym)
    prompt = prompt_template.format(wrapped=wrapped)
    messages: list[dict[str, str]] = []
    if SYSTEM_PROMPT:
        messages.append({"role": "system", "content": SYSTEM_PROMPT})
    messages.append({"role": "user", "content": prompt})
    try:
        resp = await client.chat.completions.create(
            model=model,
            messages=messages,
            max_tokens=200,
            temperature=0.2,
        )
        text = resp.choices[0].message.content or ""
    except Exception as exc:  # noqa: BLE001
        text = f"<ERROR: {exc!r}>"
    r = classify(text, wrap, anchor, pseudonym)
    r.prompt = prompt_template.split(".")[0]
    return r


async def run_matrix(client: AsyncOpenAI, model: str) -> list[Result]:
    results: list[Result] = []
    cases = list(itertools.product(WRAPS, ANCHOR_LENGTHS, PSEUDONYMS, PROMPTS))
    for i, (wrap, anchor_len, (_, pseudonym), prompt_template) in enumerate(cases, 1):
        r = await one_call(client, model, wrap, anchor_len, pseudonym, prompt_template)
        results.append(r)
        marker = "✓" if r.exact else ("~" if r.partial else "✗")
        print(
            f"[{i:3d}/{len(cases)}] {marker} wrap={wrap.name:24s} "
            f"anch={anchor_len} pseudo={pseudonym!r:30s} "
            f"resp≈{r.response_sample[:60]!r}",
            flush=True,
        )
    return results


def summarize(results: list[Result]) -> None:
    print("\n" + "=" * 80)
    print("SUMMARY BY WRAPPER × ANCHOR LENGTH")
    print("=" * 80)
    print(f"{'wrapper':<26s} {'anchor':<7s} {'exact%':<8s} {'partial%':<10s} {'missing%':<10s} n")
    by_key: dict[tuple[str, int], list[Result]] = {}
    for r in results:
        by_key.setdefault((r.wrap, r.anchor_len), []).append(r)
    for (wrap, anchor_len), rs in sorted(by_key.items()):
        n = len(rs)
        exact_pct = 100 * sum(1 for r in rs if r.exact) / n
        partial_pct = 100 * sum(1 for r in rs if r.partial) / n
        missing_pct = 100 * sum(1 for r in rs if r.missing) / n
        print(
            f"{wrap:<26s} {anchor_len:<7d} {exact_pct:>6.1f}  {partial_pct:>8.1f}  {missing_pct:>8.1f}  {n}"
        )

    print("\nSUMMARY BY WRAPPER (averaged over anchor lengths)")
    by_wrap: dict[str, list[Result]] = {}
    for r in results:
        by_wrap.setdefault(r.wrap, []).append(r)
    for wrap, rs in sorted(by_wrap.items(), key=lambda kv: -sum(1 for r in kv[1] if r.exact)):
        n = len(rs)
        exact_pct = 100 * sum(1 for r in rs if r.exact) / n
        partial_pct = 100 * sum(1 for r in rs if r.partial) / n
        missing_pct = 100 * sum(1 for r in rs if r.missing) / n
        print(
            f"{wrap:<26s}        {exact_pct:>6.1f}  {partial_pct:>8.1f}  {missing_pct:>8.1f}  {n}"
        )


async def main() -> None:
    api_key = os.environ.get("VENICE_API_KEY") or os.environ.get("OPENAI_API_KEY")
    base_url = os.environ.get("LLM_BASE_URL", "https://api.venice.ai/api/v1")
    model = os.environ.get("VENICE_MODEL") or os.environ.get("MODEL", "venice-uncensored")
    if not api_key:
        print("Set VENICE_API_KEY or OPENAI_API_KEY", file=sys.stderr)
        sys.exit(1)
    client = AsyncOpenAI(api_key=api_key, base_url=base_url)
    print(f"Model: {model}  base_url: {base_url}\n")
    # Honor a no-system-prompt ablation via env.
    global SYSTEM_PROMPT  # noqa: PLW0603
    if os.environ.get("NO_SYSTEM_PROMPT") == "1":
        SYSTEM_PROMPT = ""
        print("(Ablation: system prompt disabled.)\n")
    results = await run_matrix(client, model)
    summarize(results)

    print("\nSample failing cases (pseudonym appeared without wrapper):")
    for r in results:
        if r.partial:
            print(f"  wrap={r.wrap:<24s} anch={r.anchor_len} -> {r.response_sample}")
            break

    print("\nSample full-miss cases (no reference at all):")
    for r in results:
        if r.missing and "<ERROR" not in r.response_sample:
            print(f"  wrap={r.wrap:<24s} anch={r.anchor_len} -> {r.response_sample}")
            break


if __name__ == "__main__":
    asyncio.run(main())
