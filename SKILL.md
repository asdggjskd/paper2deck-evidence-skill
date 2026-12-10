---
name: paper2deck-evidence
description: Use when turning a provided research paper or research material into an editable, template-compliant academic presentation with page-level evidence, speaker notes, and rendered inspection. Do not use for unsupported presentation copywriting, scientific data illustration, or paper writing.
---

# Evidence-grounded paper to academic deck

## Workflow
1. Read `/input/case.json` and `/input/task.md`; inspect actual source and template files. Preserve every `output_contract` key, exact/maximum slide count, audience, time, language, and starting-deck instruction.
2. Run `python3 /skills/weekly-skill/run.py --case /input/case.json --out /app/output --work /app/work --prepare-only`.
3. Read `/app/work/paper.json`, `/app/work/outline.draft.json`, `/app/output/layout_map.json`, and `/app/output/probe.json`; query only the needed pages in `source_index.json` instead of loading the full paper twice. A prepare result with `case_status=incomplete` is normal: continue to compilation.
4. Rewrite the draft as `/app/work/outline.json` following `/skills/weekly-skill/schema/outline.schema.json`. Organize a contribution-led problem → method → key results → conclusion narrative, not section-order excerpts. Use a separate `title` role; add `limitation` only when the paper supports it.
5. Give every slide one concise claim, at most four short bullets, and nonempty `evidence`. Each item needs PDF `page`, `kind`, figure/table `id` or `section`, and a verbatim `quote`. Every displayed signed/decimal number and its unit must occur in that slide's evidence quotes; unit conflicts are rejected. Over-limit bullets are trimmed to four with an audit record.
6. For a figure/table, set `kind`/`id` exactly and supply `clip: [x0,y0,x1,y1]` in PDF points from the upper-left origin; `page_rect` gives page bounds. Treat automatic clips as candidates and inspect the original page and crop. Ambiguous caption locations require an explicit clip. Never synthesize scientific imagery.
7. Write notes as `{transition, emphasis, qa}` without repeating visible text. Select an existing template `layout` by name or index when possible; honor `slide_budget`, including preserved starting slides.
8. Run `python3 /skills/weekly-skill/run.py --case /input/case.json --out /app/output --work /app/work --outline /app/work/outline.json`.
9. Read `result.json`, `verification.json`, and rendered pages. Make at most two targeted repair passes for failed checks; do not reread the whole paper or rebuild without a diagnosed cause. Never edit status/evidence reports manually; save honest partial outputs when blocked.

## Validation
- `result.json` contains `case_id` and every output-contract key at its root; parsing and case completion states are separate.
- Each evidence quote occurs verbatim after whitespace normalization on its stated page; each slide has a traceable locator.
- Minor transcription differences may be repaired only to a unique high-similarity sentence on the cited page; original wording, replacement and similarity remain in the change record. Unrelated or ambiguous quotes are rejected.
- Required narrative roles and the exact/maximum total page limit are satisfied, including preserved starting slides; unsupported pages are omitted and logged.
- `deck.pptx` uses the supplied master/layouts, retains editable text and images, and contains non-duplicative notes.
- `deck.pdf` and `page-01.png` onward come from the actual deck renderer; page counts match and previews are nonblank.
- Text overflow, font substitution, image aspect ratio, source locators, and modifications have explicit check records.

## Failure modes
| Symptom | Required action |
|---|---|
| Required input or paper missing | Write `missing_information`; set `case_status=blocked`; do not invent content. |
| Quote, number, or unit fails source lookup | Correct the claim and its verbatim evidence, or remove that page before delivery. |
| Template or placeholders unavailable | Preserve a partial outline/deck, record the limitation, and do not claim template compliance. |
| Figure boundary or formula uncertain | Inspect the PDF; otherwise omit the image and record uncertainty. |
| Renderer or font unavailable | Use the labeled fallback preview, record substitution/renderer status, and keep the case incomplete. |
| Budget nearly exhausted | Keep the latest valid result and artifacts; do not start an unverified rebuild. |

## Budget
One case per invocation; at most 900 seconds and 64 model requests. The prepare/compile passes share the same source index and incremental outputs.
