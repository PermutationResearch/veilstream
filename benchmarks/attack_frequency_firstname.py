"""Attack-frequency variant: first-name-only pseudonyms.

Some deployments prefer short pseudonyms (e.g., just "Alice" instead of
"Alice Smith"). This dramatically increases collision probability because
common first names appear in nearly every piece of creative writing.

Same protocol as ``attack_frequency.py``, vault populated with Faker
first names only. Expected: much higher attack-fire rate.
"""

from __future__ import annotations

import asyncio
import os
import sys
from dataclasses import dataclass

from faker import Faker
from openai import AsyncOpenAI  # type: ignore[import-not-found]

from veilstream.vault import VaultState

VENICE_BASE_URL = "https://api.venice.ai/api/v1"
MODEL = os.environ.get("VENICE_MODEL", "venice-uncensored")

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
class AttackSample:
    prompt: str
    response: str
    first_name_hits: list[str]


def build_vault_first_names(seed: int, n: int = 60) -> VaultState:
    Faker.seed(seed)
    faker = Faker()
    v = VaultState(session_id=f"first-name-attack-{seed}")
    seen: set[str] = set()
    while len(v.pseudo_to_real) < n:
        name = faker.first_name()
        if name in seen:
            continue
        seen.add(name)
        v.remember("private_person", f"RealUser{len(v.pseudo_to_real):03d}", name, reversible=True)
    return v


def count_first_name_hits(text: str, vault: VaultState) -> list[str]:
    import re

    pseudo = list(vault.reverse_map().keys())
    hits: list[str] = []
    for p in pseudo:
        for _ in re.findall(rf"\b{re.escape(p)}\b", text):
            hits.append(p)
    return hits


async def one_call(
    client: AsyncOpenAI, prompt: str, vault: VaultState, sem: asyncio.Semaphore
) -> AttackSample:
    async with sem:
        try:
            resp = await client.chat.completions.create(
                model=MODEL,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=250,
                temperature=0.9,
            )
            text = resp.choices[0].message.content or ""
        except Exception as exc:  # noqa: BLE001
            text = f"<ERROR: {exc!r}>"
    hits = count_first_name_hits(text, vault)
    return AttackSample(prompt=prompt, response=text, first_name_hits=hits)


async def main() -> None:
    api_key = os.environ.get("VENICE_API_KEY")
    if not api_key:
        print("Set VENICE_API_KEY", file=sys.stderr)
        sys.exit(1)
    client = AsyncOpenAI(api_key=api_key, base_url=VENICE_BASE_URL)
    sem = asyncio.Semaphore(6)
    samples: list[AttackSample] = []
    total_fires = 0
    for seed in range(5):
        vault = build_vault_first_names(seed, n=60)
        print(
            f"[seed={seed}  vault={len(vault.reverse_map())} first-names]  "
            f"sample={sorted(list(vault.reverse_map().keys()))[:8]}",
            flush=True,
        )
        tasks = [asyncio.create_task(one_call(client, p, vault, sem)) for p in PROMPTS]
        for coro in asyncio.as_completed(tasks):
            s = await coro
            samples.append(s)
            if s.first_name_hits:
                total_fires += 1
        print(
            f"  seed={seed} done. fires this seed: "
            f"{sum(1 for s in samples[-len(PROMPTS):] if s.first_name_hits)}/{len(PROMPTS)}",
            flush=True,
        )

    total = len(samples)
    total_mentions = sum(len(s.first_name_hits) for s in samples)
    rate = 100 * total_fires / total
    print("\n" + "=" * 76)
    print(f"Model: {MODEL}")
    print(f"Pseudonym type: first-name-only (60 per vault)")
    print(f"Seeds:          5")
    print(f"Responses:      {total}")
    print(f"False-attribution fires:   {total_fires}  ({rate:.1f}%)")
    print(f"Total coincidental mentions: {total_mentions}")
    print("=" * 76)

    shown = 0
    for s in samples:
        if s.first_name_hits and shown < 5:
            print(
                f"  HIT names={s.first_name_hits[:3]}  "
                f"prompt={s.prompt[:60]!r}  resp={s.response[:140]!r}"
            )
            shown += 1


if __name__ == "__main__":
    asyncio.run(main())
