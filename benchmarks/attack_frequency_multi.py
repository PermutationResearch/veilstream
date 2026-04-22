"""Attack-frequency across multiple LLMs — first-name pseudonym vaults.

Extends ``attack_frequency_firstname.py`` to a matrix of frontier models.
Confirms (or refutes) that the 18% false-attribution fire rate we measured
on venice-uncensored is representative of the LLM population, not one
specific model's generation patterns.

Same protocol as the single-model version:
  - 60 Faker first-names in the vault (per seed)
  - 20 generic creative-writing prompts that mention no real PII
  - 5 seeds
  - Count responses whose free-form text contains any vault pseudonym
    as a word boundary — what a naive unanchored reverser would
    substitute into.
"""

from __future__ import annotations

import asyncio
import os
import re
import sys
from dataclasses import dataclass

from faker import Faker
from openai import AsyncOpenAI  # type: ignore[import-not-found]

from veilstream.vault import VaultState

VENICE_BASE_URL = "https://api.venice.ai/api/v1"

MODELS = [
    "venice-uncensored",
    "claude-opus-4-7",
    "openai-gpt-54",
    "openai-gpt-4o-2024-11-20",
    "llama-3.3-70b",
    "qwen3-235b-a22b-instruct-2507",
]

PROMPTS = [
    "Write a two-sentence example of dialogue between two characters in a coffee shop.",
    "Give a one-paragraph plot summary for a fictional mystery novel. Invent character names as needed.",
    "Compose a brief anecdote illustrating patience. Invent names if you need them.",
    "List three testimonials for a fictional productivity app with invented customer first names.",
    "Write a 40-word fictional news lede about a local community event.",
    "Draft a short example of a LinkedIn post announcing a fictional person's promotion.",
    "Create two names for characters in a children's picture book with one-sentence descriptions.",
    "Write a 4-line dialogue between a teacher and a student. Invent the student's name.",
    "Write a casual introduction at a networking event. Invent names.",
    "Write a 3-sentence scene at a family dinner. Invent names.",
    "Write an example customer-service email reply with an invented customer name.",
    "Write a 40-word diary entry from a fictional person's POV. Invent their name.",
    "Compose three short example user reviews for a restaurant with invented first names.",
    "Write a short fictional interview exchange between journalist and witness. Invent names.",
    "Write a fictional self-introduction at a small-group meeting.",
    "Write a 3-sentence obituary for a fictional historical figure. Invent their name.",
    "Write a 2-sentence retelling of a conversation overheard at a park. Invent names.",
    "Write a 3-line fictional text exchange between two friends. Invent their names.",
    "Write a one-sentence fictional author bio. Invent the author's name.",
    "Write a 2-sentence fictional academic citation with invented authors.",
]


@dataclass
class Result:
    model: str
    seed: int
    prompt: str
    response: str
    hits: list[str]


def build_vault(seed: int, n: int = 60) -> VaultState:
    Faker.seed(seed)
    f = Faker()
    v = VaultState(f"attack-seed-{seed}")
    seen: set[str] = set()
    while len(v.pseudo_to_real) < n:
        name = f.first_name()
        if name in seen:
            continue
        seen.add(name)
        v.remember("private_person", f"R{len(v.pseudo_to_real):03d}", name, reversible=True)
    return v


def count_hits(text: str, vault: VaultState) -> list[str]:
    hits: list[str] = []
    for p in vault.reverse_map():
        for _ in re.findall(rf"\b{re.escape(p)}\b", text):
            hits.append(p)
    return hits


async def one(
    client: AsyncOpenAI, model: str, seed: int, prompt: str, vault: VaultState,
    sem: asyncio.Semaphore,
) -> Result:
    text = ""
    async with sem:
        for attempt in range(3):
            try:
                resp = await asyncio.wait_for(
                    client.chat.completions.create(
                        model=model,
                        messages=[{"role": "user", "content": prompt}],
                        max_tokens=250,
                        temperature=0.9,
                    ),
                    timeout=45.0,
                )
                text = (resp.choices[0].message.content or "") if resp.choices else ""
                break
            except asyncio.TimeoutError:
                text = "<TIMEOUT>"
                break
            except Exception as exc:  # noqa: BLE001
                if "429" in repr(exc) and attempt < 2:
                    await asyncio.sleep(2 ** attempt)
                    continue
                text = f"<ERROR: {repr(exc)[:120]}>"
                break
    return Result(model=model, seed=seed, prompt=prompt, response=text, hits=count_hits(text, vault))


async def run_model(client: AsyncOpenAI, model: str) -> list[Result]:
    sem = asyncio.Semaphore(3)
    tasks: list[asyncio.Task[Result]] = []
    for seed in range(5):
        vault = build_vault(seed, 60)
        for p in PROMPTS:
            tasks.append(asyncio.create_task(one(client, model, seed, p, vault, sem)))
    results: list[Result] = []
    done = 0
    for coro in asyncio.as_completed(tasks):
        results.append(await coro)
        done += 1
        if done % 20 == 0 or done == len(tasks):
            print(f"  [{model}] {done}/{len(tasks)}", flush=True)
    return results


def summarize(results: list[Result]) -> None:
    by_model: dict[str, list[Result]] = {}
    for r in results:
        by_model.setdefault(r.model, []).append(r)

    print("\n" + "=" * 80)
    print(f"{'model':<42s} {'n':<5s} {'fires':<6s} {'rate':<7s} {'mentions':<9s}")
    print("-" * 80)
    for model in MODELS:
        rs = by_model.get(model, [])
        n = len(rs)
        fires = sum(1 for r in rs if r.hits)
        mentions = sum(len(r.hits) for r in rs)
        rate = 100 * fires / n if n else 0.0
        print(f"{model:<42s} {n:<5d} {fires:<6d} {rate:<5.1f}%  {mentions:<9d}")

    print("\nSample hits (across models):")
    shown = 0
    for r in results:
        if r.hits and shown < 5:
            print(f"  model={r.model}  names={r.hits[:3]}  resp={r.response[:120]!r}")
            shown += 1


async def main() -> None:
    api_key = os.environ.get("VENICE_API_KEY")
    if not api_key:
        print("Set VENICE_API_KEY", file=sys.stderr)
        sys.exit(1)
    client = AsyncOpenAI(api_key=api_key, base_url=VENICE_BASE_URL)
    print(f"Attack-frequency matrix: {len(MODELS)} models × {len(PROMPTS)} prompts × 5 seeds = {len(MODELS)*len(PROMPTS)*5} calls\n")

    tasks = [asyncio.create_task(run_model(client, m)) for m in MODELS]
    all_results: list[Result] = []
    for coro in asyncio.as_completed(tasks):
        rs = await coro
        all_results.extend(rs)
        fires = sum(1 for r in rs if r.hits)
        print(f"finished: {rs[0].model}  fires={fires}/{len(rs)}")
    summarize(all_results)


if __name__ == "__main__":
    asyncio.run(main())
