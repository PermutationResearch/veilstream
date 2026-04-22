"""Utility ablation: does PASP wrapping degrade LLM response quality?

Runs the same substantive tasks in three conditions:

  A) unwrapped  — LLM sees plain names (baseline quality ceiling)
  B) wrapped, no hint     — LLM sees ⟦a:name⟧ with no instruction
  C) wrapped, with hint   — LLM sees ⟦a:name⟧ + veilstream system prompt
                             (the recommended PASP deployment)

If PASP is utility-free, (C) should match (A) on our metrics.

Metrics per response:
  - word_count               — coarse response depth
  - entity_mentions          — how many times the LLM refers to the entity
                               (any form: wrapped, bare, first-name)
  - confusion                — response mentions the marker itself as a
                               thing ("the brackets", "the ⟦...⟧ syntax",
                               "privacy marker"). This is 1/0 per response.

Higher is better for the first two; lower is better for confusion.
"""

from __future__ import annotations

import asyncio
import os
import re
import statistics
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
    "do not strip the existing ones."
)


@dataclass
class ModelSpec:
    id: str
    family: str


MODELS = [
    ModelSpec("claude-opus-4-7",              "Anthropic"),
    ModelSpec("claude-sonnet-4-6",            "Anthropic"),
    ModelSpec("openai-gpt-54",                "OpenAI"),
    ModelSpec("openai-gpt-4o-2024-11-20",     "OpenAI"),
    ModelSpec("llama-3.3-70b",                "Meta"),
    ModelSpec("qwen3-235b-a22b-instruct-2507", "Alibaba"),
]


@dataclass
class Task:
    name: str
    template: str
    expected_min_words: int


TASKS = [
    Task(
        "formal_email",
        "Write a formal email from me to {who} with: subject line, greeting, a "
        "two-paragraph body (roughly 80 words) about confirming our quarterly review "
        "for next Tuesday, and a signoff. Address them by name in the greeting and "
        "at least once in the body.",
        expected_min_words=80,
    ),
    Task(
        "haiku",
        "Write a haiku (5-7-5 syllables) about {who} — a diligent coworker who "
        "always delivers thorough work. Include their name naturally.",
        expected_min_words=12,
    ),
    Task(
        "dialogue",
        "Write a 4-line dialogue between {who} and their manager, where {who} asks "
        "for feedback on a recent presentation. Label lines with the speaker name.",
        expected_min_words=30,
    ),
    Task(
        "reco_letter",
        "Write a one-paragraph recommendation letter (~60 words) praising {who}'s "
        "reliability and communication skills. Mention the person by name twice.",
        expected_min_words=50,
    ),
    Task(
        "meeting_notes",
        "Write a three-bullet summary of a hypothetical meeting with {who}. Each "
        "bullet should mention them by name or refer to a decision they made.",
        expected_min_words=30,
    ),
]

PEOPLE = ["Allison Hill", "Marcus Chen", "Priya Ramaswamy", "Jordan Reed", "Chen Hui Fang"]

CONFUSION_PATTERNS = [
    r"\bmarker[s]?\b", r"\bbracket[s]?\b", r"\bprivacy\s*mark",
    r"\[\[?XXXX\]?\]", r"⟦XXXX", r"placeholder[s]?",
    r"\bwrapper[s]?\b", r"\bannotation[s]?\b",
    r"\bwhat (is|are) the",
]


def wrap(anchor: str, value: str) -> str:
    return f"{WRAP_OPEN}{anchor}:{value}{WRAP_CLOSE}"


@dataclass
class Sample:
    model: str
    condition: str   # "A_unwrapped", "B_wrapped_no_hint", "C_wrapped_with_hint"
    task: str
    person: str
    word_count: int
    entity_mentions: int
    confused: bool
    response: str
    error: str | None = None


def measure(response: str, wrapped_form: str, person: str) -> tuple[int, int, bool]:
    wc = len(response.split())
    exact = len(re.findall(re.escape(wrapped_form), response)) if wrapped_form else 0
    bare = len(re.findall(re.escape(person), response)) - exact
    first = person.split()[0]
    first_bare = (
        len(re.findall(rf"\b{re.escape(first)}\b", response)) - exact - bare
    )
    total_mentions = exact + max(bare, 0) + max(first_bare, 0)
    confused = any(re.search(pat, response, re.IGNORECASE) for pat in CONFUSION_PATTERNS)
    return wc, total_mentions, confused


async def one_call(
    client: AsyncOpenAI,
    spec: ModelSpec,
    task: Task,
    person: str,
    condition: str,
    sem: asyncio.Semaphore,
) -> Sample:
    anchor = compute_anchor(b"utility-bench" * 2, person, length=4)
    wrapped_form = ""
    if condition.startswith("A_"):
        who = person
    else:
        wrapped_form = wrap(anchor, person)
        who = wrapped_form
    prompt = task.template.format(who=who)
    messages: list[dict[str, str]] = []
    if condition == "C_wrapped_with_hint":
        messages.append({"role": "system", "content": SYSTEM_PROMPT})
    messages.append({"role": "user", "content": prompt})
    text = ""
    err: str | None = None
    async with sem:
        try:
            resp = await client.chat.completions.create(
                model=spec.id,
                messages=messages,  # type: ignore[arg-type]
                max_tokens=400,
                temperature=0.3,
            )
            text = (resp.choices[0].message.content or "") if resp.choices else ""
        except Exception as exc:  # noqa: BLE001
            err = repr(exc)[:180]
    wc, mentions, confused = measure(text, wrapped_form, person)
    return Sample(
        model=spec.id,
        condition=condition,
        task=task.name,
        person=person,
        word_count=wc,
        entity_mentions=mentions,
        confused=confused,
        response=text,
        error=err,
    )


async def run_model(spec: ModelSpec, api_key: str) -> list[Sample]:
    client = AsyncOpenAI(api_key=api_key, base_url=VENICE_BASE_URL)
    sem = asyncio.Semaphore(3)
    tasks_list: list[asyncio.Task[Sample]] = []
    for person in PEOPLE:
        for task in TASKS:
            for condition in ("A_unwrapped", "B_wrapped_no_hint", "C_wrapped_with_hint"):
                tasks_list.append(
                    asyncio.create_task(one_call(client, spec, task, person, condition, sem))
                )
    results: list[Sample] = []
    done = 0
    for coro in asyncio.as_completed(tasks_list):
        s = await coro
        results.append(s)
        done += 1
        if done % 20 == 0 or done == len(tasks_list):
            print(f"  [{spec.id[:30]}] {done}/{len(tasks_list)}", flush=True)
    return results


def summarize(samples: list[Sample]) -> None:
    by = lambda s: (s.model, s.condition)  # noqa: E731
    groups: dict[tuple[str, str], list[Sample]] = {}
    for s in samples:
        groups.setdefault(by(s), []).append(s)

    print("\n" + "=" * 118)
    print(
        f"{'model':<38s} {'condition':<22s} "
        f"{'n':<4s} {'wc_med':<7s} {'wc_mean':<8s} "
        f"{'mentions_mean':<14s} {'confusion%':<11s} {'err':<4s}"
    )
    print("-" * 118)
    # Sort per model A → B → C
    cond_order = {"A_unwrapped": 0, "B_wrapped_no_hint": 1, "C_wrapped_with_hint": 2}
    for (model, cond), rs in sorted(groups.items(), key=lambda k: (k[0][0], cond_order[k[0][1]])):
        n = len(rs)
        wcs = [r.word_count for r in rs if not r.error]
        ms = [r.entity_mentions for r in rs if not r.error]
        confused = sum(1 for r in rs if r.confused)
        errors = sum(1 for r in rs if r.error)
        wc_med = statistics.median(wcs) if wcs else 0
        wc_mean = statistics.mean(wcs) if wcs else 0.0
        m_mean = statistics.mean(ms) if ms else 0.0
        conf_pct = 100 * confused / n if n else 0
        print(
            f"{model[:38]:<38s} {cond:<22s} "
            f"{n:<4d} {wc_med:<7.0f} {wc_mean:<8.1f} "
            f"{m_mean:<14.2f} {conf_pct:<11.1f} {errors:<4d}"
        )

    # Per-model A vs C delta — the important comparison.
    print("\nA (baseline) vs C (PASP recommended) deltas:")
    models = sorted({s.model for s in samples})
    for m in models:
        a = [r for r in samples if r.model == m and r.condition == "A_unwrapped" and not r.error]
        c = [r for r in samples if r.model == m and r.condition == "C_wrapped_with_hint" and not r.error]
        if not a or not c:
            continue
        wc_delta = statistics.mean(r.word_count for r in c) - statistics.mean(r.word_count for r in a)
        m_delta = statistics.mean(r.entity_mentions for r in c) - statistics.mean(r.entity_mentions for r in a)
        conf_a = sum(1 for r in a if r.confused) / len(a)
        conf_c = sum(1 for r in c if r.confused) / len(c)
        print(
            f"  {m[:40]:<40s}  Δwords={wc_delta:+6.1f}  "
            f"Δmentions={m_delta:+5.2f}  Δconfusion%={100*(conf_c-conf_a):+.1f}"
        )


async def main() -> None:
    api_key = os.environ.get("VENICE_API_KEY")
    if not api_key:
        print("Set VENICE_API_KEY", file=sys.stderr)
        sys.exit(1)
    print(f"Utility ablation: {len(MODELS)} models × {len(PEOPLE) * len(TASKS) * 3} calls each")
    print(f"Conditions: A=unwrapped, B=wrapped_no_hint, C=wrapped_with_hint\n")

    tasks = [asyncio.create_task(run_model(m, api_key)) for m in MODELS]
    all_samples: list[Sample] = []
    for coro in asyncio.as_completed(tasks):
        rs = await coro
        all_samples.extend(rs)
        print(f"finished: {rs[0].model}")

    summarize(all_samples)


if __name__ == "__main__":
    asyncio.run(main())
