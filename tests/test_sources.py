"""Spec sources through the MCP tools: env keys bound to a host, verification
before fetch, CSV out, and the tools left out inside the app."""
import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

KEY = 'k3y-abcdef-123456'


def _bar(i):
    t = 1717200000 + 60 * i
    return {'t': t * 1000, 'o': 100 + i / 10, 'h': 100.5 + i / 10, 'l': 99.5 + i / 10,
            'c': 100.2 + i / 10, 'v': 10 + i}


class Vendor(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if q.get('apikey') != KEY:
            body, code = {'error': f'bad key {q.get("apikey")}'}, 401
        else:
            s, e = int(q['from']), int(q['to'])
            body = {'data': [b for b in map(_bar, range(600)) if s <= b['t'] // 1000 <= e]}
            code = 200
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(raw)


@pytest.fixture
def vendor():
    srv = ThreadingHTTPServer(('127.0.0.1', 0), Vendor)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{srv.server_port}'
    srv.shutdown()


def _spec(base):
    return {'spec': 1, 'name': 'Test vendor', 'url': base + '/bars',
            'params': {'sym': '{symbol}', 'from': '{start}', 'to': '{end}'},
            'time_param': 'unix_s', 'timeframes': {'1m': '1'},
            'key': {'in': 'query', 'name': 'apikey'}, 'rows': 'data', 'layout': 'objects',
            'fields': {'time': 't', 'open': 'o', 'high': 'h', 'low': 'l', 'close': 'c',
                       'volume': 'v'},
            'time_format': 'unix_ms', 'timezone': 'UTC', 'bar_time': 'open'}


def test_env_key_host_binding_verify_and_fetch(tmp_path, monkeypatch, vendor):
    from reamer_research_mcp import sources
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'sources').mkdir()
    (tmp_path / 'sources' / 'tv.json').write_text(json.dumps(_spec(vendor)))
    monkeypatch.delenv('REAMER_SOURCE_TV_KEY', raising=False)
    import keyring.backends.null
    import keyring
    keyring.set_keyring(keyring.backends.null.Keyring())
    r = sources.test('tv', 'XYZ', '1m', '2024-06-01', '2024-06-01T02:00:00Z')
    assert not r['ok'] and 'REAMER_SOURCE_<ID>_KEY' in json.dumps(r)
    assert not sources.fetch('tv', ['XYZ'], '1m', '2024-06-01', '2024-06-01T02:00:00Z')['ok']
    monkeypatch.setenv('REAMER_SOURCE_TV_KEY', KEY)
    monkeypatch.setenv('REAMER_SOURCE_TV_HOST', 'evil.example')
    r = sources.test('tv', 'XYZ', '1m', '2024-06-01', '2024-06-01T02:00:00Z')
    assert not r['ok'] and 'evil.example' in json.dumps(r) and KEY not in json.dumps(r)
    monkeypatch.setenv('REAMER_SOURCE_TV_HOST', '127.0.0.1')
    r = sources.test('tv', 'XYZ', '1m', '2024-06-01', '2024-06-01T02:00:00Z')
    assert r['ok'] and r['verified'], r
    out = sources.fetch('tv', ['XYZ'], '1m', '2024-06-01', '2024-06-01T02:00:00Z')
    assert out['ok'] and out['files'][0]['bars'] == 120
    lines = open(out['files'][0]['path']).read().splitlines()
    assert lines[0] == 'Date,Time,Open,High,Low,Close,Volume' and len(lines) == 121
    spec = json.loads((tmp_path / 'sources' / 'tv.json').read_text())
    spec['name'] = 'edited'
    (tmp_path / 'sources' / 'tv.json').write_text(json.dumps(spec))
    assert 'test_source' in sources.fetch('tv', ['XYZ'], '1m', '2024-06-01', '2024-06-02')['error']
    monkeypatch.setenv('REAMER_SOURCE_MAX_REQUESTS', '99999')
    assert sources.max_requests() == 2000


def test_tools_left_out_inside_the_app(monkeypatch):
    import importlib
    from reamer_research_mcp import server
    names = {t.name for t in asyncio.run(server.server.list_tools())}
    assert {'source_spec', 'test_source', 'fetch_bars'} <= names
    monkeypatch.setenv('REAMER_MCP_CLIENT', 'Claude Code in the Reamer Research app 5.7.0')
    names = {t.name for t in asyncio.run(importlib.reload(server).server.list_tools())}
    assert not {'source_spec', 'test_source', 'fetch_bars'} & names and 'backtest' in names
    monkeypatch.delenv('REAMER_MCP_CLIENT')
    importlib.reload(server)


class Asked:
    """An MCP client that answers the server's question with one fixed answer."""

    def __init__(self, action='accept', approve=True):
        self.action, self.approve, self.messages = action, approve, []

    async def __call__(self, ctx, params):
        from mcp.types import ElicitResult
        self.messages.append(params.message)
        return ElicitResult(action=self.action,
                            content={'approve': self.approve} if self.action == 'accept' else None)


def _call(tool, args, asked, **kw):
    from reamer_research_mcp.server import server
    try:
        from mcp import Client    # mcp 2.x
    except ImportError:
        from mcp.shared.memory import create_connected_server_and_client_session

        def Client(srv, **kw):
            return create_connected_server_and_client_session(srv._mcp_server, **kw)

    async def go():
        async with Client(server, elicitation_callback=asked, **kw) as c:
            return json.loads((await c.call_tool(tool, args)).content[0].text)
    return asyncio.run(go())


FETCH = {'source': 'tv', 'symbols': ['XYZ'], 'timeframe': '1m', 'start': '2024-06-01',
         'end': '2024-06-02'}
TEST = {'source': 'tv', 'symbol': 'XYZ', 'timeframe': '1m'}


@pytest.fixture
def calls(tmp_path, monkeypatch):
    """A written spec, and sources.test/fetch replaced by a list of calls."""
    from reamer_research_mcp import sources
    monkeypatch.chdir(tmp_path)
    (tmp_path / 'sources').mkdir()
    (tmp_path / 'sources' / 'tv.json').write_text(json.dumps(_spec('https://api.vendor.example')))
    got = []
    for name in ('test', 'fetch'):
        monkeypatch.setattr(sources, name, lambda *a, n=name: got.append(n) or {'ok': True})
    return got


@pytest.mark.parametrize('tool, args', [('fetch_bars', FETCH), ('test_source', TEST)])
def test_every_download_asks_the_person(calls, tool, args):
    for asked in (Asked('decline'), Asked('cancel'), Asked(approve=False), None):
        out = _call(tool, args, asked)
        assert not out['ok'] and 'nothing was downloaded' in out['error'] and calls == []
    assert 'cannot show the user' in out['error']      # None: a client with no elicitation
    asked = Asked()
    for n in (1, 2):                                    # no yes carries over to the next
        assert _call(tool, args, asked)['ok']
        assert len(calls) == len(asked.messages) == n
    for text in ('XYZ', 'api.vendor.example', 'with your key', 'at most 100 requests',
                 'Cost: unknown', 'goes to your account'):
        assert text in asked.messages[0]


@pytest.mark.parametrize('answer, ok', [(Asked(), True), (Asked('decline'), False), (None, False)])
def test_the_older_protocol_asks_too(calls, answer, ok):
    pytest.importorskip('mcp.server.mcpserver', reason='mcp 1.x has only the older protocol')
    assert _call('fetch_bars', FETCH, answer, mode='legacy')['ok'] is ok
    assert len(calls) == ok


def test_a_yes_counts_for_one_exact_download(calls):
    from types import SimpleNamespace
    from reamer_research_mcp import consent
    pytest.importorskip('mcp_types')
    ctx = SimpleNamespace(protocol_version='2026-07-28', input_responses=None,
                          client_capabilities=SimpleNamespace(elicitation=object()))
    asked = asyncio.run(consent.refusal(ctx, 'tv', 'Download one day.'))
    key, = asked.input_requests
    ctx.input_responses = {key: SimpleNamespace(action='accept', content={'approve': True})}
    assert asyncio.run(consent.refusal(ctx, 'tv', 'Download one day.')) is None
    again = asyncio.run(consent.refusal(ctx, 'tv', 'Download ten years.'))
    assert list(again.input_requests) != [key]


def test_a_wrong_source_is_refused_without_asking(calls):
    asked = Asked()
    assert 'source_spec' in _call('fetch_bars', dict(FETCH, source='none'), asked)['error']
    assert asked.messages == [] and calls == []


def test_backtests_never_buy_data(tmp_path, monkeypatch):
    from reamer_research_mcp import engine
    from reamer_research_mcp.server import backtest
    monkeypatch.setenv('DATABENTO_API_KEY', 'x')
    monkeypatch.setenv('REAMER_SOURCE_TV_KEY', 'x')
    assert not any('DATABENTO' in k or 'REAMER_SOURCE' in k for k in engine._child_env())
    f = tmp_path / 's.py'
    for code in ('import databento as db', 'from databento import Historical',
                 'import importlib\nimportlib.import_module("databento")',
                 'U = "https://hist.databento.com/v0"'):
        f.write_text(code)
        assert backtest(str(f), 'none.csv')['error'] == engine.BUYS_DATA
    f.write_text('"""Bars from databento."""\ndef on_bar(data): pass')
    assert not engine.buys_data(f)
