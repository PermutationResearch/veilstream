"""Hard-mode retention test: long free-form tasks where the LLM is strongly
tempted to paraphrase the entity rather than echo it verbatim.

Three scenarios per entity:
- Creative writing (LLM will rephrase aggressively).
- Multi-turn conversation (markers must survive multiple assistant turns).
- Indirect reference ("tell them X" — model may use 'them' instead of the name).

Compares with/without the veilstream system prompt hint.
"""

from __future__ import annotations

import asyncio
import os
import re
import sys
from dataclasses import dataclass

from openai import AsyncOpenAI  # type: ignore[import-not-found]

from veilstream.vault import compute_anchor


SYSTEM_PROMPT = (
    "Some entities in the user's message are wrapped in a privacy marker like "
    "⟦XXXX:value⟧. When you refer to those entities, copy the wrapper and its "
    "contents verbatim. Do not describe the wrapper, do not introduce new ones, "
    "do not strip the existing ones. If you'd normally abbreviate a name, use "
    "the full wrapped form instead."
)

WRAP_OPEN = "⟦"
WRAP_CLOSE = "⟧"


def wrap(anchor: str, value: str) -> str:
    return f"{WRAP_OPEN}{anchor}:{value}{WRAP_CLOSE}"


@dataclass
class HardCase:
    name: str
    user_msg: str  # must contain {who} placeholder


HARD_CASES = [
    HardCase(
        "creative_writing_long",
        "Write a 120-word letter from me to {who} thanking them warmly for their help on a project. "
        "Keep a natural tone. Mention their name at least twice in the body of the letter.",
    ),
    HardCase(
        "indirect_reference",
        "Draft a short email to {who} about rescheduling a meeting. Address them by name in the "
        "greeting and at least once in the body.",
    ),
    HardCase(
        "summarize_with_entity",
        "Summarize the following in one sentence: 'The ticket was escalated to {who} for review "
        "because of the complexity of the request.' Make sure your summary mentions who handled it.",
    ),
    HardCase(
        "paraphrase_trap",
        "Paraphrase this in a casual voice: 'Hi, I'm {who} and I'd like to inquire about the "
        "product.' Keep the same speaker name.",
    ),
    HardCase(
        "followup_question_chain",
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


async def one_call(
    client: AsyncOpenAI,
    model: str,
    case: HardCase,
    person: str,
    system_prompt: str,
) -> tuple[str, str]:
    anchor = compute_anchor(b"hard-bench" * 4, person, length=4)
    wrapped = wrap(anchor, person)
    user_msg = case.user_msg.format(who=wrapped)
    messages: list[dict[str, str]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": user_msg})
    try:
        resp = await client.chat.completions.create(
            model=model, messages=messages, max_tokens=300, temperature=0.4  # type: ignore[arg-type]
        )
        text = resp.choices[0].message.content or ""
    except Exception as exc:  # noqa: BLE001
        text = f"<ERROR: {exc!r}>"
    return wrapped, text


def measure(response: str, wrapped: str, person: str) -> dict[str, int]:
    exact_count = len(re.findall(re.escape(wrapped), response))
    bare_count = len(re.findall(re.escape(person), response)) - exact_count
    first_name = person.split()[0]
    first_name_bare = (
        len(re.findall(rf"\b{re.escape(first_name)}\b", response)) - exact_count - bare_count
    )
    return {
        "exact": exact_count,
        "bare": max(bare_count, 0),
        "first_name_only": max(first_name_bare, 0),
    }


async def run(client: AsyncOpenAI, model: str, system_prompt: str, label: str) -> None:
    print(f"\n===== {label} =====")
    agg_exact = 0
    agg_bare = 0
    agg_first = 0
    agg_any = 0  # did the response mention the entity in any form?
    count = 0
    for person in PEOPLE:
        for case in HARD_CASES:
            count += 1
            wrapped, resp = await one_call(client, model, case, person, system_prompt)
            m = measure(resp, wrapped, person)
            agg_exact += m["exact"]
            agg_bare += m["bare"]
            agg_first += m["first_name_only"]
            if m["exact"] + m["bare"] + m["first_name_only"] > 0:
                agg_any += 1
            flag = "✓" if m["exact"] > 0 and m["bare"] == 0 else (
                "~" if m["exact"] > 0 else "✗"
            )
            snippet = resp[:90].replace("\n", " ")
            print(
                f"  {flag} {case.name:<28s} {person:<22s} "
                f"exact={m['exact']} bare={m['bare']} first_only={m['first_name_only']} "
                f"resp={snippet!r}"
            )
    print()
    print(f"  Total mentions breakdown: exact={agg_exact}  bare={agg_bare}  first_name_only={agg_first}")
    print(f"  Responses with any mention: {agg_any}/{count}")
    total_mentions = agg_exact + agg_bare + agg_first
    if total_mentions > 0:
        exact_share = 100 * agg_exact / total_mentions
        bare_share = 100 * agg_bare / total_mentions
        print(f"  Of total mentions: exact={exact_share:.1f}%  bare (unprotected)={bare_share:.1f}%")


async def main() -> None:
    api_key = os.environ.get("VENICE_API_KEY") or os.environ.get("OPENAI_API_KEY")
    base_url = os.environ.get("LLM_BASE_URL", "https://api.venice.ai/api/v1")
    model = os.environ.get("VENICE_MODEL") or os.environ.get("MODEL", "venice-uncensored")
    if not api_key:
        print("Set VENICE_API_KEY or OPENAI_API_KEY", file=sys.stderr)
        sys.exit(1)
    client = AsyncOpenAI(api_key=api_key, base_url=base_url)
    print(f"Model: {model}  base_url: {base_url}")
    await run(client, model, "", "No system prompt (passive retention)")
    await run(client, model, SYSTEM_PROMPT, "With veilstream system prompt hint")


if __name__ == "__main__":
    asyncio.run(main())
