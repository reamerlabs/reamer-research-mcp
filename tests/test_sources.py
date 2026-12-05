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
