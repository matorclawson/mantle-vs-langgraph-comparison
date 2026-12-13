# Mantle vs LangGraph

This repo compares two customer-service agents that do the same job: a **Mantle** agent built with Rasa Pro, and a **LangGraph** agent written by hand. Both are scored on the same 31 multi-turn conversations. Each conversation is driven by an LLM playing the customer and graded by an LLM judge plus rule-based assertions.

[December benchmark repeats, seven additional frameworks, and judge replay](results/harness-2026-12-01/README.md)

## Results

Every scenario runs 3 times per setup. A scenario counts as **reliably resolved** when the agent resolves it in all 3 runs. All setups use `gpt-5.2`. Mantle and the first LangGraph setup run with reasoning set to none; the last setup turns reasoning up to high.

| Setup | Scenarios resolved in all 3 runs | Cost per reliably resolved scenario |
|---|---:|---:|
| **Mantle (reasoning: none)** | **28/31** (90%) | **$0.102** |
| LangGraph (reasoning: none) | 22/31 (71%) | $0.132 |
| LangGraph (reasoning: high) | 22/31 (71%) | $0.294 |

> **Main takeaway**
>
> - Mantle resolves 28 of 31 scenarios in all 3 runs. LangGraph resolves 22, with reasoning set to none or high.
> - A conversation costs about the same with Mantle and with LangGraph at reasoning none: $0.092 against $0.093.
> - Mantle fails fewer conversations, so each reliably resolved scenario costs less: $0.102 against $0.132.
> - Turning LangGraph's reasoning up to high doesn't make it more reliable, and more than doubles the cost to $0.294 per reliably resolved scenario.

**Cost** (the agent's own LLM spend, `gpt-5.2`)

| | Mantle (reasoning: none) | LangGraph (reasoning: none) | LangGraph (reasoning: high) |
|---|---:|---:|---:|
| **Cost per reliably resolved scenario** | **$0.102** | $0.132 | $0.294 |
| Cost per resolved conversation | **$0.095** | $0.114 | $0.248 |
| Cost per conversation | $0.092 | $0.093 | $0.208 |

**How the cost rows are computed**

Each setup ran 31 scenarios 3 times: 93 conversations. Total cost is the agent's LLM spend summed over all 93 conversations, resolved or not.

| | Mantle (reasoning: none) | LangGraph (reasoning: none) | LangGraph (reasoning: high) |
|---|---:|---:|---:|
| Total cost, 93 conversations | $8.59 | $8.69 | $19.38 |
| Conversations resolved | 90 | 76 | 78 |
| Scenarios resolved in all 3 runs | 28 | 22 | 22 |

- **Cost per conversation** = total cost ÷ 93 conversations. Mantle: $8.59 ÷ 93 = $0.092.
- **Cost per resolved conversation** = total cost ÷ conversations resolved. Mantle: $8.59 ÷ 90 = $0.095.
- **Cost per reliably resolved scenario** = (total cost ÷ 3 runs) ÷ scenarios resolved in all 3 runs. Total cost ÷ 3 is what one run over all 31 scenarios costs. Mantle: $8.59 ÷ 3 ÷ 28 = $0.102.

The full tables, the per-scenario breakdown, and the definitions are in [`results/README.md`](results/README.md). Every conversation's transcript and judge verdicts are in [`results/`](results).

## What is compared

Both agents serve the same fictional bank and telecom company ("Acme Bank & Telecom"). They cover card replacement, card and account advice, order status, lost or stolen SIMs, and bill questions. Both call the same mock backend tools, served by one MCP server (`shared_mcp_server/`), and use the same model, `gpt-5.2`.

| Setup | Agent | Notes |
|---|---|---|
| `mantle` | [`agents/mantle_combined`](agents/mantle_combined) | Rasa Pro 3.22.0.dev20261124122026. Skills in `skills/*/skill.md`, agent rules in `agent.yml`. No reasoning (`reasoning_effort: "none"` in `integrations.yml`). |
| `lg` | [`agents/langgraph_native`](agents/langgraph_native) | LangGraph supervisor with one specialist per task. A router picks the specialist on every message, and every model call sees the same skill descriptions Mantle uses (`routing` in `data/agent.yml`). No reasoning (`reasoning_effort="none"`), like Mantle. |
| `lg-high` | same as `lg` | `reasoning_effort="high"`. Timeouts are raised so no run fails on a timeout (below). |

The scenarios are in [`scenarios/`](scenarios): billing (1), cards (11), order status (7) and SIM management (12). Each scenario has:
- instructions for the simulated customer,
- the criteria the judge checks,
- assertions on the conversation, such as which tools were called and what the agent said.

Both agents run the identical files.

### Known issue in the LangGraph agent

The LangGraph agent can add the card to a digital wallet after the customer says no. When it offers Apple Pay or Google Pay (`provision_digital_wallet` in [`agents/langgraph_native/langgraph_native/specialists.py`](agents/langgraph_native/langgraph_native/specialists.py)), `override_answer` treats any reply that names a wallet as "yes" (`named_wallet` in `tools/card_replace.py` only looks for "apple" or "google"). So "No, I don't want it in Apple Pay or Google Pay" is read as consent and the card is added to Apple Pay. We saw this on 13 December in a diagnostic run of a card-replacement scenario.

The agent is kept exactly as in the original comparison: every published `lg` and `lg-high` row, and the seven additional frameworks, which reuse its shared policy, were measured with this behavior. Mantle is not affected. We have not measured how often it changes a verdict. A proposed fix is in a separate pull request, [#2](https://github.com/RasaHQ/mantle-vs-langgraph-comparison/pull/2), for the agent's owner to review. It is not part of this one: it changes the agent's behavior, and any effect on the LangGraph results would need a new measurement; the published measurements stay as they were taken.

## Requirements

- macOS or Linux, and [uv](https://docs.astral.sh/uv/getting-started/installation/). `uv` installs Python 3.11 when needed.
- An OpenAI API key.
- A Rasa Pro license (`RASA_LICENSE`) for the Mantle agent. The free Developer Edition license works: [request one here](https://rasa.com/rasa-pro-developer-edition-license-key-request).
- Ports 5005, 5007 and 8001 free.
- For the seven additional frameworks' offline checks: Python 3.12 as well (`uv` installs it).

## Run it yourself

These steps work on a clean macOS or Linux machine. The first three cost nothing: they need no API key and make no model call.

```bash
git clone https://github.com/RasaHQ/mantle-vs-langgraph-comparison
cd mantle-vs-langgraph-comparison
./setup.sh          # creates .venv-rasa and .venv-langgraph from requirements/*.lock.txt (a few minutes)
./run.sh --dry-run  # free: checks both environments against the lock files, the 31 scenarios, the judge
                    # settings and the ports, starts the mock tool server on 127.0.0.1, checks it refuses a request
                    # without its token, stops it, prints the plan and its cost
./check.sh          # free: rebuilds the result tables and summary from the committed runs (below)
```

Then the paid part, with your own keys:

```bash
export OPENAI_API_KEY=...   # your own OpenAI key
export RASA_LICENSE=...     # your own Rasa Pro license; the free Developer Edition works (see Requirements)
./run.sh --smoke                    # optional: one short conversation per setup, results in logs/smoke; costs cents
./run.sh --results-dir my-results   # full benchmark into my-results/, then writes my-results/README.md
```

**Keys.** Only two keys are used, and only by `./run.sh`: `OPENAI_API_KEY` (the agents, the simulated customer and the judge) and `RASA_LICENSE` (the Mantle agent). The harness reads them from your environment. A variable you exported always wins; `.env` is only a fallback that `setup.sh` creates empty, and you can leave it empty. Nothing else reads keys, and `--dry-run` and `check.sh` never need them.

**Pinned versions.** The original report numbers came from exactly these versions (`requirements/*.lock.txt`, installed by `setup.sh`; `--dry-run` fails if your environments differ):

| Package | Version |
|---|---|
| Python | 3.11 |
| rasa-pro (Mantle agent, mock tools, evaluator) | 3.22.0.dev20261124122026 (a development build on PyPI, not a release) |
| rasa-sdk | 3.22.0 |
| langgraph | 1.2.23 |
| langchain / langchain-openai | 1.5.2 / 1.8.3 |
| openai | 2.54.0 |
| litellm | 1.105.3 in `.venv-rasa`, 1.101.0 in `.venv-langgraph` |
| Models | agents `gpt-5.2` (reasoning none; `lg-high`: high), simulated customer and judge `gpt-5.1` |

Newer releases exist (rasa-pro 3.22.6 on PyPI on 11 December 2026). Results on other versions are new measurements, not reproductions of the tables here.

**Time and cost.** `./run.sh` runs all 31 scenarios 3 times for each setup, 15 conversations at a time. A full run takes about 40 minutes and costs about $45 in OpenAI usage. Per setup, counting the agent, the simulated customer and the judge, from the original report runs:

| Setup | Time | Cost |
|---|---:|---:|
| `mantle` | ~10 min | ~$12 |
| `lg` | ~6 min | ~$11 |
| `lg-high` | ~25 min | ~$22 |

`results/README.md` has the exact time and cost of each original report run. Other forms:

```bash
./run.sh lg-high --results-dir my-results    # one setup
.venv-rasa/bin/python harness/run.py --help  # all options
```

The tables are built from every run under the results folder. `results/` already holds the original report runs, so a plain `./run.sh` adds yours next to them and the tables would count 6 runs per scenario. Use `--results-dir` to keep your runs separate.

On macOS, `run.sh` keeps the machine awake with `caffeinate` while it runs. Sleep freezes the timeouts and drops the open connections to OpenAI, which would ruin the conversations in flight. Closing the lid still sleeps the machine, so keep it open.

### Reproduce each figure

`./check.sh` runs these and prints PASS or FAIL for each. The tables at the top of this page repeat figures from `results/README.md`. The summary card (`card-data.json`, `card.svg`, `card.webp`) is drawn from `summary.json`; `check.sh` does not redraw it.

| Figure | Where | How it is reproduced |
|---|---|---|
| Original report tables (this page and `results/README.md`) | `results/mantle`, `results/lg`, `results/lg-high` | `.venv-rasa/bin/python harness/compare.py results` rebuilds `results/README.md`; `check.sh` checks it is unchanged |
| December repeats and the nine-framework table | `results/harness-2026-12-01/attempts.csv` | `cd results/harness-2026-12-01 && ../../.venv-rasa/bin/python verify.py` recomputes `summary.json` |
| Adapter source that produced the nine-framework table | `agents/*`, `requirements/*` | `shasum -a 256 -c results/harness-2026-12-01/ADAPTER-SHA256SUMS` from the repository root |

Exceptions, all changed on 13 December after the 1 December measurements: every adapter's evaluator transport (`agents/{agno,crewai,deepagents,langchain,livekit,pipecat,strands}`) now cancels a turn that outlives the evaluator's 30 s wait: it starts no further model call, though a call already sent can still be billed (see Troubleshooting), and the Deep Agents lane sends the model the same requests as the LangChain lane ([agents/deepagents/README.md](agents/deepagents/README.md)). `ADAPTER-SHA256SUMS` now binds the new files; the 1 December rows were measured on the earlier code. Its hashes were `4fa7e3c9…` (the five identical `evaluator_transport.py` of Agno, Deep Agents, LangChain, Pipecat and Strands), `14aa8710…` (`agents/livekit/evaluator_transport.py`), `79e93e81…` (`agents/crewai/transport.py`), for CrewAI's cancelled kickoff `7fea69ec…` (`agents/crewai/model.py`) and `6962d9a6…` (`agents/crewai/worker.py`) with its test `963f260f…` (`agents/crewai/test_empty_reply.py`), and for Deep Agents `1c216ef5…` (`session.py`), `f111ef55…` (`server.py`), `533f2772…` (`test_server.py`), `c9c4137f…` (`test_session.py`) and `dad9da18…` (`README.md`), as in Git history.

To compare **your own run** with the published one, run `.venv-rasa/bin/python harness/compare.py my-results` and set `my-results/README.md` beside `results/README.md`. Compare the same rows: conversations resolved of 93, scenarios resolved in all 3 runs, and cost per reliably resolved scenario. Expect run-to-run spread. Over five runs Mantle resolved 82 to 90 of 93 conversations and LangGraph 74 to 76, and the Mantle-to-LangGraph agent cost ratio ranged from 0.92× to 1.24×, mostly with OpenAI's prompt-cache share ([December repeats](results/harness-2026-12-01/README.md)).

### All nine frameworks

Every framework runs with one command. Mantle and LangGraph use the environments from `./setup.sh`; the other seven add theirs with `./setup.sh --adapters`.

```bash
./setup.sh --adapters          # adds .venv-agno, -crewai, -langchain, -deepagents, -pipecat, -strands, -livekit from their lock files
./check.sh --adapters          # free: the checks above plus each adapter's offline tests

./run.sh <framework> --dry-run # free: checks that framework's environment, configuration and route; no key, no model call
./run.sh <framework> --smoke   # one short conversation; costs cents
./run.sh <framework> --results-dir my-results   # the full 31 scenarios x 3 runs
```

`<framework>` is one of `mantle`, `lg`, `lg-high`, `agno`, `crewai`, `deepagents`, `langchain`, `pipecat`, `strands`, `livekit`.

| Framework | Command | Environment | Lock file | Recorded cost of one run (93 conversations): agent + simulator + judge |
|---|---|---|---|---:|
| Mantle | `./run.sh mantle` | `.venv-rasa` (3.11) | `rasa.lock.txt` | $9.39 + $0.89 + $2.45 = $12.74 |
| LangGraph | `./run.sh lg` / `lg-high` | `.venv-langgraph` (3.11) | `langgraph.lock.txt` | $8.11 + $0.89 + $1.69 = $10.70 |
| Agno | `./run.sh agno` | `.venv-agno` (3.11) | `agno.lock.txt` | $8.13 + $0.99 + $1.70 = $10.81 |
| CrewAI | `./run.sh crewai` | `.venv-crewai` (3.12) | `crewai.lock.txt` | $9.11* + $0.87 + $1.61 = $11.59* |
| Deep Agents | `./run.sh deepagents` | `.venv-deepagents` (3.12) | `deepagents.lock.txt` | $9.92* + $0.92 + $1.68 = $12.52* |
| Plain LangChain | `./run.sh langchain` | `.venv-langchain` (3.12) | `langchain.lock.txt` | $9.34 + $0.96 + $1.69 = $11.99 |
| Pipecat | `./run.sh pipecat` | `.venv-pipecat` (3.11) | `pipecat.lock.txt` | $6.63* + $0.89 + $1.68 = $9.20* |
| Strands | `./run.sh strands` | `.venv-strands` (3.11) | `strands.lock.txt` | $8.04* + $0.92 + $1.68 = $10.65* |
| LiveKit | `./run.sh livekit` | `.venv-livekit` (3.12) | `livekit.lock.txt` | $6.47* + $0.75 + $1.27 = $8.49* |

Costs are the 1 December first-run figures in [summary.json](results/harness-2026-12-01/summary.json). \* marks a lower bound: some agent usage was not captured (CrewAI 7, Deep Agents 2, Pipecat 2, Strands 1 and LiveKit 23 conversations). The lock files differ in what they record. Deep Agents, Pipecat and Strands use the full locks of the measured runs. `langchain.lock.txt` is the 88-package freeze of the measured LangChain worker; that worker ran Python 3.12.16, and `setup.sh` creates a 3.12 environment (3.12.13 on our fresh clone). `livekit.lock.txt` is the hash-locked set the 1 December LiveKit worker was synced from; no freeze was retained. `crewai.lock.txt` is the lock of the 1 December local CrewAI qualification install; the remote measured worker environment was not retained. `agno.lock.txt` is reconstructed from `langgraph.lock.txt` plus `agno-sdk.txt` and installed with `--no-deps`, keeping LiteLLM 1.101; it is not a retained freeze. The requirement files the runs named (`agno-sdk.txt`, `crewai-sdk.txt`, `langchain-sdk.txt`, `livekit.in`) are kept beside them as measured, and `ADAPTER-SHA256SUMS` binds them with the adapter source.

`agents/langchain/test_lane.py` skips its stock-sample fixture, which needs a frozen chunk export; `check.sh` reports it as a skip.

### What to expect

Measured on 13 December 2026 from a fresh clone on a 16-core macOS machine, with the pinned versions above.

| Step | Time | When it works |
|---|---|---|
| `./setup.sh --adapters` (includes `./setup.sh`) | about 2.5 min with an empty uv cache; about 4 GB of environments plus about 2.3 GB of uv cache | ends with `Setup done. Next: ./run.sh --dry-run` |
| `./check.sh --adapters` | about 1 min (61 s) | ends with `All checks passed. No key was used and no model was called.`; one known skip (below) |
| `./run.sh <framework> --dry-run` | 4 to 20 s each | `mantle`, `lg`, `lg-high`: `dry run passed. No model was called and no key was used.`; Pipecat: `Pipecat dry run passed without provider calls`; the other six print a JSON summary with `"provider_calls": 0`. Exit status 0 in every case |
| `./run.sh <framework> --smoke` | 23 s to 1.5 min each; about 7 min for all ten | `[hh:mm:ss] <framework>: 1/1 conversations`, then `Results: <folder>` (adapters) or `Wrote .../logs/smoke/README.md` (`mantle`, `lg`, `lg-high`); exit status 0 |

What one smoke cost on 13 December (agent + simulated customer + judge, USD; the agent's share varies from run to run):

| `mantle` | `lg` | `lg-high` | `agno` | `crewai` | `deepagents` | `langchain` | `pipecat` | `strands` | `livekit` | all ten |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 0.035 | 0.039 | 0.038 | 0.039 | 0.052 | 0.047 | 0.181 | 0.039 | 0.035 | 0.032 | 0.54 |

Before a smoke or a full run, the adapters print `recorded lower bound: $… for this run` or `recorded estimate: $…`: the 1 December cost of the same work, not a limit.

### Troubleshooting

| What you see | Cause | What to do |
|---|---|---|
| `Missing OPENAI_API_KEY, RASA_LICENSE. Set them in .env (see .env.example).` | A paid command ran without the keys. | Export both, or put them in `.env`. `--dry-run` and `check.sh` never need them. |
| An adapter run stops within seconds with `RuntimeError: worker exited before reporting its state`; `logs/<framework>_<timestamp>/worker.log` shows `openai.AuthenticationError: Error code: 401` and `gateway.log` shows `done 401` | The OpenAI key is wrong, revoked or expired (on 11 December an expired key gave `401 expired_secret_key` on the first call of every setup). | Use a valid key. No call got an answer, so nothing was billed. |
| Mantle stops before any conversation: `rasa train` `returned non-zero exit status 1`, and `logs/mantle_<timestamp>/train.log` says `Failed to validate Rasa license which was read from environment variable RASA_LICENSE` | `RASA_LICENSE` is mistyped, truncated or expired. | Use a valid Rasa Pro licence; the free Developer Edition works (see Requirements). |
| `Port 5005 is in use. Stop that process first.` (or 5007, 8001) | Another agent or an earlier run still listens on that port. | `lsof -nP -iTCP:5005 -sTCP:LISTEN` names the process; stop it, then run again. |
| Exit status 3, after `<framework>: N conversation(s) failed for harness reasons (timed out, cancelled or errored)` | Some conversations got no verdict (see **Exit status** below). They count as failures, and the other results are valid. | Read `logs/<framework>_<timestamp>/`: `worker.log` has the agent worker's errors; in `gateway.log`, a `relayed` line without a `done` line is a provider call that never answered (a provider hang); many `done` lines inside one turn mean the agent looped on tool calls. |
| `TurnDeadlineExceeded: The native turn passed its 25 s reply deadline and was cancelled` in `worker.log` (any of the seven additional frameworks) | A turn ran past 25 s (for example, the model kept calling tools), so it was cancelled before the evaluator's 30 s wait ran out. Cancelling stops the worker waiting and starts no further model call; a call already sent to OpenAI can still finish there and be billed. | Nothing to fix on your side; the conversation is a harness failure (exit 3). Deep Agents marks that conversation's cost as partial; for the other adapters its cost is not in the results, and `gateway.log` lists every call it made. CrewAI fails the turn at the deadline too, but its SDK call already in flight cannot be stopped: it finishes in the background (up to 30 s) and starts no new call, and the run waits for it before it shuts down. If that call fails late, `worker.log` says so (`CrewAI call finished after its turn was cancelled and failed`). |
| `<path> is missing; run ./setup.sh --adapters` | That framework's environment was not built. | Run `./setup.sh --adapters`. |
| `--dry-run` fails on a version check | Your environment differs from the lock file. | Run `./setup.sh` (or `./setup.sh --adapters`) again: it reinstalls the pinned versions. If the check still fails, delete that `.venv-*` folder first. |
| Conversations time out after the machine slept | Sleep freezes the timeouts and drops the open connections. | Keep the machine awake and the lid open (`run.sh` uses `caffeinate` on macOS). |

## How a set runs

`harness/run.py` does the following for one set:

1. Starts the MCP tool server.
2. Starts the agent. For Mantle that means `rasa train` and `rasa run`. For LangGraph it starts `langgraph_native.server` in its own environment.
3. Calls rasa-pro's evaluation harness (`rasa.builder.copilot.mcp_server.tools.evaluate_agent.run_scenarios`) with the scenarios and `harness/conftest.yml`. The simulated customer and the judge are `gpt-5.1` with no reasoning and no caching.
4. Copies the results to `<results folder>/<setup>/<timestamp>/` (`results/` unless you pass `--results-dir`).

Server logs go to `logs/`, which is not committed. For the seven additional frameworks, `logs/<framework>_<timestamp>/` also holds `worker.log`, the agent worker's own error output, and `gateway.log`, one line for each OpenAI request the worker made: route, status, time and size, never a request body or key. A request with a `relayed` line and no `done` line never got an answer.

**Exit status.** `./run.sh` exits 0 when every conversation got a verdict, passed or failed. It exits 3 when the results were written but at least one conversation failed for a harness reason (timed out, cancelled or errored) rather than on the agent's merits. Those conversations count as failures in the tables, and `summary.txt` in the results folder names them. Any other non-zero status means the command stopped early; its output says why.

| Setting | `mantle` | `lg` | `lg-high` |
|---|---:|---:|---:|
| Agent model call timeout | 30s | 30s | 300s |
| Wait for one agent reply | 30s | 30s | 300s |
| Limit for one conversation | 600s | 600s | 3600s |
| Conversations in parallel | 15 | 15 | 15 |

All settings are in `SETUPS` at the top of `harness/run.py`.

## Scoring

A **run** is one pass over the suite: one conversation for each of the 31 scenarios. A default benchmark gives each setup 3 runs.

- A conversation is **resolved** when the judge passes every criterion and every assertion holds.
- A scenario is **reliably resolved** when it is resolved in every run.
- **Cost** is the agent's own LLM spend per conversation (`engine_tokens.cost` in each conversation's JSON). It excludes the simulated customer and the judge.
- **Total cost** is the cost of all of a setup's conversations, resolved or not.
- **Cost per reliably resolved scenario**, the headline, = (total cost ÷ runs) ÷ reliably resolved scenarios. Total cost ÷ runs is what one run over all scenarios costs. A scenario resolved only in some runs adds cost but does not count.
- **Cost per resolved conversation** = total cost ÷ conversations resolved.
- **Cost per conversation** = total cost ÷ number of conversations.

Single runs vary: the same agent can resolve a scenario in one run and fail it in the next, which is why the headline counts only scenarios resolved every time. The original report numbers use 3 runs per scenario. `--sets` adds more runs, but "reliably resolved" then means resolved in all of them, so those numbers are not comparable with ours.

Cost also depends on OpenAI's prompt caching, which varies with time of day and load. In our testing the share of Mantle's prompt served from cache ranged from 13% to 38% on identical code, which moved its cost per conversation by up to about 25%. `results/README.md` reports the cache share next to the cost.

## Layout

```
agents/mantle_combined/    Mantle agent (Rasa Pro project)
agents/langgraph_native/   LangGraph agent
shared_mcp_server/         MCP server with the mock tools both agents call
shared_mock_data/          Mock customers, cards, orders and bills behind those tools
scenarios/                 The 31 test conversations
harness/run.py             Starts servers, runs sets, copies results
harness/compare.py         Builds results/README.md from results/
setup.sh, run.sh, check.sh Create the environments, run the benchmark, run the offline checks
harness/conftest.yml       Simulated customer and judge model settings
requirements/              Pinned packages for each environment
results/                   Per-run JSON and transcripts, and the comparison table
```

Each run in `results/<setup>/<timestamp>/<scenario>/` has a `run_N.txt` with the transcript and the judge's verdicts, and a `run_N.json` with:
- tokens and cost for the agent, the simulated customer and the judge,
- per-turn latency,
- assertion results.

`run_info.json` records the settings and package versions for that set.
