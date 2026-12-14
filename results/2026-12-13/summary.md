# Maps MCP agent eval: results of Sunday, December 13, 2026

Two open models ran the 23 live cases three times each on the hosted TomTom MCP Server in public preview. How to read it: each percentage is the share of runs that passed a check. Each case cell is runs passed out of runs made.

## By model

| Model | Runs | Pass | Tool | Args | Correct | Units | Grounded | Failed calls | Tool calls per run |
|---|---|---|---|---|---|---|---|---|---|
| `Qwen/Qwen3.8-27B` | 69 | 87% | 98% | 90% | 96% | 98% | 94% | 5% | 2.9 |
| `deepseek-ai/DeepSeek-V4.1-Flash-1017` | 69 | 87% | 97% | 90% | 96% | 96% | 93% | 4% | 2.8 |

With 69 runs one run moves a model's pass rate by about 1.4 points, so 87% and 87% is a tie.

## By kind of case

| Kind | Qwen3.8-27B | DeepSeek-V4.1-Flash |
|---|---|---|
| Geocode | 93% | 100% |
| Reverse geocode | 100% | 100% |
| Routing | 83% | 83% |
| EV search | 78% | 67% |
| Place search | 89% | 100% |
| Traffic incidents | 100% | 100% |
| Refusal | 78% | 67% |

## By case

| Case | Kind | Qwen3.8-27B | DeepSeek-V4.1-Flash |
|---|---|---|---|
| G01 | Geocode | 3/3 | 3/3 |
| G02 | Geocode | 3/3 | 3/3 |
| G03 | Geocode | 3/3 | 3/3 |
| G04 | Geocode | 3/3 | 3/3 |
| G05 | Geocode | 2/3 | 3/3 |
| G06 | Reverse geocode | 3/3 | 3/3 |
| R01 | Routing | 3/3 | 3/3 |
| R02 | Routing | 3/3 | 3/3 |
| R03 | Routing | 3/3 | 3/3 |
| R04 | Routing | 3/3 | 3/3 |
| R05 | Routing | 0/3 | 0/3 |
| R06 | Routing | 3/3 | 3/3 |
| R07 | Refusal | 1/3 | 0/3 |
| E01 | EV search | 2/3 | 3/3 |
| E02 | EV search | 2/3 | 0/3 |
| E03 | EV search | 3/3 | 3/3 |
| E04 | Refusal | 3/3 | 3/3 |
| P01 | Place search | 3/3 | 3/3 |
| P02 | Place search | 3/3 | 3/3 |
| P03 | Place search | 2/3 | 3/3 |
| T01 | Traffic incidents | 3/3 | 3/3 |
| T02 | Traffic incidents | 3/3 | 3/3 |
| T03 | Refusal | 3/3 | 3/3 |
