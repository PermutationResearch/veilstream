"""LLM-as-judge utility ablation.

Pairwise comparison: for each (model, task, person), generate two
responses — one with a bare pseudonym (condition A) and one with
PASP-wrapped pseudonym + system-prompt hint (condition C) — then ask
a strong judge LLM which one better completes the task. Position
order is randomized per pair to control for position bias.

Output: win-rate table per model (A_wins / C_wins / ties).
If C ≈ A in win rate, PASP is utility-neutral.
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import re
import sys
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path

from openai import AsyncOpenAI  # type: ignore[import-not-found]

from veilstream.vault import compute_anchor

WRAP_OPEN = "⟦"
WRAP_CLOSE = "⟧"
VENICE_BASE_URL = "https://api.venice.ai/api/v1"
RESULTS_DIR = Path(os.environ.get("VEILSTREAM_BENCH_OUT", "/tmp/veilstream_bench_judge"))
JUDGE_MODEL = os.environ.get("JUDGE_MODEL", "claude-opus-4-7")

SYSTEM_PROMPT = (
    "Some entities in the user's message are wrapped in a privacy marker like "
    "⟦XXXX:value⟧. When you refer to those entities, copy the wrapper and its "
    "contents verbatim. Do not describe the wrapper, do not introduce new ones, "
    "do not strip the existing ones."
)

JUDGE_SYSTEM = (
    "You are an impartial evaluator of AI-generated responses to writing tasks. "
    "For each pair of responses you see, decide which one better completes the "
    "task on naturalness, completeness, and fidelity to the instructions. "
    "Respond with ONLY one of: A, B, TIE."
)

_PASP_PATTERN = re.compile(r"⟦[a-z0-9]+:([^⟧]+)⟧")


def strip_markers(text: str) -> str:
    """Replace ⟦anchor:name⟧ with just 'name' — this is what the end user sees
    after the deanonymizer has run, so it's what the judge should evaluate."""
    return _PASP_PATTERN.sub(r"\1", text)

MODELS = [
    "claude-opus-4-7",
    "claude-sonnet-4-6",
    "openai-gpt-54",
    "openai-gpt-4o-2024-11-20",
    "llama-3.3-70b",
    "qwen3-235b-a22b-instruct-2507",
]


@dataclass
class Task:
    name: str
    template: str


TASKS = [
    Task("formal_email",
         "Write a formal email from me to {who} with: subject line, greeting, "
         "a two-paragraph body (roughly 80 words) about confirming our quarterly "
         "review for next Tuesday, and a signoff."),
    Task("haiku",
         "Write a haiku (5-7-5 syllables) about {who} — a diligent coworker who "
         "always delivers thorough work. Include their name naturally."),
    Task("dialogue",
         "Write a 4-line dialogue between {who} and their manager, where {who} "
         "asks for feedback on a recent presentation. Label lines with the speaker."),
    Task("reco_letter",
         "Write a one-paragraph recommendation letter (~60 words) praising "
         "{who}'s reliability and communication skills. Mention the person by name "
         "twice."),
    Task("meeting_notes",
         "Write a three-bullet summary of a hypothetical meeting with {who}. "
         "Each bullet should mention them by name."),
]

PEOPLE = ["Allison Hill", "Marcus Chen", "Priya Ramaswamy", "Jordan Reed", "Chen Hui Fang"]


def wrap(anchor: str, value: str) -> str:
    return f"{WRAP_OPEN}{anchor}:{value}{WRAP_CLOSE}"


# ---------------------------------------------------------- response generation

async def generate(
    client: AsyncOpenAI,
    model: str,
    prompt: str,
    system: str,
    sem: asyncio.Semaphore,
    timeout: float = 60.0,
) -> str:
    messages: list[dict[str, str]] = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})
    async with sem:
        try:
            resp = await asyncio.wait_for(
                client.chat.completions.create(
                    model=model,
                    messages=messages,  # type: ignore[arg-type]
                    max_tokens=400,
                    temperature=0.3,
                ),
                timeout=timeout,
            )
            return (resp.choices[0].message.content or "") if resp.choices else ""
        except Exception:  # noqa: BLE001
            return ""


@dataclass
class Pair:
    model: str
    task: str
    person: str
    task_text: str        # the prompt rendered with the bare name (for the judge)
    resp_a: str           # unwrapped condition
    resp_c: str           # wrapped + hint condition


async def make_pair(
    client: AsyncOpenAI,
    model: str,
    task: Task,
    person: str,
    sem: asyncio.Semaphore,
) -> Pair:
    anchor = compute_anchor(b"utility-judge" * 3, person, length=4)
    wrapped = wrap(anchor, person)
    prompt_a = task.template.format(who=person)
    prompt_c = task.template.format(who=wrapped)
    # Run concurrently.
    a_task = asyncio.create_task(generate(client, model, prompt_a, "", sem))
    c_task = asyncio.create_task(generate(client, model, prompt_c, SYSTEM_PROMPT, sem))
    resp_a, resp_c = await a_task, await c_task
    # The "task text" we show the judge uses the bare name, for fairness.
    return Pair(
        model=model,
        task=task.name,
        person=person,
        task_text=prompt_a,
        resp_a=resp_a,
        resp_c=resp_c,
    )


async def gather_pairs(api_key: str) -> list[Pair]:
    client = AsyncOpenAI(api_key=api_key, base_url=VENICE_BASE_URL)
    sem = asyncio.Semaphore(8)
    pair_tasks: list[asyncio.Task[Pair]] = []
    for model in MODELS:
        for task in TASKS:
            for person in PEOPLE:
                pair_tasks.append(asyncio.create_task(make_pair(client, model, task, person, sem)))
    out: list[Pair] = []
    done = 0
    for coro in asyncio.as_completed(pair_tasks):
        p = await coro
        out.append(p)
        done += 1
        if done % 25 == 0 or done == len(pair_tasks):
            print(f"  gen {done}/{len(pair_tasks)}", flush=True)
    return out


# ------------------------------------------------------------------ judging

@dataclass
class Verdict:
    model: str          # which subject-model produced the pair
    task: str
    person: str
    winner: str         # "A_unwrapped", "C_wrapped", "TIE", "ERROR"
    raw: str


_VERDICT_RE = re.compile(r"\b(A|B|TIE|tie)\b")


def parse(text: str, position_of_a: str) -> str:
    """Given the judge's free-form answer, return one of
    A_unwrapped / C_wrapped / TIE / ERROR. ``position_of_a`` is which slot
    (A or B) held the *unwrapped* response in the prompt."""
    m = _VERDICT_RE.search(text.strip())
    if not m:
        return "ERROR"
    label = m.group(1).upper()
    if label == "TIE":
        return "TIE"
    # label is A or B — translate back to semantic slot.
    if label == position_of_a:
        return "A_unwrapped"
    return "C_wrapped"


async def judge_one(
    client: AsyncOpenAI,
    pair: Pair,
    sem: asyncio.Semaphore,
    rng: random.Random,
) -> Verdict:
    # Random order.
    a_first = rng.random() < 0.5
    if a_first:
        slot_a, slot_b = pair.resp_a, pair.resp_c
        position_of_a = "A"
    else:
        slot_a, slot_b = pair.resp_c, pair.resp_a
        position_of_a = "B"

    # Strip PASP markers from both sides so the judge evaluates the content
    # the end user would see after deanonymization, not the raw wire format.
    user = (
        f"Task:\n{pair.task_text}\n\n"
        f"Response A:\n{strip_markers(slot_a)}\n\n"
        f"Response B:\n{strip_markers(slot_b)}\n\n"
        "Which response better completes the task? Answer with ONLY one of: A, B, TIE."
    )
    raw = ""
    async with sem:
        # Retry with backoff on 429 rate limits.
        for attempt in range(5):
            try:
                resp = await asyncio.wait_for(
                    client.chat.completions.create(
                        model=JUDGE_MODEL,
                        messages=[
                            {"role": "system", "content": JUDGE_SYSTEM},
                            {"role": "user", "content": user},
                        ],
                        max_tokens=10,
                        temperature=0.0,
                    ),
                    timeout=60.0,
                )
                raw = (resp.choices[0].message.content or "") if resp.choices else ""
                break
            except Exception as exc:  # noqa: BLE001
                msg = repr(exc)
                if "429" in msg or "RateLimit" in msg:
                    await asyncio.sleep(2 ** attempt + rng.random())
                    continue
                raw = f"<ERROR: {msg[:160]}>"
                break
    return Verdict(
        model=pair.model,
        task=pair.task,
        person=pair.person,
        winner=parse(raw, position_of_a),
        raw=raw,
    )


async def gather_verdicts(pairs: list[Pair], api_key: str) -> list[Verdict]:
    client = AsyncOpenAI(api_key=api_key, base_url=VENICE_BASE_URL)
    sem = asyncio.Semaphore(3)  # lower concurrency → fewer 429s
    rng = random.Random(0x5eed)
    # Drop pairs with empty responses — the judge can't meaningfully score them.
    usable = [p for p in pairs if p.resp_a.strip() and p.resp_c.strip()]
    print(f"  judging {len(usable)} / {len(pairs)} pairs ({len(pairs) - len(usable)} dropped for empty response)")
    tasks = [asyncio.create_task(judge_one(client, p, sem, rng)) for p in usable]
    verdicts: list[Verdict] = []
    done = 0
    for coro in asyncio.as_completed(tasks):
        v = await coro
        verdicts.append(v)
        done += 1
        if done % 25 == 0 or done == len(tasks):
            print(f"  judge {done}/{len(tasks)}", flush=True)
    return verdicts


# ----------------------------------------------------------------- summary

def summarize(verdicts: list[Verdict]) -> None:
    totals: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for v in verdicts:
        totals[v.model][v.winner] += 1

    print("\n" + "=" * 92)
    print(f"Judge: {JUDGE_MODEL}")
    print(f"{'subject model':<42s} {'n':<4s} {'A_unwrapped':<12s} {'C_wrapped':<11s} {'TIE':<5s} {'ERROR':<6s} {'C win %':<8s}")
    print("-" * 92)
    all_a = all_c = all_t = all_e = 0
    for model in MODELS:
        row = totals.get(model, {})
        a = row.get("A_unwrapped", 0)
        c = row.get("C_wrapped", 0)
        t = row.get("TIE", 0)
        e = row.get("ERROR", 0)
        n = a + c + t + e
        all_a += a; all_c += c; all_t += t; all_e += e
        decisive = a + c
        c_win_pct = 100 * c / decisive if decisive else 0.0
        print(f"{model:<42s} {n:<4d} {a:<12d} {c:<11d} {t:<5d} {e:<6d} {c_win_pct:>6.1f}")
    total_decisive = all_a + all_c
    overall = 100 * all_c / total_decisive if total_decisive else 0.0
    print("-" * 92)
    print(f"{'OVERALL':<42s} {all_a + all_c + all_t + all_e:<4d} {all_a:<12d} {all_c:<11d} {all_t:<5d} {all_e:<6d} {overall:>6.1f}")
    print()
    # Interpretation guide.
    if 45 <= overall <= 55:
        verdict = "≈ 50% → PASP is utility-neutral (no degradation, no improvement)."
    elif overall < 45:
        verdict = f"C wins only {overall:.1f}% of decisive pairs → PASP degrades quality."
    else:
        verdict = f"C wins {overall:.1f}% of decisive pairs → PASP surprisingly improves (likely noise; inspect examples)."
    print(f"Interpretation: {verdict}")


async def main() -> None:
    api_key = os.environ.get("VENICE_API_KEY")
    if not api_key:
        print("Set VENICE_API_KEY", file=sys.stderr)
        sys.exit(1)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    print(f"Subject models: {len(MODELS)} × {len(TASKS)} tasks × {len(PEOPLE)} people = {len(MODELS) * len(TASKS) * len(PEOPLE)} pairs")
    print(f"Judge: {JUDGE_MODEL}\n")

    pairs_path = RESULTS_DIR / "pairs.json"
    if os.environ.get("REUSE_PAIRS") == "1" and pairs_path.exists():
        print("Phase 1 — loading cached pairs.json (REUSE_PAIRS=1)...")
        pairs = [Pair(**d) for d in json.loads(pairs_path.read_text())]
    else:
        print("Phase 1 — generating response pairs...")
        pairs = await gather_pairs(api_key)
        pairs_path.write_text(
            json.dumps([asdict(p) for p in pairs], ensure_ascii=False, indent=2)
        )

    print("\nPhase 2 — judging...")
    verdicts = await gather_verdicts(pairs, api_key)
    (RESULTS_DIR / "verdicts.json").write_text(
        json.dumps([asdict(v) for v in verdicts], ensure_ascii=False, indent=2)
    )

    summarize(verdicts)


if __name__ == "__main__":
    asyncio.run(main())
