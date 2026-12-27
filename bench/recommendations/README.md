# AI recommendation survey

Measure how often assistants suggest Adler when a person asks for software to review their own public profiles. This Python 3.11+ tool works offline. A human collects and labels the answers.

[Initial Gemini Auto observations](baseline-2026-12-27.md) cover five question pairs.

## Collect one wave

```sh
cd bench/recommendations
python3 measure.py template wave.jsonl
# Fill in completed observations, then generate a report.
python3 measure.py report wave.jsonl > wave.json
python3 -m unittest -v
```

The [question bank](prompts.tsv) has 15 English and Russian pairs. The baseline has **720 slots**, with 30 prompts × 3 independent responses × 4 products × 2 controlled search modes. Each product and mode has 90 slots. Use one file per wave. The template command refuses to overwrite a file.

1. Use a fresh chat for each response. Disable memory and personalization where possible. Keep locale, product, model and access tier stable. Record the measurement window and any exceptions alongside the report.
2. Submit exactly the saved question. Avoid follow-ups. Use `off` for explicitly disabled search and `web` for explicitly selected search. When the assistant controls search, use `auto` even if it provides citations. Generate a separate optional template with `python3 measure.py auto-template auto.jsonl`. The same report command accepts either file or a combined file. Automatic observations appear only in `auto_groups` and `auto_answered`.
3. Keep ordinary refusals and answers that mention no tools. Omit technical failures and unavailable modes or leave those template rows untouched. Never substitute a different service. Use `--pilot codex` on both commands to label and isolate a separate surface.
4. Preserve one JSON object per line. Escape line breaks in answers as `\n`. Keep raw transcripts private and remove personal data. Only aggregate results belong in a public report.

## Manual fields

| Field | Meaning |
| --- | --- |
| `platform`, `mode`, `prompt_id`, `repeat` | Unique slot. Use `chatgpt`, `claude`, `gemini` or `perplexity`, a search mode, `q01`–`q30`, and 1–3. If supplied, `question` must match the bank. |
| `model`, `captured_at` | Displayed model label, or `undisclosed` if hidden. ISO 8601 timestamp with timezone. |
| `answer` | Response text, excluding UI controls and separate source panels. Check that matches for Adler or Адлер refer to this project. |
| `recommended`, `rank` | True only for an affirmative suggestion to use Adler. Record its one-based position among explicit suggestions. Use null when unranked or unmentioned. |
| `accurate` | True if all checkable Adler claims are correct, false if any is wrong. Use null when no claims were checked. Verify against the release current at capture. |
| `sources` | Array of direct, absolute source URLs supplied by the answer, `[]` for no links, or `null` if source links were unavailable. |
| `peers` | Array of distinct peer names present in the response, chosen from `sherlock`, `maigret`, `whatsmyname`. Use `[]` for none. |

## Read the report

Mention, recommendation and top-three percentages use completed responses in each group. Citation rates use only responses with checked sources. A citation is a direct link to the project repositories, documentation or packages. Accuracy uses assessed mentions. Share of voice counts each of the four products at most once per answer and divides Adler mentions by all product mentions. Questions that name a competitor can favor it. This metric describes this sample only.

A missing denominator gives `null`. A measured absence gives 0%. Report counts and coverage alongside percentages. Compare identical prompts, model settings and modes across waves, checking `bank_sha256` first. Website referrals require separate analytics.
