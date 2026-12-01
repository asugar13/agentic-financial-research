# Agentic Financial Research

A financial research prototype combining local LLM orchestration with reproducible
price analysis. The LLM selects tools, LangGraph controls execution and limits,
and Pydantic defines and validates requests, state, and reports. Yahoo Finance
supplies prices; FRED supplies macro data.

**Local Ollama and real data are the defaults.** Provide a question, symbols, and
dates; Yahoo supplies prices and FRED supplies macro data when requested. Use
`--mode demo` for the offline synthetic example. Exa supplies web news and company announcements when configured.

## Open the React UI locally

From the repository root, build the browser app and start the Python API:

```sh
.venv/bin/python -m pip install -e '.[web,news,bedrock]'
npm ci --prefix frontend
npm run build --prefix frontend
.venv/bin/python -m uvicorn financial_research.web:app --port 8000
```

Open <http://127.0.0.1:8000>. Choose **Try the offline demo**, then **Run research** for
a synthetic brief. Click an evidence ID in the findings to open its source.
For a live brief, choose a starter and an available model provider. Local Ollama
requires a running model; Bedrock uses the Python server's AWS credentials.

The UI accepts one run at a time. The browser polls the saved snapshots in
`runs/react/<run-id>/`. Refreshing a run URL reopens its findings and sources.
An API restart interrupts active work; completed runs remain readable.
To revisit a completed Ollama, Bedrock, or demo run saved by the CLI
under `runs/<uuid>/`, open `http://127.0.0.1:8000/?run=<uuid>`.

The UI and CLI call
[run_saved_research()](https://github.com/asugar13/agentic-financial-research/blob/b9173d969fd2ddcca11047d27b578b99cb34ac88/src/financial_research/runner.py#L15)
in `runner.py` to execute the graph and save its artifacts. Failed runs keep their
diagnostics and partial evidence.

Choose **Amazon Bedrock** to use a hosted model while the API runs locally.
Install the `bedrock` extra and configure AWS credentials as described below.
The [AWS deployment guide](deployment/README.md) serves this same UI over HTTPS
with a shared login and server-side Bedrock access. Review its cost estimate before launching.

For frontend development, keep the API running and use
`npm run dev --prefix frontend` in another terminal. Open the Vite URL it prints.
Vite forwards `/api` requests to port 8000.

The Portfolio tab marks close-to-close moves of at least **5%** with hollow
diamonds. Adjust **Daily move threshold (%)** to include smaller or larger gains
and losses; it updates the stock and portfolio charts using the loaded prices,
without making Exa requests. Colored circles still mark news events. Hover or
focus a diamond to see what happened. **Explain with Exa** also investigates every
flagged move: one Exa search per move (the largest 30 at most), limited to news
published from the previous close to the day after the move, returning a short
summary and up to four cited news items. Stock moves search company news by name;
portfolio moves search market-wide news. The hint shows the number of searches and
the estimated cost before you click. Hover a diamond for the summary; click it to
open the full brief in Event radar. Briefs are cached for 12 hours per move and
search settings, and "nothing relevant found" is shown apart from a failed search.
Click any day on a stock chart for **Ask about this day**, which opens Ask with the
question filled in; nothing is searched until you submit it.
Run their calculation tests with `npm test --prefix frontend` on Node.js 22 or newer.

### News alerts

The **Alerts** tab emails you when Exa finds material news about a stock you
hold. Each check runs one Exa search per holding over the last two days of news;
Exa rates every story's materiality in the same structured response, and a fixed
rule picks what to send: high materiality, solid sources, not emailed before, at
most two stories per holding. The page lists every story with the reason it was
sent or skipped, and shows each email as a preview. **Check now** runs a check on
demand (about $0.007 per holding).

Recipients (up to five) are added on the Alerts page; each gets their own copy.
The server is configured in the environment or `.env`:

- `ALERTS_INTERVAL_MINUTES=60` checks automatically while alerts are on.
- `ALERT_DELIVERY=ses` and `ALERT_FROM` (a verified SES sender) send through
  Amazon SES in the project's Region; without them, emails are only saved as
  previews. While SES is in its sandbox, every recipient must be verified too.
- `APP_URL` is the address the email's **Ask about this** buttons link to.

## Run the offline demonstration

The project environment has already been installed in `.venv` in this workspace:

```sh
.venv/bin/financial-research --mode demo
```

The demo question is “Why has silver outperformed gold recently?” Explicit
`demo` mode replays scripted model decisions over synthetic data for
2025-01-02 to 2025-03-31. It needs no credentials and supports
only this question, so it cannot silently apply the canned answer to an unrelated question.

Each run prints its decisions and creates a fresh `runs/<run-id>/` directory:

- `report.md`: findings, limitations, and collected sources.
- `state.json`: plan, actions, tool results, evidence, short decision rationales,
  stop reason, and final report. Draft and critique fields are populated with `--review`.
- `run.json`: run status, model, source-code hash, Git revision, dependency versions,
  stage timings, tool-failure counts, and any terminal error.

When the model requests quantitative analysis, its results become evidence in
`state.json` and can be cited in `report.md`. Research does not run calculations
automatically or create a separate quant report.

The CLI saves the initial state and updates it after each graph stage. A failed
run retains its last state and records the failed stage in `run.json`. If review
fails, any completed draft and critique are retained without publishing a report.
These snapshots support inspection; they do not implement checkpoint/resume.
Invalid CLI arguments fail before creating a run. An interrupted process may leave
status `running` if it was killed before it could finalize its diagnostics.

The normal demo makes three tool calls, collects five evidence items, and stops
because the scripted model selects `finish_research`.

Compare a run that stops earlier:

```sh
.venv/bin/financial-research --mode demo --max-tool-calls 1
```

Only price evidence is collected. The stop reason becomes `tool_budget_exhausted`,
and the report acknowledges incomplete research. The bound counts attempted data
tool calls, including failed and repeated calls. It does not count LLM requests or tokens.

## How the loop works

```mermaid
flowchart TD
    START --> plan
    plan --> decide
    decide -->|typed data-tool request| execute
    execute -->|normalized result and evidence| decide
    decide -->|finish or call budget reached| report["report: write → optional review → validate"]
    report --> END
```

The graph owns routing, tool execution, evidence IDs, and the call budget. The model
owns the research plan, next-action selection, and report content. Each decision
receives the updated state, so it can respond to the last tool result.

Inside the `report` node, the model writes a report and Python validates its
citation IDs. **Review is disabled by default.** Add `--review` to enable a draft,
critique against the collected evidence, and at most one revision when the critique
lists corrections. The existing Python citation check also adds a correction for
invented IDs, even if the model reviewer misses them. There are no additional
tool calls or review loops, and final citation IDs must pass validation before
the report is saved. Inspect `draft_report`, `critique.issues`, and `report` in
`state.json` to compare the stages. Enabling review adds one model review request
and, when needed, one revision request; these do not consume the data-tool budget.
The scripted demo returns an empty critique without an LLM call when review is enabled.

`DemoModel` is intentionally scripted; it teaches graph execution, not autonomous
research. In `ollama`, `bedrock`, and `llm` modes, the same graph uses native model function calls to choose
the next tool, its arguments, or an early stop. Fixture mode offers
`get_market_prices`, `get_macro_series`, `search_news`, and `finish_research`.
Real-data mode offers `get_market_prices`, `get_macro_series`, `search_news`, `analyze_prices`,
and `finish_research`.
It excludes fixture news and never falls back to synthetic observations.

## Read the code in this order

1. [`state.py`](src/financial_research/state.py): the research snapshot shared by nodes.
2. [`workflow.py`](src/financial_research/workflow.py): four nodes, conditional routing,
   and the bounded `write_reviewed_report()` sequence inside the report node.
3. [`models.py`](src/financial_research/models.py): typed actions, results, evidence, and report contracts.
4. [`tools.py`](src/financial_research/tools.py): dispatch to price, macro, and quant tools, plus fixture implementations.
5. [`research_model.py`](src/financial_research/research_model.py): the model interface and scripted demo.
6. [`diagnostics.py`](src/financial_research/diagnostics.py): state snapshots and run timings.
7. [`quant.py`](src/financial_research/quant.py): price calculations, citable analysis results, and offline replay.

## Reproducible quantitative analysis

Ask a question that needs statistics beyond the existing price-change summary:

```sh
.venv/bin/python -m financial_research \
  "Compare AAPL and MSFT return volatility and rolling return correlations during 2024." \
  --symbols AAPL MSFT --start-date 2024-01-01 --end-date 2024-12-31
```

The model can fetch prices, then call `analyze_prices` with their collected
evidence IDs (for example `E001` and `E002`) and a trailing window, defaulting to
20 matched returns. Python reads the full stored histories and returns a new
evidence item containing computed statistics, source IDs, settings, an input hash,
and limitations. The next decision and report writer receive those statistics.
The call uses the existing `execute` node and consumes one tool call from the
same budget as price and macro requests. No extra graph node is needed.

One selected history gives per-asset statistics; correlations require at least
two. Invalid IDs or unusable histories return a tool error without evidence.
Analysis runs only when selected: a simple price-change question may need only
the existing price summary. Model selection is guided by instructions and can
still miss a needed calculation.

Full calculated returns and rolling correlations stay in `state.json`. Model
context keeps per-asset statistics, full-sample correlations, and the first/latest
rolling windows, while omitting the long arrays.

The standalone CLI is a secondary utility for replaying saved prices with
different settings, without Ollama or network access:

```sh
.venv/bin/python -m financial_research.quant runs/<run-id>/state.json
```

Each replay writes `quant.json` and `quant.md` in a fresh directory under
`runs/quant/`. Identical saved evidence and parameters produce identical
`quant.json` contents. The file records
an input hash, method version, settings, source IDs, per-interval returns, and
every trailing correlation window. `--window` defaults to 20 matched returns;
`--periods-per-year` defaults to 252 and controls volatility annualization. The
agent tool uses 252; its annualization assumption is included in the evidence.

Calculates close-price returns, annualized volatility (252 trading sessions by
default), and full-period and rolling return correlations. Correlations use
matching return intervals; missing prices are not filled.

Returns exclude dividends. Missing sessions make volatility annualization
approximate. Undefined or insufficient-data results are reported as `null`.
Correlation does not establish causation; this is historical analysis, not a
strategy backtest.

## Use Amazon Bedrock

Install the optional Bedrock dependencies in the same `.venv` used to run the UI or CLI:

```sh
.venv/bin/python -m pip install -c requirements.lock -e '.[web,bedrock]'
export AWS_PROFILE=financial-research
export AWS_REGION=eu-north-1
aws login --profile financial-research --region eu-north-1
```

Use an AWS profile with access to the selected model. The Python AWS SDK uses
that profile's cached login credentials. One valid login can serve multiple
research runs; renew it with `aws login` when it expires. Credentials are not
entered in the UI or saved in run files.

The default model is Qwen3-32B (`qwen.qwen3-32b-v1:0`).

```sh
.venv/bin/python -m financial_research \
  "How did AAPL closing prices change during 2025?" \
  --mode bedrock --symbols AAPL --start-date 2025-01-01 --end-date 2025-12-31
```

Or start the API server from that terminal and select **Amazon Bedrock** in the UI.

`BEDROCK_MODEL` is an optional environment variable containing the default model
ID for both the CLI and the UI. Override it with the CLI's `--model` option.
Region comes from `AWS_REGION`, then
`AWS_DEFAULT_REGION`, or defaults to this project's selected Region, Stockholm
(`eu-north-1`).

[`bedrock_model.py`](src/financial_research/bedrock_model.py) implements the same
model interface using AWS's **Converse API**: send messages and instructions to
a Bedrock model and receive its response. Plans, reports, and reviews request
JSON matching a supplied schema; next-action decisions request a tool name and
arguments as a native tool call. Python validates returned objects and citations
as in local mode.

These Bedrock API features depend on the selected model. A model being able to
generate JSON text does not guarantee support for native tool calls or
schema-constrained JSON. The default Qwen model has been verified with both;
when switching, check the model's features in
[AWS's model catalog](https://docs.aws.amazon.com/bedrock/latest/userguide/model-cards.html).

**The [4,096-token output limit](https://github.com/asugar13/agentic-financial-research/blob/c691547a191712bb0b62add0489bacd203b383f2/src/financial_research/bedrock_model.py#L69) applies to each individual model call.** A plan,
each tool-selection decision, a draft report, a critique, and any revision each
have their own allowance. Input tokens are separate, and the whole research run
can generate more than 4,096 output tokens. If a response hits the limit, the run
fails rather than accepting potentially incomplete JSON. Each SDK call allows
at most two attempts. The data-tool-call budget is separate from these model
requests; enabling review adds a critique and, when needed, a revision request.
Tool selection allows one additional model request to correct a response containing
zero or multiple tool calls before failing.

The CLI and UI show reported input/output token totals. `run.json` saves them in
`model_usage`, along with the adapter request count and `model_region`, including failed
runs. Counters are per research run. SDK retries and requests that fail without
returning usage can make these totals incomplete; AWS Billing is the source of
actual charges. No price estimate is hardcoded into the app.

References: [Converse API](https://docs.aws.amazon.com/bedrock/latest/userguide/conversation-inference.html),
[structured outputs](https://docs.aws.amazon.com/bedrock/latest/userguide/structured-output.html),
and [AWS login credentials in boto3](https://docs.aws.amazon.com/boto3/latest/guide/credentials.html#login-with-console-credentials).

## Use local Qwen with Ollama

With Ollama running and `qwen2.5:7b` installed:

```sh
.venv/bin/python -m financial_research \
  "How did AAPL closing prices change during 2024?" \
  --symbols AAPL --start-date 2024-01-01 --end-date 2024-12-31
```

Append `--review` to enable the experimental critique and revision step.

This calls your local server at `http://127.0.0.1:11434/api/chat`. No OpenAI credits
or additional Python dependencies are needed. Yahoo prices need no API key; FRED
macro requests require `FRED_API_KEY`, as described below. Qwen chooses the plan,
tool calls, and report over real data. `--mode ollama` is optional because it is
the default.

Use `ollama list` to see installed models. Select a different installed model with
`--model`, or set `OLLAMA_MODEL`. The default is `qwen2.5:7b`; `OPENAI_MODEL` has no
effect on local mode. If the server is stopped, start Ollama or run `ollama serve`.

[`ollama_model.py`](src/financial_research/ollama_model.py) implements the existing
`ResearchModel` interface. Plans and reports use JSON schemas; next actions use
native tool calling. Python validates both before the graph uses them. Requests
have a 120-second timeout and bounded context/output settings; invalid or
truncated responses stop the run explicitly. Local model quality can vary, so a
successful run establishes integration rather than research completeness.

The shared instructions and tool catalog live in `research_model.py`, so both
provider adapters receive the same scope and available actions.

References: [Ollama tool calling](https://docs.ollama.com/capabilities/tool-calling)
and [structured outputs](https://docs.ollama.com/capabilities/structured-outputs).

## Research real prices and macro data with Qwen

To research several years of prices with local Qwen:

```sh
.venv/bin/python -m financial_research \
  "How did AAPL and MSFT closing prices change from 2020 through 2024?" \
  --symbols AAPL MSFT --start-date 2020-01-01 --end-date 2024-12-31
```

No price API key is required. Real-data mode requires an explicit question,
symbols, and dates, and cannot use the scripted `demo` model.
Running without arguments prints the required scope and points to `--mode demo`.

The model can select from the permitted symbols and decide when to fetch or stop.
Python enforces the configured symbol set and date range before calling the real
tool. It records failures without falling back to fixtures. Reports identify
the configured real-data tools and the evidence actually retrieved.

Price and macro tools are available to the model; macro calls reuse the configured
date range. The quant tool analyzes already collected prices. Use `--mode demo`
for synthetic fixtures.

The configured scope is stored in `state.json` as `price_request`, alongside full
selected daily series. Model requests contain price summaries and provenance;
daily rows are omitted from model context to avoid repeatedly filling its context
window with the same price history. This does not alter the saved evidence.

## Search Exa directly

Install the news extra, then set `EXA_API_KEY` in your environment or the repository's
Git-ignored `.env` file. Environment values take precedence over `.env`.

```sh
.venv/bin/python -m pip install -c requirements.lock -e '.[news]'
.venv/bin/python -m financial_research.news \
  "Prefer a specific primary or official answer page. Apple quarterly results in 2025" \
  --objective "Find Apple's original earnings announcements and the revenue figures they report." \
  --start-date 2025-01-01 --end-date 2025-12-31
```

This command needs no LLM or tickers. It prints URLs, provider publication dates,
and retrieved highlights. Omit both dates for an unrestricted search.
Undated sources and sources without excerpts are excluded; search is not exhaustive.

The research agent can also select `search_news` and cite its results. It supplies
both a search query and an objective describing the evidence needed. Searches use
highlights, without Exa-side answer generation. In the agent flow, the configured
research dates bound publication dates; they do not prove when an underlying event
occurred or that it caused a price move. Real searches never use fixture news as a fallback.

## Fetch real macro data

[`macro.py`](src/financial_research/macro.py) implements
`get_macro_series(HistoricalMacroRequest) -> ToolResult`. It retrieves FRED series
metadata and historical values. The series ID is parameterized: `DFII10` (10-year
real Treasury yield) is the initial example, not a whitelist.

Set `FRED_API_KEY` in your environment using a
[registered FRED API key](https://fred.stlouisfed.org/docs/api/api_key.html).
The FRED tool does not load `.env` files. Run the tool independently:

```sh
.venv/bin/python -m financial_research.macro \
  --series-id DFII10 --start-date 2020-01-01 --end-date 2024-12-31
```

Or ask Qwen to collect both prices and macro data:

```sh
.venv/bin/python -m financial_research \
  "Compare AAPL price changes and DFII10 real-yield changes from 2020 through 2024, without causal claims." \
  --symbols AAPL --start-date 2020-01-01 --end-date 2024-12-31
```

- Values retain the provider's units, frequency, and seasonal adjustment. A
  difference in a `Percent` series is reported in **percentage points**, not as a
  percent return. Other series use differences in their native units.
- Missing FRED values (`.`) are saved as null, excluded from endpoint calculations,
  and counted. No values are filled or resampled; at least two numeric observations
  are required. Actual dates and shorter coverage are reported.
- Full values are saved in `state.json`; model context contains summaries only.
  The API key is excluded from observations, provenance URLs, and error messages.
- FRED's latest available vintage and provider update time are recorded. Historical
  values can include revisions; this is not an as-of dataset for backtesting.
- The tool requests up to FRED's 100,000-observation maximum and rejects incomplete
  responses rather than silently truncating. Each call requests metadata and values.
  Missing credentials and provider failures become tool errors; Yahoo price-only
  requests still work without a FRED key.

A live 2020–2024 DFII10 check retrieved 1,251 numeric values and 54 missing values.
Automated tests cover the adapter and the full CLI/model/tool/evidence/report path
using mocked provider responses.

Source contracts: [FRED series metadata](https://fred.stlouisfed.org/docs/api/fred/series.html)
and [historical observations](https://fred.stlouisfed.org/docs/api/fred/series_observations.html).

## Fetch real prices independently

[`prices.py`](src/financial_research/prices.py) implements
`get_market_prices(HistoricalPriceRequest) -> ToolResult`. The dated request in
`models.py` accepts 1–5 Yahoo Finance symbols, a rationale, and inclusive start/end
dates. Symbols are trimmed, uppercased, and deduplicated. Examples include `AAPL`,
`MSFT`, and `SPY`; availability and instrument meanings follow Yahoo's symbols.

Yahoo Finance is accessed through `yfinance`. No API key is required:

```sh
.venv/bin/python -m financial_research.prices \
  --symbols AAPL MSFT \
  --start-date 2020-01-01 --end-date 2024-12-31
```

The command prints our normalized `Observation`/`ToolResult` JSON: selected daily
closes, close-price change, requested and actual dates, provider currency/unit and
timezone when available, retrieval timestamp, and source URL. Observations are
marked as real data. `yfinance` is a runtime dependency; its DataFrame output is
converted to ordinary validated Python values at this boundary.

Data boundaries:

- Daily history supports multi-year requests, with coverage depending on the
  symbol. This tool has no 100-observation cap. It does not fetch intraday data.
- Dates select observed closes within the inclusive interval. Yahoo's exclusive
  end date is translated internally. At least two closes are required. No missing
  sessions are filled; shorter coverage is explicitly noted alongside actual dates.
- Changes use Yahoo's `Close` column with `auto_adjust=False`: no additional
  dividend adjustment is applied by the client. These are price changes, not total
  returns. Currency/unit is preserved as reported (for example `GBp`); missing
  currency stays unknown.
- Each distinct symbol gets a history request. `yfinance` manages the underlying
  Yahoo session and may make several HTTP requests. The tool adds no retries.
  A failure for any symbol returns an error with no partial observations and a
  nonzero CLI exit status; there is no fallback to synthetic data.
- `yfinance` is an unofficial client intended for personal research. Yahoo can
  rate-limit requests or change its endpoints; it is not a guaranteed data service.

Tests use mocked provider DataFrames to check multi-year history, inclusive dates,
normalization, calculations, coverage, and failures without network access.
A separate live check fetched 1,258 daily closes for each of AAPL and MSFT from
2020-01-02 through 2024-12-31 without an API key.

Source contract: [yfinance documentation](https://ranaroussi.github.io/yfinance/)
and [history date/adjustment options](https://ranaroussi.github.io/yfinance/reference/api/yfinance.download.html).

## Optional: use the OpenAI provider

Install the provider extra if needed, then configure credentials through your shell:

```sh
.venv/bin/python -m pip install -e '.[llm]'
# Set OPENAI_API_KEY securely in your environment.
export OPENAI_MODEL="gpt-6.1-sol"
.venv/bin/financial-research \
  "How did AAPL closing prices change during 2024?" --mode llm \
  --symbols AAPL --start-date 2024-01-01 --end-date 2024-12-31
```

Select a model available to your API account that supports Responses function
calling and structured outputs. This is the application's API model; it is
configured independently of the model helping you write code in Codex.

LLM mode makes billable API requests and uses the same real-data tools and
required scope as local Ollama mode. OpenAI credentials come from the process
environment; credentials and `.env` file contents are excluded from run artifacts.

The adapter uses a fresh, bounded state snapshot per request, rather than retaining
an accumulating provider conversation. Normalized tool results are supplied in the
next snapshot. Plans and reports use structured outputs; next actions use native
function calling. Responses set `store=False`. SDK request timeouts are 30 seconds
with at most one SDK retry. Provider errors or invalid model outputs stop the run
with an error instead of fabricating a report.

Implementation references: [OpenAI function calling](https://developers.openai.com/api/docs/guides/function-calling),
[structured outputs](https://developers.openai.com/api/docs/guides/structured-outputs),
and the [LangGraph graph API](https://docs.langchain.com/oss/python/langgraph/graph-api).

## Install and test

The installation commands in this README use **Python 3.12 or later** with pinned
dependencies. Tested locally with Python 3.14.3.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -c requirements.lock -e '.[dev,llm,web,bedrock]'
.venv/bin/python -m pytest
```

Python 3.11 is also supported: omit `-c requirements.lock` from installation
commands so pip can resolve compatible dependency versions.

For an offline-demo installation, use `'.[dev]'` instead. Runtime dependencies are
LangGraph for orchestration, Pydantic for validation, and yfinance for real prices. Pytest
is a development dependency; the OpenAI/AWS SDKs, FastAPI, and Exa are optional dependencies.
API tests use [pytest.importorskip](tests/test_web.py#L8)
to skip the test module when FastAPI is not installed; CI installs and runs them.
`requirements.lock` records the exact tested dependency versions, including the optional extras.

[GitHub Actions](.github/workflows/tests.yml) runs the deterministic tests and an
offline demo on pushes and pull requests. Its matrix runs two Ubuntu jobs: Python
3.11 with compatible dependency resolution and Python 3.14 with locked dependencies.
No model server or API keys are needed. Requiring these checks before merging is
a repository setting. Live quality evals remain a separate local command.

Quant tests cover known numerical results, missing-date alignment, insufficient
and constant returns, reproducible replay, unchanged historical rolling windows
when future observations are appended, and model-selected calculations becoming
citable evidence before reporting. Diagnostic tests cover successful
runs and failures that preserve collected evidence or a review draft.

Tests cover routing, failed tools, budget enforcement, evidence deduplication,
citation integrity, invalid requests, CLI artifacts, and both provider adapters
through mocked HTTP transports. Real-price tests exercise the full CLI/model/tool/
evidence/report path, enforce scope and fixture isolation, and check that context
summaries preserve full saved data. The automated tests make no live model requests.
Separate local smoke tests verified both fixture research and Qwen fetching real
AAPL/MSFT prices for 2020–2024 through Yahoo Finance, then writing a cited report.
OpenAI live verification remains outstanding. The fixed-evidence report evals
below assess report quality separately from these integration checks.

## Evaluate report quality locally

The [report evaluation baseline](evals/README.md) runs the existing Qwen report
writer against seven fixed evidence cases, including incorrect premises, missing
data, and causal questions:

```sh
.venv/bin/python -m evals.report_baseline run
```

It saves reports, runtime, automatic citation/schema checks, and manual grading
criteria under `runs/evals/`. Semantic grades remain pending until reviewed.
It needs local Ollama but makes no Yahoo, FRED, or OpenAI requests.

Compare the same cases with critique and at most one revision:

```sh
.venv/bin/python -m evals.report_baseline run --review
```

The reviewed run also saves each draft and critique in `results.json`. The
critique guides revision; it does not grade the eval or turn pending criteria
into passes. Compare the final reports against the same grading criteria.

## Boundaries of this pass

The citation check rejects unknown evidence IDs, and every report claim must have
at least one citation. It does **not** verify that the cited evidence supports the
claim. Uncited factual assertions in report titles or limitations are constrained
by prompts, not semantic validation. The evaluation baseline uses explicit manual
criteria to assess whether reports stay within their evidence.

The bounded critique can still miss errors or introduce regressions; it is not
a guarantee that claims are supported. Run diagnostics record stage timings and
failure snapshots; checkpoint/resume and a hosted tracing backend are not implemented.
The eval runner also retains failed outputs.
Real prices, macro data, and Exa web search are connected when their dependencies and credentials are configured.
Endpoint comparisons can establish what changed, but cannot establish
the cause of a market move. Model context does not include the full time series;
the quant tool computes descriptive statistics from stored daily prices and
supplies summaries as evidence.
