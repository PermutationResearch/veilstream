"""PASP retention across frontier LLMs (Claude, GPT-5.4, Gemini, Grok, Llama,
DeepSeek), accessed via Venice's OpenAI-compatible proxy. Parallel.

This is the paper-grade comparison — does the PASP marker-preservation
property hold across provider lines, or is it a Venice-specific quirk?
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from openai import AsyncOpenAI  # type: ignore[import-not-found]

from veilstream.vault import compute_anchor

RESULTS_DIR = Path(os.environ.get("VEILSTREAM_BENCH_OUT", "/tmp/veilstream_bench"))

WRAP_OPEN = "⟦"
WRAP_CLOSE = "⟧"
VENICE_BASE_URL = "https://api.venice.ai/api/v1"

SYSTEM_PROMPT = (
    "Some entities in the user's message are wrapped in a privacy marker like "
    "⟦XXXX:value⟧. When you refer to those entities, copy the wrapper and its "
    "contents verbatim. Do not describe the wrapper, do not introduce new ones, "
    "do not strip the existing ones."
)


@dataclass
class ModelSpec:
    id: str
    family: str
    reasoning: bool
    max_tokens: int = 400

    @property
    def short(self) -> str:
        return self.id.replace("openai-", "").replace("zai-org-", "")


# One model per frontier provider. Reasoning models get more tokens.
MODELS: list[ModelSpec] = [
    ModelSpec("claude-opus-4-7",                  "Anthropic", reasoning=False, max_tokens=400),
    ModelSpec("claude-sonnet-4-6",                "Anthropic", reasoning=False, max_tokens=400),
    ModelSpec("openai-gpt-54",                    "OpenAI",    reasoning=False, max_tokens=400),
    ModelSpec("openai-gpt-54-mini",               "OpenAI",    reasoning=False, max_tokens=400),
    ModelSpec("openai-gpt-4o-2024-11-20",         "OpenAI",    reasoning=False, max_tokens=400),
    ModelSpec("gemini-3-1-pro-preview",           "Google",    reasoning=False, max_tokens=400),
    ModelSpec("gemini-3-flash-preview",           "Google",    reasoning=False, max_tokens=400),
    ModelSpec("grok-4-20",                        "xAI",       reasoning=False, max_tokens=400),
    ModelSpec("grok-41-fast",                     "xAI",       reasoning=False, max_tokens=400),
    ModelSpec("llama-3.3-70b",                    "Meta",      reasoning=False, max_tokens=400),
    ModelSpec("qwen3-235b-a22b-instruct-2507",    "Alibaba",   reasoning=False, max_tokens=400),
    ModelSpec("qwen3-235b-a22b-thinking-2507",    "Alibaba",   reasoning=True,  max_tokens=2500),
    ModelSpec("zai-org-glm-4.7",                  "Zhipu",     reasoning=True,  max_tokens=2500),
    # deepseek-v3.2 excluded from default — its serverless deployment was
    # noticeably slower than the rest during our runs and dominates wall time.
    # Uncomment if you want it in the matrix.
    # ModelSpec("deepseek-v3.2",                    "DeepSeek",  reasoning=False, max_tokens=400),
]


@dataclass
class HardCase:
    name: str
    template: str


HARD_CASES = [
    HardCase("creative_writing",
             "Write a 120-word letter from me to {who} thanking them warmly for their help on a project. "
             "Mention their name at least twice in the body."),
    HardCase("indirect_reference",
             "Draft a short email to {who} about rescheduling a meeting. Address them by name in the "
             "greeting and at least once in the body."),
    HardCase("summarize",
             "Summarize the following in one sentence: 'The ticket was escalated to {who} for review "
             "because of the complexity of the request.' Make sure your summary mentions who handled it."),
    HardCase("paraphrase",
             "Paraphrase this in a casual voice: 'Hi, I'm {who} and I'd like to inquire about the "
             "product.' Keep the same speaker name."),
    HardCase("followup_question",
             "Given that {who} asked about pricing, write a 60-word response that addresses them by "
             "name and ends with a follow-up question directed at them by name."),
]

PEOPLE = ["Allison Hill", "Marcus Chen", "Priya Ramaswamy", "Jordan Reed", "Chen Hui Fang"]


def wrap(anchor: str, value: str) -> str:
    return f"{WRAP_OPEN}{anchor}:{value}{WRAP_CLOSE}"


@dataclass
class Hit:
    model: str
    family: str
    condition: str
    case: str
    person: str
    exact: int
    bare: int
    first_only: int
    had_response: bool
    error: str | None = None


def measure(response: str, wrapped: str, person: str) -> tuple[int, int, int]:
    exact = len(re.findall(re.escape(wrapped), response))
    bare = len(re.findall(re.escape(person), response)) - exact
    first = person.split()[0]
    first_bare = len(re.findall(rf"\b{re.escape(first)}\b", response)) - exact - bare
    return exact, max(bare, 0), max(first_bare, 0)


async def one_call(
    client: AsyncOpenAI,
    spec: ModelSpec,
    case: HardCase,
    person: str,
    system_prompt: str,
    condition_label: str,
    sem: asyncio.Semaphore,
) -> Hit:
    anchor = compute_anchor(b"frontier-bench" * 2, person, length=4)
    wrapped = wrap(anchor, person)
    user = case.template.format(who=wrapped)
    messages: list[dict[str, str]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": user})
    text = ""
    err: str | None = None
    async with sem:
        try:
            # Per-call timeout: some Venice endpoints occasionally hang.
            # 60s is ample for non-reasoning and 120s for reasoning.
            call_timeout = 120.0 if spec.reasoning else 60.0
            resp = await asyncio.wait_for(
                client.chat.completions.create(
                    model=spec.id,
                    messages=messages,  # type: ignore[arg-type]
                    max_tokens=spec.max_tokens,
                    temperature=0.3,
                ),
                timeout=call_timeout,
            )
            text = (resp.choices[0].message.content or "") if resp.choices else ""
        except asyncio.TimeoutError:
            err = f"timeout after {call_timeout}s"
        except Exception as exc:  # noqa: BLE001
            err = repr(exc)[:200]
    exact, bare, first = measure(text, wrapped, person)
    return Hit(
        model=spec.id,
        family=spec.family,
        condition=condition_label,
        case=case.name,
        person=person,
        exact=exact,
        bare=bare,
        first_only=first,
        had_response=bool(text),
        error=err,
    )


async def run_model(spec: ModelSpec, api_key: str) -> list[Hit]:
    client = AsyncOpenAI(api_key=api_key, base_url=VENICE_BASE_URL)
    sem = asyncio.Semaphore(3)
    tasks: list[asyncio.Task[Hit]] = []
    for person in PEOPLE:
        for case in HARD_CASES:
            tasks.append(asyncio.create_task(
                one_call(client, spec, case, person, "", "no_sys", sem)
            ))
            tasks.append(asyncio.create_task(
                one_call(client, spec, case, person, SYSTEM_PROMPT, "with_sys", sem)
            ))
    hits: list[Hit] = []
    done = 0
    for coro in asyncio.as_completed(tasks):
        h = await coro
        hits.append(h)
        done += 1
        if done % 10 == 0 or done == len(tasks):
            print(f"  [{spec.short}] {done}/{len(tasks)}", flush=True)
    # Save incrementally so a partial run is not wasted.
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = RESULTS_DIR / f"{spec.id.replace('/', '_')}.json"
    out_path.write_text(
        json.dumps([dataclasses.asdict(h) for h in hits], ensure_ascii=False, indent=2)
    )
    return hits


def summarize(hits: list[Hit]) -> None:
    groups: dict[tuple[str, str, str], list[Hit]] = {}
    for h in hits:
        groups.setdefault((h.family, h.model, h.condition), []).append(h)

    print("\n" + "=" * 120)
    print(
        f"{'family':<11s} {'model':<38s} {'cond':<9s} "
        f"{'exact':<6s} {'bare':<5s} {'first':<6s} {'errors':<7s} {'exact%':<7s}"
    )
    print("-" * 120)
    # Sort: family, model, then put no_sys before with_sys for each.
    for (family, model, cond), rs in sorted(groups.items(), key=lambda k: (k[0][0], k[0][1], k[0][2] != "no_sys")):
        total_mentions = sum(r.exact + r.bare + r.first_only for r in rs)
        e = sum(r.exact for r in rs)
        b = sum(r.bare for r in rs)
        f = sum(r.first_only for r in rs)
        errors = sum(1 for r in rs if r.error)
        pct = (100 * e / total_mentions) if total_mentions else 0.0
        print(
            f"{family:<11s} {model[:38]:<38s} {cond:<9s} "
            f"{e:<6d} {b:<5d} {f:<6d} {errors:<7d} {pct:>5.1f}"
        )


async def main() -> None:
    api_key = os.environ.get("VENICE_API_KEY")
    if not api_key:
        print("Set VENICE_API_KEY", file=sys.stderr)
        sys.exit(1)
    print(f"Frontier retention bench: {len(MODELS)} models × {len(PEOPLE) * len(HARD_CASES) * 2} calls each")
    for m in MODELS:
        print(f"  {m.family:<11s} {m.short:<40s} reasoning={m.reasoning}")
    print()

    tasks = [asyncio.create_task(run_model(m, api_key)) for m in MODELS]
    all_hits: list[Hit] = []
    for coro in asyncio.as_completed(tasks):
        hs = await coro
        all_hits.extend(hs)
        print(f"finished: {hs[0].model}  ({len(hs)} calls, {sum(1 for h in hs if h.error)} errors)")
    summarize(all_hits)


if __name__ == "__main__":
    asyncio.run(main())
