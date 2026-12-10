---
name: paper2deck-evidence
description: Use when turning a provided research paper or research material into an editable, template-compliant academic presentation with page-level evidence, speaker notes, and rendered inspection. Do not use for unsupported presentation copywriting, scientific data illustration, or paper writing.
---

# Evidence-grounded paper to academic deck

## Workflow
1. Read `/input/case.json` and `/input/task.md`; inspect actual source and template files. Preserve every `output_contract` key, exact/maximum slide count, audience, time, language, and starting-deck instruction.
2. Run `python3 /skills/weekly-skill/run.py --case /input/case.json --out /app/output --work /app/work --prepare-only`.
3. A successful prepare-only pass returns `case_status=incomplete` by design; continue to compilation. Read `/app/work/source_index.json`, `/app/work/paper.json`, `/app/output/layout_map.json`, and `/app/output/probe.json`; consult original PDF pages when extraction or figure boundaries are unclear.
4. Rewrite `/app/work/outline.draft.json` as `/app/work/outline.json` following `schema/outline.schema.json`. Organize a contribution-led problem → method → key results → conclusion → limitation narrative, not section-order excerpts.
5. Give every slide one concise claim, at most four short bullets, and nonempty `evidence`. Each item needs the PDF `page`, `kind`, figure/table `id` or `section`, and a `quote` copied verbatim from that page. Include title and limitation slides. Every displayed number must occur in that slide's evidence quotes.
6. For a figure/table slide, set evidence `kind` and `id` exactly and supply a PDF-point `clip: [x0,y0,x1,y1]` from the source-page inventory or after inspecting the original page. Use only original-page crops; never synthesize scientific imagery or redraw unsupported data.
7. Write notes as `{transition, emphasis, qa}`: transition to the next claim, conditions or emphasis, and likely-question evidence. Do not repeat visible slide text. Select an existing template `layout` by name or index when possible.
8. Run `python3 /skills/weekly-skill/run.py --case /input/case.json --out /app/output --work /app/work --outline /app/work/outline.json`.
9. Read `result.json`, `verification.json`, and rendered page images. If any check fails, correct the outline or clip and rerun; never edit status or evidence reports manually. Save honest partial outputs when blocked.

## Validation
- `result.json` contains `case_id` and every output-contract key at its root; parsing and case completion states are separate.
- Each evidence quote occurs verbatim after whitespace normalization on its stated page; each slide has a traceable locator.
- Required narrative roles and the exact/maximum page limit are satisfied; unsupported pages are omitted.
- `deck.pptx` uses the supplied master/layouts, retains editable text and images, and contains non-duplicative notes.
- `deck.pdf` and `page-01.png` onward come from the actual deck renderer; page counts match and previews are nonblank.
- Text overflow, font substitution, image aspect ratio, source locators, and modifications have explicit check records.

## Failure modes
| Symptom | Required action |
|---|---|
| Required input or paper missing | Write `missing_information`; set `case_status=blocked`; do not invent content. |
| Quote or number fails source lookup | Remove or correct that page before delivery. |
| Template or placeholders unavailable | Preserve a partial outline/deck, record the limitation, and do not claim template compliance. |
| Figure boundary or formula uncertain | Inspect the PDF; otherwise omit the image and record uncertainty. |
| Renderer or font unavailable | Use the labeled fallback preview, record substitution/renderer status, and keep the case incomplete. |
| Budget nearly exhausted | Keep the latest valid result and artifacts; do not start an unverified rebuild. |

## Budget
One case per invocation; at most 900 seconds and 64 model requests. The prepare/compile passes share the same source index and incremental outputs.
