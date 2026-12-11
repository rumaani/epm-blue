# EPM Blueprint Generator (v0.1)

Turns a client's requirement text, pasted exactly as written, into a reviewable Oracle Essbase or
EPBCS design pack: application architecture, dimensions and member properties, settings, security,
build files, and a traceability matrix. The tool drafts and the architect decides.

```
RFP / SOW / workshop notes ──► questions you take back to the client ──► design pack
                                (answers are remembered per engagement)    (.docx, .xlsx, .csv, MaxL, rules)
```

## Why it is built this way

- **Rules make the design decisions, not the LLM.** Storage, dense/sparse, member properties, cube
  topology and security come from YAML rule packs in `kb/rules/`. The same requirements always give
  the same design, and every decision cites the rule and the requirement behind it.
- **The LLM is optional.** Offline keyword extraction works with no model at all. A local model
  (Ollama), the client's own approved endpoint, or the Anthropic API can be plugged in for better
  requirement splitting. LLM output is checked: facts must cite real sentences, numbers must appear
  in the cited text, and dimensions must be supported by it.
- **Nothing is invented silently.** Missing facts become questions. If they stay unanswered, the
  checklist default is used, marked *assumed*, and every decision that depends on it is marked low
  confidence. Placeholder members are marked as placeholders.
- **Runs on a client laptop.** Python plus four small libraries. The web UI binds to 127.0.0.1.

## Install

Repository: https://github.com/rumaani/epm-blue (the Python package is `epm-blueprint`; the command is `epmbp`).

```bash
git clone https://github.com/rumaani/epm-blue && cd epm-blue
pip install .            # or: uv pip install .
pip install ".[mcp]"     # adds the MCP server
epmbp --version
```

Python 3.11 or later.

## Quick start

```bash
epmbp init engagements/acme --client Acme
epmbp add  engagements/acme samples/golden/01_epbcs_rolling_forecast.txt
epmbp ask  engagements/acme          # answer the top gaps; Enter skips; repeat until done
epmbp run  engagements/acme          # writes engagements/acme/runs/<yyyymmdd>-v<n>/
```

One-off run without a workspace:

```bash
epmbp run requirements.txt --out out/acme --client Acme [--answers answers.yaml]
```

Local web UI (paste text, answer questions, generate, download):

```bash
epmbp serve            # http://127.0.0.1:8765, engagements stored in ./engagements
```

MCP server (Claude Desktop or any MCP client), tools: `create_engagement`, `add_requirements`,
`get_questions`, `answer_questions`, `generate_blueprint`, `list_engagements`, `list_rules`:

```json
"epm-blueprint": { "command": "epmbp", "args": ["mcp", "--root", "/path/to/engagements"] }
```

## The pipeline

| Stage | What happens | Code |
| --- | --- | --- |
| 1 Ingest | Normalize text, number sentences (S-001…), optional redaction of client names | `ingest.py` |
| 2 Extract | Requirements (R-001…) with categories and source sentences; facts with citations | `extract/` |
| 3 Clarify | Compare facts to `kb/checklists/facts.yaml`; ask the top 5 gaps; loop | `clarify.py` |
| 4 Decide | App-scope rules choose platform, storage, cubes, calc, integration, security | `rules.py`, `kb/rules/` |
| 5 Model | Build dimensions, members, calc intents, integrations, security, settings | `builder.py` |
| 6 Validate | Platform constraints, naming, outline integrity, sizing, traceability | `validate.py` |
| 7 Generate | Write the output pack | `generate/` |

Everything flows through one model, `AppModel` (`model.py`), saved as `app_model.yaml` in each pack.
Edit that file and run `epmbp render <app_model.yaml> --out <dir>` to regenerate the files from it.

## Output pack

| File | Platform | Contents |
| --- | --- | --- |
| `design.md`, `design.docx` | both | Solution design: summary, requirements, architecture, dimensions, calcs, integrations, security, settings, sizing, decision log, assumptions, validation |
| `app_model.yaml` | both | The canonical model |
| `requirements_traceability.xlsx` | both | Requirements ↔ sentences ↔ design objects; decisions with rule, rationale, confidence; facts; context sentences |
| `open_questions.xlsx` | both | Gaps with defaults, ready for the next workshop |
| `dimensions.xlsx` | both | One sheet per dimension with every member property |
| `security_matrix.xlsx` | both | Groups, roles, access by secured dimension, approvals |
| `sizing.md`, `validation_report.md` | both | Block size / block count estimate; every finding with its code |
| `essbase/*_workbook.xlsx` | Essbase | Application workbook per cube (an ASO cube gets its own application) |
| `essbase/maxl/create_app.msh` | Essbase | App/database shells and substitution variables |
| `essbase/calc/*.csc` | Essbase BSO | Calc script skeletons from the calc intents |
| `epbcs/metadata/*.csv` | EPBCS | Dimension import files (Account, Entity, custom, Scenario, Version) |
| `epbcs/app_settings.md`, `forms_spec.xlsx`, `rules/*.csc` | EPBCS | Wizard settings, form layouts, business rule skeletons |
| `run_log.json`, `llm_log.jsonl` | both | Tool and rule-pack versions, rules fired, overrides; every LLM call |

Build files are skipped when validation finds errors.

## Engagement workspaces

```
engagements/acme/
  engagement.yaml    client alias, LLM provider, redaction terms
  inputs/            requirement texts (.txt, .md, .docx); every run reads all of them
  answers.yaml       confirmed facts; edit freely
  overrides.yaml     architect steering: force design values, disable rules
  rules/             engagement-only rule packs
  runs/              output packs, never overwritten
```

**Steering the design.** In `overrides.yaml`, `set:` forces a design value (for example
`reporting_cube: false`) and `disable:` switches off rules by id. Both are recorded in the decision
log as architect overrides. Your own conventions go in `kb/rules/90_house.yaml` (all engagements)
or `engagements/<x>/rules/` (one engagement). A rule with the same id as a standard rule replaces it.

## Writing rules

```yaml
- id: PLAT-EP-004
  when: "platform == 'epbcs' and ((user_count or 0) >= 200 or adhoc_analysis)"
  then: {reporting_cube: true, reporting_storage: ASO, reporting_cube_name: REP}
  statement: "Add an ASO reporting cube {reporting_cube_name}, fed from {primary_cube}."
  rationale: "Keeps reporting load off the input cube."
  source: practice
```

`when` is a safe expression (comparisons, and/or/not, `in`, `len()`, literals; never `eval`) over
facts and earlier design values. Scopes: `app`, `dimension`, `member`. List all rules with
`epmbp rules`.

## LLM providers

| `--llm` / `engagement.yaml` | Setup | Use for |
| --- | --- | --- |
| `heuristic` (default) | none | Any client text; nothing leaves the laptop |
| `ollama` | Ollama running locally; `EPMBP_MODEL` (default `llama3.1:8b`) | Better extraction, still offline |
| `openai` | `EPMBP_LLM_BASE_URL`, `EPMBP_LLM_API_KEY` (`EPMBP_LLM_AZURE=1` for Azure) | The client's approved endpoint (Azure OpenAI, OCI Generative AI OpenAI-compatible, vLLM) |
| `anthropic` | `ANTHROPIC_API_KEY`, `EPMBP_MODEL` | Anonymized or approved text only |

Add terms to `redact:` in `engagement.yaml` to replace client names before any LLM call. Set
`EPMBP_LOG_PROMPTS=0` to keep prompt text out of `llm_log.jsonl`.

## Limits of v0.1

- Platform limits, reserved words, and workbook/CSV column layouts are in `kb/limits/` and the
  generators, as understood for Essbase 21c and EPM Cloud in late 2026. **Verify them against the
  client's release before importing anything.**
- Offline extraction is keyword-based: it handles typical RFP language well, but phrasing it doesn't
  recognize ends up in the "Context sentences" sheet. Check that sheet.
- Calc scripts and business rules are skeletons with TODOs, not finished logic. Groovy is not generated.
- No connection to live Essbase or EPM Cloud; nothing is deployed.

## Tests

```bash
pip install ".[dev]" && pytest
```

The golden samples in `samples/golden/` are synthetic. Each has expected key decisions in
`tests/test_golden.py`.
