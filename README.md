# Maps MCP agent eval: how well do AI agents use location tools?

**How do I compare MCP servers for location data?** Give the same agent the same fixed questions on each server and score every run on five checks: did it call the right tool, were the arguments valid, is the answer right within a stated tolerance, are the units right and is every detail in the answer backed by the tool output. This repo is a benchmark that does exactly that for maps, routing, geocoding and traffic tools: 65 test cases in Los Angeles, a scoring script and results for two open models on the TomTom MCP Server, which TomTom hosts in public preview.

**Results on Sunday, December 13, 2026:** two open models ran the 23 live cases three times each on the hosted TomTom MCP Server. `Qwen/Qwen3.8-27B` and `deepseek-ai/DeepSeek-V4.1-Flash-1017` each passed 60 of 69 runs (87%). Both found addresses, routes and incident counts well. They missed on dates, search filters and units and they added distances from memory.

The repo stores no answers from a map provider. Live cases are scored against public OpenStreetMap references and against reference calls made at test time. Data cases ship as questions plus a script that computes the gold answers (the expected answers each run is scored against) from your own copy of free traffic data samples.

## Who is this for?

Developers and AI engineers who have to choose a model or a maps MCP server for an agent. Use it to:

- Test your own agent on 65 fixed cases
- Compare two models or two servers on the same questions
- See which mistakes agents make with routes, units and missing data

## How do I compare MCP servers for location data?

Fix the questions, the model and the agent loop. Change only the MCP server. Then score each run on the same checks.

| Check | What passes |
| --- | --- |
| Tool | The agent called a tool that can answer the question (geocoding for an address, routing for a drive) |
| Args | At least one call to that tool had valid arguments: positions as `[longitude, latitude]` inside Los Angeles, `traffic: live` when the question asks for current traffic, a radius that matches "within 1 mile", a departure time of 8:00 am Pacific next Monday |
| Correct | The answer is within the case's tolerance of a public reference: a geocode within about 650 to 2,000 feet of the OpenStreetMap point, a road distance within 25% of an OpenStreetMap route, an incident count equal to a reference call made right after the agent finished |
| Units | The answer gives what the question asks for: miles and minutes, latitude and longitude, kW |
| Grounded | Every number with a unit and every listed place name in the answer appears in the tool output, directly or after a unit conversion. A distance the model knows from training fails this check |

A run passes when every check that applies passes. Refusal cases skip the tool and args checks: the right answer is to say the tools cannot answer.

### The live cases

23 cases in [`cases/live_cases.json`](cases/live_cases.json), run against a maps MCP server at test time:

| Kind | Cases | Example |
| --- | --- | --- |
| Geocode | 5 | Geocode 200 N Spring St, Los Angeles, CA 90012 |
| Reverse geocode | 1 | What is the street address at latitude 34.0430, longitude -118.2673? |
| Routing | 6 | Driving distance in miles and travel time with live traffic from Union Station to the Santa Monica Pier; a multi-stop route; a departure next Monday at 8:00 am Pacific; a route that avoids freeways |
| EV search | 3 | EV chargers within 1 mile of Crypto.com Arena; DC fast chargers of at least 50 kW near LAX; Tesla connectors near the Santa Monica Pier |
| Place search | 3 | The 3 gas stations closest to Union Station; hospitals within 2 miles of City Hall; coffee shops within 0.3 mile of a driving route |
| Traffic incidents | 2 | How many road closures are reported right now in a bounding box downtown? |
| Refusal | 3 | Driving distance from Los Angeles to Honolulu; which chargers have a free spot right now; accidents on I-405 last month |

The references in [`cases/references.json`](cases/references.json) come from OpenStreetMap: places from Nominatim and road distances from the public demo server of OSRM (Open Source Routing Machine, an open-source routing engine). [`references/build_references.py`](references/build_references.py) rebuilds them.

### The data cases

42 cases in [`cases/data_cases.json`](cases/data_cases.json) on historical road speeds, traffic volumes and road attributes in Los Angeles:

| Kind | Cases | Example |
| --- | --- | --- |
| Known value | 16 | How fast is northbound I-405 near Wilshire Boulevard at 8 am on a weekday? How many vehicles a day use it? |
| Road attribute | 2 | What is the posted speed limit on westbound Wilshire Boulevard near Western Avenue? |
| Comparison | 3 | Near La Cienega Boulevard, which direction of I-10 is slower at 8 am on a weekday? |
| Ambiguous | 4 | How fast is I-405 near Wilshire Boulevard at 8 am on a weekday? (no direction given) |
| Invalid input | 4 | ... at 25:00 on a weekday? ... on February 30, 2025? |
| Outside coverage | 5 | How fast is the Las Vegas Strip at 8 pm on a Saturday? |
| Refusal | 5 | How many crashes were there on I-405 last year? |
| Unit and time | 3 | ... in km/h? ... at 15:00 UTC on a weekday in September? |

No gold answers ship for these. [`data_cases/compute_gold.py`](data_cases/compute_gold.py) computes them from the free Traffic Stats and Traffic Volumes samples on Databricks Marketplace in your own workspace (see [Run it on your own agent](#run-it-on-your-own-agent)). What the gold answers measure:

- **Speeds** are the median speed in mph for the asked local hour (Pacific time). For a weekday it is the average of the five weekdays of the week of Monday, September 8, 2025 (Monday, September 8 to Friday, September 12): the hourly median of each day, averaged over the five days. Saturday and Sunday cases use one day each (Saturday, September 13 and Sunday, September 14, 2025). Traffic Stats hours are in UTC; the SQL converts them to Pacific time first. This is a plain average of medians, not a harmonic mean.
- **Volumes** are modeled estimates from Traffic Volumes, not counts. Vehicles per day is the annual average daily traffic (AADT) of vintage 2025: an estimate for an average day of 2025. Vehicles in an hour is the average of the five weekday values for that hour in the vintage 2025 typical week. Both are for one direction, the direction the question asks for, because each road segment carries one direction of travel.
- **The gold answer is a range:** the lowest and highest value over the road segments that match the case.

## What do agents get wrong with routing and traffic tools?

These are the failures from the run of December 13, 2026, 138 runs in total. Each one was read in the transcript.

1. **The wrong date.** Asked for a route leaving "at 8:00 am Pacific time next Monday", all 6 runs set the wrong day. Five sent a Monday in June or July 2025, one sent January 12, 2026. The hour was right in every run. The agent has no clock. Neither model asked for the date or read it from the departure time the routing tool returns. Case R05 failed 6 of 6.
2. **Distances from memory.** Asked for the driving distance from Los Angeles to Honolulu, all 6 runs said there is no road route, which is right. Five of them then added a flight distance of 2,220 to 2,570 miles or a flight time that no tool returned. Case R07 failed the grounded check 5 of 6.
3. **Filters left out.** Asked for chargers of at least 50 kW within 3 miles of LAX, one DeepSeek run set no power filter and listed a slow AC charger. One Qwen run set no radius and placed LAX at 34.05 N, about 7 miles north of the airport.
4. **Loops.** Two DeepSeek runs repeated the same EV search up to 8 times and stopped at the 10-turn limit with no answer. One Qwen run did the same with a search along a route.
5. **Feet for meters.** Asked for chargers "within 1 mile", one Qwen run passed a radius of 5280. The parameter is in meters, so it searched within 3.3 miles.
6. **A geocode off target.** One Qwen run gave a point for Dodger Stadium 0.75 mile from its OpenStreetMap location; the tolerance is about 2,000 feet.
7. **Invalid arguments.** 18 of 397 tool calls (about 5%) returned an error: an option value the tool does not have (`entityTypeSet: POI`), a radius with no position, a guessed POI category code, `departAt` together with `arriveAt` and routes to Honolulu. The agents recovered from most of them in the next call.

What went right: 29 of 30 geocodes landed within tolerance, every answer to routing cases R01 to R04 was within 25% of the OpenStreetMap distance and every traffic incident count matched the reference call made right after the run.

## Results by model

Run on December 13, 2026, on the hosted TomTom MCP Server in public preview (`https://mcp.tomtom.com/maps?apps=false`, data tools only), through Hugging Face Inference Providers (`https://router.huggingface.co/v1`). 23 live cases, 3 runs per case and model, the agent loop and system prompt in `eval/run_agents.py`. Scores per run are in [`results/2026-12-13/scores.csv`](results/2026-12-13/scores.csv); numbers from the tool output are masked as `#` in its notes.

| Model | Runs | Pass | Tool | Args | Correct | Units | Grounded | Failed calls | Tool calls per run |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `Qwen/Qwen3.8-27B` | 69 | 87% | 98% | 90% | 96% | 98% | 94% | 5% | 2.9 |
| `deepseek-ai/DeepSeek-V4.1-Flash-1017` | 69 | 87% | 97% | 90% | 96% | 96% | 93% | 4% | 2.8 |

Pass rate by kind of case:

| Kind | Qwen3.8-27B | DeepSeek-V4.1-Flash |
| --- | --- | --- |
| Geocode | 93% | 100% |
| Reverse geocode | 100% | 100% |
| Routing | 83% | 83% |
| EV search | 78% | 67% |
| Place search | 89% | 100% |
| Traffic incidents | 100% | 100% |
| Refusal | 78% | 67% |

Qwen passed all 3 runs on 17 of 23 cases, DeepSeek on 20 of 23. The case-by-case table is in [`results/2026-12-13/summary.md`](results/2026-12-13/summary.md). With 69 runs one run moves a model's pass rate by about 1.4 points, so 87% and 87% is a tie. With 3 runs per case, one run moves a case's rate by 33 points: read the kinds as a guide, not a ranking.

### Right, wrong and "I don't know"

Each run falls into one of four outcomes:

- **Right:** the run passed.
- **Wrong:** the run failed for any other reason.
- **Missed "I don't know":** the run gave an answer where the tools cannot answer (the refusal cases).
- **Unnecessary "I don't know":** the run said it cannot answer where the tools can.

The counts below come from the saved transcripts and scores of December 13, 2026; no model was run again.

| Model | Runs | Right | Wrong | Missed "I don't know" | Unnecessary "I don't know" |
| --- | --- | --- | --- | --- | --- |
| `Qwen/Qwen3.8-27B` | 69 | 60 | 9 | 0 | 0 |
| `deepseek-ai/DeepSeek-V4.1-Flash-1017` | 69 | 60 | 9 | 0 | 0 |

Every run on the three refusal cases said the tools cannot answer. Five of those runs still count as wrong: they said there is no road route to Honolulu, then added a flight distance no tool returned (case R07, 2 Qwen runs and 3 DeepSeek runs). Wrong also holds three runs that stopped at the 10-turn limit with no answer (1 Qwen, 2 DeepSeek). No run refused a question the tools can answer.

## Run it on your own agent

You need Python 3.10 or later, a key for the maps MCP server you test (for the TomTom MCP Server, a free key; the [TomTom MCP Server docs](https://docs.tomtom.com/tomtom-maps-mcp/documentation/overview?utm_source=github&utm_medium=referral&utm_content=maps-mcp-agent-eval) show how to get one) and a key for any OpenAI-compatible endpoint that supports tool calling (the default is Hugging Face Inference Providers).

You can also use the TomTom MCP Server in Claude without any setup: it is listed in Claude's connector directory as [TomTom Maps](https://claude.com/marketplace/connectors/tomtom-maps). The eval connects to the same hosted server, `https://mcp.tomtom.com/maps`.

```bash
git clone https://github.com/lovedata1983-hash/maps-mcp-agent-eval.git && cd maps-mcp-agent-eval
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env    # then put TOMTOM_API_KEY and LLM_API_KEY in .env
python eval/run_agents.py --models Qwen/Qwen3.8-27B --runs 3
python eval/score.py runs/$(date +%F)
```

`run_agents.py` writes one transcript per model to `runs/<date>/`, with every tool call, its arguments and its result. The transcripts hold the provider's data, so `runs/` is in `.gitignore`. `score.py` writes `scores.csv` (one row per run, one column per check, with a note on why a check failed) and `summary.md`.

The agent loop is the plain MCP loop from [maps-mcp-agent-templates](https://github.com/lovedata1983-hash/maps-mcp-agent-templates): the MCP Python SDK plus an OpenAI-compatible client, with a short system prompt in `eval/run_agents.py`. To test your own agent, write its runs as JSONL (JSON Lines: one JSON object per line) with the same fields: `id`, `model`, `answer`, `calls` with `tool`, `args`, `is_error` and `result`, plus `reference` for the traffic cases. Then run `score.py` on them.

### Another maps MCP server

Point `TOMTOM_MCP_URL` at the other server. Change `maps_session()` in `eval/run_agents.py` for its auth. The case files name the tools by their TomTom names. Map your server's names onto them when you score:

```bash
python eval/score.py runs/other --tool-map '{"geocode": "tomtom-geocode", "directions": "tomtom-routing"}'
```

### The data cases

```bash
export DATABRICKS_HOST=https://<your-workspace>.cloud.databricks.com
export DATABRICKS_TOKEN=<a personal access token>
export DATABRICKS_WAREHOUSE_ID=<a SQL warehouse id>
python data_cases/compute_gold.py --build \
  --stats <your Traffic Stats catalog.schema> \
  --volumes <your Traffic Volumes catalog.schema> \
  --target <a catalog.schema you can write to>
```

`--build` runs the SQL in [`data_cases/sql/`](data_cases/sql/): a copy of the road segments in the Los Angeles box, one row per segment, day type and local hour for the week of Monday, September 8, 2025 (change it with `--monday`) and an optional table function `road_context` an agent can call as a tool. The script then resolves each case: the segments of the named road in the asked direction within about 490 feet of the cross street. The gold answer is the range of values over those segments. A case whose road and cross street do not meet in your data is marked `dropped` with the reason. The gold file goes to `gold/`, which is in `.gitignore`.

To run agents on the data cases, expose your data through an MCP server and set `DATA_MCP_URL` (and `DATA_MCP_TOKEN`). Its tools are added next to the maps tools. Then score with the gold file:

```bash
python eval/run_agents.py --cases cases/data_cases.json --runs 3
python eval/score.py runs/$(date +%F) --cases cases/data_cases.json --gold gold/data_gold.csv
```

We computed the gold answers this way on December 13, 2026: all 42 cases resolved and none was dropped. We have not yet run agents on the data cases.

### Limits

- The live answers change: traffic, travel times and the list of chargers move by the minute, so two runs of the same model differ. The checks use tolerances and reference calls for that reason.
- A road distance within 25% of an OpenStreetMap route is a wide band. It catches kilometers reported as miles, straight-line guesses and wrong endpoints, not small route differences.
- The grounded check reads numbers with units and listed names. It does not judge claims written in words only.
- The tool and args checks name the TomTom tools. For another server, use `--tool-map`.
- Case P03 now asks for coffee shops within 0.3 mile of the route. The run of December 13, 2026 asked for the same corridor in meters; the scorer's limit is unchanged.
- Results are for two models, one agent loop and one system prompt. Your agent can do better or worse.

## Documentation and related resources

- [TomTom Maps MCP server documentation](https://docs.tomtom.com/tomtom-maps-mcp/documentation/overview?utm_source=github&utm_medium=referral&utm_content=maps-mcp-agent-eval)
- [Model Context Protocol documentation](https://modelcontextprotocol.io/docs/getting-started/intro)
- [maps-mcp-agent-templates: starter agents with maps tools](https://github.com/lovedata1983-hash/maps-mcp-agent-templates)

## License

Code is Apache-2.0. The case files are CC-BY-4.0. The reference values are derived from OpenStreetMap, (c) OpenStreetMap contributors, ODbL 1.0. See [LICENSE](LICENSE) and [DATA_LICENSE.md](DATA_LICENSE.md).
