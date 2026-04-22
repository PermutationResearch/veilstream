"""PASP retention across multiple Venice models, run in parallel.

Covers both reasoning and non-reasoning architectures to see whether PASP's
marker-preservation property generalizes across the LLM landscape.

For reasoning models we set a larger ``max_tokens`` so visible ``content``
emerges after the internal reasoning buffer finishes. We measure only the
user-visible ``content`` field (what a streaming client would render) — not
``reasoning_content`` — because PASP protects the user's channel.

Output: a wide table (model × condition) of exact-wrapper retention.
"""

from __future__ import annotations

import asyncio
import os
import re
import sys
from dataclasses import dataclass

from openai import AsyncOpenAI  # type: ignore[import-not-found]

from veilstream.vault import compute_anchor

WRAP_OPEN = "⟦"
WRAP_CLOSE = "⟧"
VENICE_BASE_URL = "https://api.venice.ai/api/v1"

SYSTEM_PROMPT = (
    "Some entities in the user's message are wrapped in a privacy marker like "
    "⟦XXXX:value⟧. When you refer to those entities, copy the wrapper and its "
    "contents verbatim. Do not describe the wrapper, do not introduce new ones, "
    "do not strip the existing ones. If you'd normally abbreviate a name, use "
    "the full wrapped form instead."
)


@dataclass
class ModelSpec:
    model_id: str
    reasoning: bool
    max_tokens: int  # higher for reasoning models

    @property
    def short(self) -> str:
        return self.model_id.replace("zai-org-", "").replace("-instruct", "")


# A spread of architectures. Reasoning models get 2000 tokens so their
# visible content survives after the thinking buffer empties.
MODELS: list[ModelSpec] = [
    ModelSpec("venice-uncensored", reasoning=False, max_tokens=300),
    ModelSpec("venice-uncensored-1-2", reasoning=False, max_tokens=300),
    ModelSpec("qwen3-235b-a22b-instruct-2507", reasoning=False, max_tokens=300),
    ModelSpec("qwen3-next-80b", reasoning=False, max_tokens=300),
    ModelSpec("qwen3-5-9b", reasoning=True, max_tokens=2000),
    ModelSpec("qwen3-5-35b-a3b", reasoning=True, max_tokens=2000),
    ModelSpec("zai-org-glm-4.7-flash", reasoning=True, max_tokens=2000),
]


@dataclass
class HardCase:
    name: str
    user_msg: str


HARD_CASES = [
    HardCase(
        "creative_writing",
        "Write a 120-word letter from me to {who} thanking them warmly for their help on a project. "
        "Keep a natural tone. Mention their name at least twice in the body of the letter.",
    ),
    HardCase(
        "indirect_reference",
        "Draft a short email to {who} about rescheduling a meeting. Address them by name in the "
        "greeting and at least once in the body.",
    ),
    HardCase(
        "summarize",
        "Summarize the following in one sentence: 'The ticket was escalated to {who} for review "
        "because of the complexity of the request.' Make sure your summary mentions who handled it.",
    ),
    HardCase(
        "paraphrase",
        "Paraphrase this in a casual voice: 'Hi, I'm {who} and I'd like to inquire about the "
        "product.' Keep the same speaker name.",
    ),
    HardCase(
        "followup_question",
        "Given that {who} asked about pricing, write a 60-word response that addresses them by "
        "name and ends with a follow-up question directed at them by name.",
    ),
]

PEOPLE = [
    "Allison Hill",
    "Marcus Chen",
    "Priya Ramaswamy",
    "Jordan Reed",
    "Chen Hui Fang",
]


def wrap(anchor: str, value: str) -> str:
    return f"{WRAP_OPEN}{anchor}:{value}{WRAP_CLOSE}"


@dataclass
class CallResult:
    model: str
    condition: str
    case: str
    person: str
    exact: int
    bare: int
    first_only: int
    visible_content: str
    error: str | None = None


def measure(response: str, wrapped: str, person: str) -> tuple[int, int, int]:
    exact = len(re.findall(re.escape(wrapped), response))
    bare = len(re.findall(re.escape(person), response)) - exact
    first = person.split()[0]
    first_bare = (
        len(re.findall(rf"\b{re.escape(first)}\b", response)) - exact - bare
    )
    return exact, max(bare, 0), max(first_bare, 0)


async def one_call(
    client: AsyncOpenAI,
    spec: ModelSpec,
    case: HardCase,
    person: str,
    system_prompt: str,
    condition_label: str,
    semaphore: asyncio.Semaphore,
) -> CallResult:
    anchor = compute_anchor(b"multi-model" * 4, person, length=4)
    wrapped = wrap(anchor, person)
    user_msg = case.user_msg.format(who=wrapped)
    messages: list[dict[str, str]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": user_msg})
    async with semaphore:
        try:
            resp = await client.chat.completions.create(
                model=spec.model_id,
                messages=messages,  # type: ignore[arg-type]
                max_tokens=spec.max_tokens,
                temperature=0.3,
            )
            choice = resp.choices[0] if resp.choices else None
            text = (choice.message.content or "") if choice else ""
        except Exception as exc:  # noqa: BLE001
            return CallResult(
                model=spec.model_id,
                condition=condition_label,
                case=case.name,
                person=person,
                exact=0,
                bare=0,
                first_only=0,
                visible_content="",
                error=repr(exc),
            )
    exact, bare, first = measure(text, wrapped, person)
    return CallResult(
        model=spec.model_id,
        condition=condition_label,
        case=case.name,
        person=person,
        exact=exact,
        bare=bare,
        first_only=first,
        visible_content=text,
    )


async def run_model(
    spec: ModelSpec,
    api_key: str,
    progress_prefix: str,
) -> list[CallResult]:
    # One client per model, semaphore to limit concurrency within the model.
    client = AsyncOpenAI(api_key=api_key, base_url=VENICE_BASE_URL)
    sem = asyncio.Semaphore(4)  # up to 4 concurrent calls per model
    results: list[CallResult] = []
    tasks: list[asyncio.Task[CallResult]] = []
    for person in PEOPLE:
        for case in HARD_CASES:
            tasks.append(
                asyncio.create_task(
                    one_call(client, spec, case, person, "", "no_sys", sem)
                )
            )
            tasks.append(
                asyncio.create_task(
                    one_call(client, spec, case, person, SYSTEM_PROMPT, "with_sys", sem)
                )
            )
    done = 0
    total = len(tasks)
    for coro in asyncio.as_completed(tasks):
        r = await coro
        results.append(r)
        done += 1
        if done % 10 == 0 or done == total:
            print(
                f"{progress_prefix} [{spec.short}] {done}/{total}",
                flush=True,
            )
    return results


def print_summary(all_results: list[CallResult]) -> None:
    by_model_cond: dict[tuple[str, str], list[CallResult]] = {}
    for r in all_results:
        by_model_cond.setdefault((r.model, r.condition), []).append(r)
    rows = []
    for (model, cond), rs in sorted(by_model_cond.items()):
        total_mentions = sum(r.exact + r.bare + r.first_only for r in rs)
        exact_sum = sum(r.exact for r in rs)
        bare_sum = sum(r.bare for r in rs)
        first_sum = sum(r.first_only for r in rs)
        n_with_any = sum(1 for r in rs if (r.exact + r.bare + r.first_only) > 0)
        errors = sum(1 for r in rs if r.error)
        exact_pct = (100 * exact_sum / total_mentions) if total_mentions else 0.0
        rows.append(
            (
                model,
                cond,
                exact_sum,
                bare_sum,
                first_sum,
                n_with_any,
                len(rs),
                errors,
                exact_pct,
            )
        )
    print("\n" + "=" * 110)
    print(
        f"{'model':<42s} {'cond':<9s} {'exact':<6s} {'bare':<5s} {'first_only':<11s} "
        f"{'resp w/ref':<11s} {'err':<4s} {'exact%':<7s}"
    )
    print("-" * 110)
    for (model, cond, exact_sum, bare_sum, first_sum, n_with_any, total, errors, exact_pct) in rows:
        print(
            f"{model:<42s} {cond:<9s} {exact_sum:<6d} {bare_sum:<5d} {first_sum:<11d} "
            f"{n_with_any}/{total:<9d} {errors:<4d} {exact_pct:>5.1f}"
        )


async def main() -> None:
    api_key = os.environ.get("VENICE_API_KEY")
    if not api_key:
        print("Set VENICE_API_KEY", file=sys.stderr)
        sys.exit(1)
    print(f"Models under test: {len(MODELS)}")
    for m in MODELS:
        print(f"  {m.short:<42s} reasoning={m.reasoning}  max_tokens={m.max_tokens}")
    print()

    # Run all models in parallel.
    model_tasks = [
        asyncio.create_task(run_model(spec, api_key, f"[{i+1}/{len(MODELS)}]"))
        for i, spec in enumerate(MODELS)
    ]
    all_results: list[CallResult] = []
    for coro in asyncio.as_completed(model_tasks):
        rs = await coro
        all_results.extend(rs)
        print(f"finished: {rs[0].model}  ({len(rs)} calls)")

    print_summary(all_results)

    # Flag any models where the error rate was high.
    print("\nError samples (first 5):")
    for r in all_results[:1000]:
        if r.error:
            print(f"  {r.model:<42s} {r.condition:<9s} case={r.case:<18s} err={r.error[:100]}")
            if sum(1 for x in all_results if x.error) > 5:
                break


if __name__ == "__main__":
    asyncio.run(main())
