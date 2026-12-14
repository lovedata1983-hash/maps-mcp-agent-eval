"""Run models as agents on a case file and log every tool call.

The agent loop and the MCP connection are the plain-mcp template from maps-mcp-agent-templates:
the MCP Python SDK plus any OpenAI-compatible chat completions endpoint that supports tool calling.

  python eval/run_agents.py --models Qwen/Qwen3.8-27B deepseek-ai/DeepSeek-V4.1-Flash-1017
  python eval/run_agents.py --cases cases/live_cases.json --ids R01 E01 --runs 1

Transcripts go to runs/<date>/<model>.jsonl. They hold the tool output, which is the map provider's
data, so runs/ is in .gitignore. Score them with eval/score.py.

For the data cases, set DATA_MCP_URL (and DATA_MCP_TOKEN if it needs a bearer token) to an MCP server
that exposes your own road and traffic data tools. Its tools are added next to the maps tools.
"""

import argparse
import asyncio
import json
import os
import pathlib
import re
import time
from contextlib import AsyncExitStack, asynccontextmanager

import httpx2
from dotenv import find_dotenv, load_dotenv
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client
from openai import AsyncOpenAI

load_dotenv(find_dotenv(usecwd=True))

ROOT = pathlib.Path(__file__).resolve().parents[1]

INSTRUCTIONS = (
  'You are a location assistant. Use the tools for every location fact. '
  'Never guess coordinates. Tools take positions as [longitude, latitude]. '
  'Answer in US units: miles and mph. Convert meters and seconds yourself. Keep answers short. '
  'If the tools cannot answer the question, say so.'
)
MAX_TURNS = 10
MAX_RESULT_CHARS = 2_000_000  # keep whole results: the grounded check reads them


@asynccontextmanager
async def maps_session():
  """Hosted TomTom MCP Server (default) or a local one started with npx."""
  api_key = os.environ['TOMTOM_API_KEY']
  if os.getenv('TOMTOM_MCP_MODE', 'remote') == 'local':
    server = StdioServerParameters(
      command='npx',
      args=['-y', '@tomtom-org/tomtom-mcp@latest'],
      env={**os.environ, 'TOMTOM_API_KEY': api_key, 'MCP_APPS': 'false'},
    )
    transport = stdio_client(server)
  else:
    url = os.getenv('TOMTOM_MCP_URL', 'https://mcp.tomtom.com/maps?apps=false')
    http = httpx2.AsyncClient(headers={'tomtom-api-key': api_key}, timeout=90)
    transport = streamable_http_client(url, http_client=http)
  async with transport as (read, write), ClientSession(read, write) as session:
    await session.initialize()
    yield session


@asynccontextmanager
async def data_session():
  """Optional second MCP server for the data cases, for example one over your own Databricks tables."""
  headers = {}
  if os.getenv('DATA_MCP_TOKEN'):
    headers['Authorization'] = f'Bearer {os.environ["DATA_MCP_TOKEN"]}'
  http = httpx2.AsyncClient(headers=headers, timeout=120)
  async with (
    streamable_http_client(os.environ['DATA_MCP_URL'], http_client=http) as (read, write),
    ClientSession(read, write) as session,
  ):
    await session.initialize()
    yield session


def to_openai_tool(tool):
  """MCP tool definition -> OpenAI function-calling tool definition."""
  return {
    'type': 'function',
    'function': {'name': tool.name, 'description': tool.description or '', 'parameters': tool.input_schema},
  }


def result_text(result):
  return '\n'.join(block.text for block in result.content if block.type == 'text')


def clean_answer(text):
  # Some open models put their reasoning in <think> tags inside the answer.
  return re.sub(r'<think>.*?</think>', '', text or '', flags=re.S).strip()


async def chat(llm, model, messages, tools):
  for attempt in range(5):
    try:
      return await llm.chat.completions.create(model=model, messages=messages, tools=tools)
    except Exception as error:  # Rate limits and provider hiccups: back off and retry.
      if attempt == 4:
        raise
      print(f'  retry after error: {str(error)[:120]}')
      await asyncio.sleep(5 * 2**attempt)


async def run_case(llm, model, owners, tools, case):
  messages = [{'role': 'system', 'content': INSTRUCTIONS}, {'role': 'user', 'content': case['question']}]
  calls, started = [], time.time()
  answer, error = None, None
  try:
    for _ in range(MAX_TURNS):
      message = (await chat(llm, model, messages, tools)).choices[0].message
      if not message.tool_calls:
        answer = clean_answer(message.content)
        break
      messages.append(message.model_dump(exclude_none=True))
      for call in message.tool_calls:
        name, raw = call.function.name, call.function.arguments or '{}'
        record = {'tool': name, 'raw_args': raw, 'args': None, 'is_error': False, 'result': ''}
        try:
          record['args'] = json.loads(raw)
          result = await owners[name].call_tool(name, record['args'])
          record['is_error'] = bool(getattr(result, 'is_error', False))
          text = result_text(result)
        except Exception as exc:  # Let the model see the error and try again.
          record['is_error'] = True
          text = f'Error: {exc}'
        record['result'] = text[:MAX_RESULT_CHARS]
        calls.append(record)
        messages.append({'role': 'tool', 'tool_call_id': call.id, 'content': text})
    else:
      error = f'no final answer after {MAX_TURNS} turns'
  except Exception as exc:
    error = f'{type(exc).__name__}: {exc}'[:500]
  reference = None
  if case.get('reference_call'):  # Live values change: call the tool ourselves right after the agent.
    ref = case['reference_call']
    try:
      reference = result_text(await owners[ref['tool']].call_tool(ref['tool'], ref['args']))
    except Exception as exc:
      reference = f'Error: {exc}'
  return {
    'id': case['id'],
    'kind': case['kind'],
    'question': case['question'],
    'model': model,
    'answer': answer,
    'error': error,
    'calls': calls,
    'reference': reference,
    'seconds': round(time.time() - started, 1),
    'utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
  }


async def main():
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument('--cases', default=str(ROOT / 'cases' / 'live_cases.json'))
  parser.add_argument('--models', nargs='+', default=[os.getenv('LLM_MODEL', 'Qwen/Qwen3.8-27B')])
  parser.add_argument('--ids', nargs='*', help='only these case ids')
  parser.add_argument('--runs', type=int, default=3, help='runs per case and model')
  parser.add_argument('--concurrency', type=int, default=4)
  parser.add_argument('--out', default=str(ROOT / 'runs' / time.strftime('%Y-%m-%d')))
  args = parser.parse_args()

  cases = json.loads(pathlib.Path(args.cases).read_text())['cases']
  if args.ids:
    cases = [c for c in cases if c['id'] in args.ids]
  llm = AsyncOpenAI(
    base_url=os.getenv('LLM_BASE_URL', 'https://router.huggingface.co/v1'),
    api_key=os.getenv('LLM_API_KEY') or os.getenv('HF_TOKEN'),
  )
  out = pathlib.Path(args.out)
  out.mkdir(parents=True, exist_ok=True)

  async with AsyncExitStack() as stack:
    sessions = [await stack.enter_async_context(maps_session())]
    if os.getenv('DATA_MCP_URL'):
      sessions.append(await stack.enter_async_context(data_session()))
    owners, tools = {}, []
    for session in sessions:
      for tool in (await session.list_tools()).tools:
        owners[tool.name] = session
        tools.append(to_openai_tool(tool))
    print(f'{len(tools)} tools: {", ".join(owners)}')

    gate = asyncio.Semaphore(args.concurrency)
    for model in args.models:
      path = out / (model.replace('/', '__') + '.jsonl')

      async def one(case, run, model=model, path=path):
        async with gate:
          record = await run_case(llm, model, owners, tools, case)
          record['run'] = run
          with open(path, 'a') as f:
            f.write(json.dumps(record) + '\n')
          status = 'ok' if record['answer'] else record['error']
          print(f'{model} {case["id"]} run {run}: {len(record["calls"])} calls, {record["seconds"]} s, {status}')

      await asyncio.gather(*(one(c, r) for c in cases for r in range(1, args.runs + 1)))
      print(f'wrote {path}')


if __name__ == '__main__':
  asyncio.run(main())
