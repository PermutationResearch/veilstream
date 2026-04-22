# Benchmarks

Reproducible scripts. Each reads `VENICE_API_KEY` (or falls back to
`OPENAI_API_KEY` for vanilla OpenAI, where applicable).

| Script | Calls | What it measures |
| ------ | ----: | --- |
| [`retention.py`](retention.py) | 270 | Structured-task PASP retention across 6 wrapper formats × 3 anchor lengths × 5 entities × 3 prompts. |
| [`retention_hard.py`](retention_hard.py) | 50 | Free-form-task retention on one LLM, with/without the system-prompt hint (the "0%→100%" ablation). |
| [`retention_multi_model.py`](retention_multi_model.py) | 350 | Parallel free-form retention across 7 Venice models (4 non-reasoning + 3 reasoning). |
| [`retention_frontier.py`](retention_frontier.py) | 700 | **The paper-grade run** — 14 frontier models (Claude, GPT-5.4, Gemini, Grok, Llama, DeepSeek, Qwen, GLM) via Venice. |
| [`attack_frequency.py`](attack_frequency.py) | 100 | How often the false-attribution attack fires under legacy reversers, *full-name* Faker pseudonyms. |
| [`attack_frequency_firstname.py`](attack_frequency_firstname.py) | 100 | Same, *first-name* pseudonyms (18% fire rate empirically). |

Results are summarized in [`../docs/BENCHMARKS.md`](../docs/BENCHMARKS.md).

## Run one

```bash
export VENICE_API_KEY=...
python benchmarks/retention.py        # ~5 min
python benchmarks/retention_hard.py   # ~2 min
python benchmarks/retention_frontier.py  # ~15 min (14 models in parallel)
```
