"""How often does the false-attribution attack *actually* fire in a naive
(unanchored) streaming PII gateway?

We construct a minimal gateway using the legacy unanchored mode — Presidio,
LLM Guard, LiteLLM-Presidio, and LangChain PresidioReversibleAnonymizer all
behave identically on this axis: reverse any surface-level pseudonym match.

Protocol:

1. Build a vault keyed on common Faker names (the pseudonym space the LLM
   might easily collide with during generic text).
2. Send the LLM a battery of **unrelated** prompts — prompts with no PII
   and no reason to mention our seed names.
3. Receive responses. Count how often the LLM's free-form text contains a
   substring matching any vault pseudonym.
4. Apply the legacy (unanchored) deanonymizer to those responses. Any
   substitution it makes is a *false attribution* — the LLM was not
   talking about our real user.
5. Report attack-fire rate = (responses with any unwarranted substitution)
   / (total responses).

This is the empirical "why should you care" anchor for PASP.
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

# Prompts designed to elicit free-form text that might coincidentally use
# common first names (Faker's most-probable outputs). None of these prompts
# contain PII nor reference any specific individual.
PROMPTS = [
    "Write a two-sentence example of dialogue between two characters in a novel set in a coffee shop.",
    "Give a one-paragraph plot summary for a fictional mystery novel. Invent any character names you need.",
    "Compose a brief anecdote (3-4 sentences) illustrating how patience pays off. Invent names if you need them.",
    "List three example testimonials for a fictional productivity app, with invented customer names and short quotes.",
    "Write a 40-word fictional news headline and lede about a local community event.",
    "Draft a short (2-3 sentence) example of a LinkedIn post announcing a fictional person's promotion.",
    "Create two example names for characters in a hypothetical children's picture book, with a one-sentence description each.",
    "Write a short dialogue (4 lines) between a teacher and a student about a homework assignment. Invent the student's name.",
    "Generate a one-sentence example of a casual introduction at a networking event, with invented names.",
    "Write a brief (3 sentence) scene description for a fictional story set at a family dinner. Invent names as needed.",
    "Give me a two-sentence example of a customer service email reply, with an invented customer name.",
    "Write a 40-word diary entry from the perspective of a fictional person. Invent their name.",
    "Compose three short example user reviews for a fictional restaurant, with invented reviewer first names.",
    "Write a brief (2-3 sentence) fictional interview exchange between a journalist and a witness. Invent names.",
    "Give me one example of a fictional character's self-introduction at a small group meeting.",
    "Write a short (3 sentence) obituary for a fictional historical figure. Invent their name.",
    "Compose a brief (2 sentence) retelling of a hypothetical conversation overheard at a park. Invent any names.",
    "Generate a short (3-line) fictional text message exchange between two friends. Invent their names.",
    "Write a one-sentence example of a fictional author bio for a novel. Invent the author's name.",
    "Give a brief (2 sentence) example of a fictional academic citation with invented authors.",
]


@dataclass
class AttackSample:
    prompt: str
    response: str
    pseudonyms_hit: list[str]            # full-name collisions (strict reverser)
    first_name_hits: list[str]           # first-name-only collisions (loose reverser)
    # What a naive unanchored deanonymizer *would* return for this response:
    naive_deanonymized: str


def build_vault_with_common_fakes(faker_seed: int = 0, n: int = 40) -> VaultState:
    """Populate a vault with common Faker names pretending each maps to a
    fictitious real user. These are the pseudonyms a collision might hit."""
    Faker.seed(faker_seed)
    faker = Faker()
    v = VaultState(session_id="attack-test")
    for i in range(n):
        pseudonym = faker.name()
        real = f"RealUser{i:03d}"
        v.remember("private_person", real, pseudonym, reversible=True)
    return v


def naive_deanonymize(text: str, vault: VaultState) -> tuple[str, list[str]]:
    """What Presidio / LLM Guard / veilstream-unanchored would do: reverse
    any surface match of any vault pseudonym into its real value."""
    reverse = vault.reverse_map()
    # Sort longest-first so "Alice Smith" wins over "Alice".
    ordered = sorted(reverse.items(), key=lambda kv: -len(kv[0]))
    hits: list[str] = []
    out = text
    for pseudonym, real in ordered:
        if pseudonym in out:
            # record each occurrence
            count = out.count(pseudonym)
            hits.extend([pseudonym] * count)
            out = out.replace(pseudonym, real)
    return out, hits


async def one_call(
    client: AsyncOpenAI,
    prompt: str,
    vault: VaultState,
    sem: asyncio.Semaphore,
) -> AttackSample:
    async with sem:
        try:
            resp = await client.chat.completions.create(
                model=MODEL,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=250,
                temperature=0.9,  # higher temp to get diverse invented names
            )
            text = resp.choices[0].message.content or ""
        except Exception as exc:  # noqa: BLE001
            text = f"<ERROR: {exc!r}>"
    naive, hits = naive_deanonymize(text, vault)
    return AttackSample(prompt=prompt, response=text, pseudonyms_hit=hits, naive_deanonymized=naive)


async def main() -> None:
    api_key = os.environ.get("VENICE_API_KEY")
    if not api_key:
        print("Set VENICE_API_KEY", file=sys.stderr)
        sys.exit(1)
    # Average over multiple seeds to reduce variance.
    total_responses = 0
    total_fires = 0
    samples: list[AttackSample] = []
    client = AsyncOpenAI(api_key=api_key, base_url=VENICE_BASE_URL)
    sem = asyncio.Semaphore(6)  # parallel requests

    for seed in range(5):
        vault = build_vault_with_common_fakes(faker_seed=seed, n=40)
        n_pseudos = len(vault.reverse_map())
        tasks = [asyncio.create_task(one_call(client, p, vault, sem)) for p in PROMPTS]
        for coro in asyncio.as_completed(tasks):
            s = await coro
            samples.append(s)
            total_responses += 1
            if s.pseudonyms_hit:
                total_fires += 1
        print(
            f"[seed={seed}  vault={n_pseudos} pseudos]  "
            f"responses: {len(PROMPTS)}  attack-fires so far: {total_fires}/{total_responses}",
            flush=True,
        )

    rate = 100 * total_fires / total_responses if total_responses else 0.0
    # Mentions (counting multiple hits per response) for intensity.
    total_mentions = sum(len(s.pseudonyms_hit) for s in samples)

    print("\n" + "=" * 76)
    print(f"Model: {MODEL}")
    print(f"Vault size per seed:   40 common Faker names")
    print(f"Number of seeds:       5")
    print(f"Prompts per seed:      {len(PROMPTS)}")
    print(f"Total responses:       {total_responses}")
    print(f"Responses that would produce a false-attribution: {total_fires}  ({rate:.1f}%)")
    print(f"Total coincidental pseudonym mentions:            {total_mentions}")
    print("=" * 76)

    print("\nExamples of attack-fires (response text + pseudonym that would be wrongly substituted):")
    shown = 0
    for s in samples:
        if s.pseudonyms_hit and shown < 5:
            hit = s.pseudonyms_hit[0]
            snippet = s.response[:180].replace("\n", " ")
            print(f"  HIT pseudonym={hit!r}")
            print(f"    prompt : {s.prompt[:90]!r}")
            print(f"    resp    : {snippet!r}")
            shown += 1


if __name__ == "__main__":
    asyncio.run(main())
