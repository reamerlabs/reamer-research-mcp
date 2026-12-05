# Copied from reamer-research-gui src/reamer_research_app/rest_source.py by
# scripts/sync_rest_source.py; change it there and sync, not here.
"""Data sources described by a spec file: any vendor's REST API for bars.

The agent writes sources/<id>.json in the workspace, a description of one
vendor's bars endpoint (see SPEC_REFERENCE), and tests it with test_source.
A spec that passes every check is recorded as verified, and from then on
fetch_bars takes its id as a source like the built-in ones.

A spec is data, never code. The app makes the requests and enforces the
rails, which a spec cannot change:

- GET requests only, over HTTPS (plain HTTP only to this computer, for
  tests), and no redirects.
- The person's key for a source is saved in Data sources, bound to the host
  the spec named at that moment. The app adds it to requests to that host
  only: a spec that later points elsewhere gets no key until the person
  saves it again. The key never reaches the agent, and any reply text that
  repeats it is masked.
- A cap on requests per fetch, set by the person; a spec can only lower it.
- Every bar is checked (ordering, OHLC, volume, timeframe, timezone) on each
  fetch, not only in the test.
"""
import datetime
import hashlib
import http.client
import ipaddress
import json
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np

try:
    from reamer_research.bars import BAR_DTYPE
except ImportError:
    BAR_DTYPE = np.dtype([('ts', '<i8'), ('open', '<f8'), ('high', '<f8'), ('low', '<f8'),
                          ('close', '<f8'), ('volume', '<f8'), ('notional', '<f8'),
                          ('tick_count', '<i8')])

ID = re.compile(r'[a-z][a-z0-9_]{1,31}')
RESERVED = ('alpaca_stocks', 'alpaca_crypto', 'databento', 'mt5')
TF_SECONDS = {'1s': 1, '1m': 60, '5m': 300, '15m': 900, '30m': 1800, '1h': 3600,
              '4h': 14400, '1d': 86400, '1w': 604800}
# The default test range: enough bars to see the spacing, small enough for
# one or two requests on a free plan.
TEST_SPAN = {'1s': 3600, '1m': 4 * 86400, '5m': 5 * 86400, '15m': 10 * 86400,
             '30m': 20 * 86400, '1h': 30 * 86400, '4h': 90 * 86400, '1d': 365 * 86400,
             '1w': 3 * 365 * 86400}
PLACEHOLDERS = ('symbol', 'timeframe', 'start', 'end')
FIELDS = ('time', 'open', 'high', 'low', 'close')
OPTIONAL_FIELDS = ('volume', 'trades', 'vwap', 'notional')
LAYOUTS = ('objects', 'arrays', 'columns')
TIME_FORMATS = ('unix_s', 'unix_ms', 'unix_us', 'unix_ns', 'iso')
TIME_PARAMS = ('iso', 'date', 'unix_s', 'unix_ms')
PAGE_TYPES = ('none', 'window', 'token', 'next_url')
DEFAULT_MAX_REQUESTS = 100
# Where the person sets keys and the request cap; reamer-research-mcp's copy
# of this file (scripts/sync_rest_source.py there) replaces these two lines.
KEYS_AT = ('in the MCP server\'s environment, REAMER_SOURCE_<ID>_KEY with '
           'REAMER_SOURCE_<ID>_HOST naming the host it may go to (<ID> is the '
           'source id in capitals), or in Data sources in the Reamer Research app')
CAP_AT = 'with REAMER_SOURCE_MAX_REQUESTS in the MCP server\'s environment'
MAX_REQUESTS_LIMIT = 2000
MAX_REPLY_BYTES = 50 * 1024 * 1024
RETRIES = 4
TOP_KEYS = ('spec', 'name', 'what', 'docs', 'url', 'key', 'params', 'headers', 'time_param',
            'timeframes', 'rows', 'layout', 'fields', 'time_format', 'timezone', 'bar_time',
            'error', 'pages', 'per_minute', 'max_requests')

SPEC_REFERENCE = """\
A data source spec is sources/<id>.json in the workspace: one vendor's REST
endpoint for historical bars. <id> is lower case letters, digits and _, and
is the source name for test_source and fetch_bars.

{
  "spec": 1,
  "name": "Example Data",                  shown to the user
  "what": "US stocks, daily and intraday", what the source covers
  "docs": "https://example.com/docs/bars", the vendor's page for the endpoint
  "url": "https://api.example.com/v1/bars/{symbol}",
  "key": {"in": "header", "name": "Authorization", "prefix": "Bearer "},
                                           or {"in": "query", "name": "apikey"};
                                           leave out for an endpoint with no key
  "params": {"interval": "{timeframe}", "from": "{start}", "to": "{end}", "limit": "5000"},
  "headers": {},                           extra static headers, never a key
  "time_param": "iso",                     how {start} and {end} are written:
                                           iso, date (YYYY-MM-DD), unix_s, unix_ms,
                                           or a strftime pattern such as "%Y-%m-%d %H:%M:%S"
  "timeframes": {"1m": "1min", "1h": "1hour", "1d": "1day"},
                                           the app's timeframes (1s 1m 5m 15m 30m 1h
                                           4h 1d 1w) mapped to the vendor's own
  "rows": "data.bars",                     dot path to the bars in the reply; "" when
                                           the reply itself is the list; may hold {symbol}
  "layout": "objects",                     objects: [{"t":..,"o":..}, ..];
                                           arrays: [[t, o, h, l, c, v], ..];
                                           columns: {"t": [..], "o": [..], ..}
  "fields": {"time": "t", "open": "o", "high": "h", "low": "l", "close": "c",
             "volume": "v"},               key names, or list indexes for arrays;
                                           optional: volume, trades, vwap, notional
  "time_format": "iso",                    iso, unix_s, unix_ms, unix_us, unix_ns,
                                           or a strptime pattern
  "timezone": "UTC",                       an IANA zone for times with no offset
  "bar_time": "open",                      whether a bar's time is its open or close
  "error": {"path": "status", "equals": "error", "message": "message"},
                                           optional: how the vendor reports an error
                                           inside a 200 reply
  "pages": {"type": "window", "size": 5000},
                                           none; window (the app splits the range so
                                           each request holds at most size bars);
                                           token: {"type": "token", "next": "next_page_token",
                                           "param": "page_token"}; next_url: {"type":
                                           "next_url", "next": "next_url"} (same host only)
  "per_minute": 60,                        the vendor's rate limit
  "max_requests": 50                       optional; can only lower the user's cap
}

Placeholders {symbol}, {timeframe}, {start} and {end} work in url, params and
headers. There is no placeholder for the key: the app adds it from the key
section, with the key the user saved {KEYS_AT}. Never ask for a key in
the chat or put one in a spec.

Workflow: write the spec, run test_source with one symbol and timeframe, read
the failed checks (a failure shows the reply's shape), fix the spec, repeat.
When every check passes the source is verified and fetch_bars takes its id.
If the source needs a key, ask the user to add it {KEYS_AT} first.
""".replace('{KEYS_AT}', KEYS_AT)


class SourceError(Exception):
    pass


# ---- specs ------------------------------------------------------------------

def spec_path(root, sid):
    return Path(root) / 'sources' / f'{sid}.json'


def _verified_path(root):
    return Path(root) / '.app' / 'sources_verified.json'


def spec_ids(root):
    d = Path(root) / 'sources'
    if not d.is_dir():
        return []
    return sorted(p.stem for p in d.glob('*.json') if ID.fullmatch(p.stem)
                  and p.stem not in RESERVED)


def is_custom(root, sid):
    return bool(sid) and ID.fullmatch(sid) is not None and sid not in RESERVED \
        and spec_path(root, sid).is_file()


def _placeholders(text):
    return set(re.findall(r'\{([^{}]*)\}', text))


def _check_template(where, text, problems):
    if not isinstance(text, str):
        problems.append(f'{where} must be a string')
        return
    bad = _placeholders(text) - set(PLACEHOLDERS)
    if bad:
        problems.append(f'{where} has unknown placeholders {sorted(bad)}; only '
                        '{symbol}, {timeframe}, {start} and {end} exist')


def _local_host(host):
    if host in ('localhost',):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def validate(spec):
    """The problems with a spec, as a list of strings; empty when valid."""
    p = []
    if not isinstance(spec, dict):
        return ['the spec must be a JSON object']
    unknown = sorted(set(spec) - set(TOP_KEYS))
    if unknown:
        p.append(f'unknown keys {unknown}')
    if spec.get('spec') != 1:
        p.append('"spec" must be 1')
    for k in ('name', 'url'):
        if not isinstance(spec.get(k), str) or not spec.get(k).strip():
            p.append(f'"{k}" is required')
    url = spec.get('url') if isinstance(spec.get('url'), str) else ''
    if url:
        _check_template('url', url, p)
        u = urllib.parse.urlsplit(url.replace('{', '').replace('}', ''))
        if u.scheme == 'http' and not _local_host(u.hostname or ''):
            p.append('url must use https')
        elif u.scheme not in ('https', 'http') or not u.hostname:
            p.append('url must be an https:// address')
        if '{' in (urllib.parse.urlsplit(url).netloc or ''):
            p.append('the url host cannot hold a placeholder')
    key = spec.get('key')
    if key is not None:
        if not isinstance(key, dict) or key.get('in') not in ('header', 'query') \
                or not isinstance(key.get('name'), str) or not key.get('name'):
            p.append('"key" must be {"in": "header" or "query", "name": ...}')
        elif not isinstance(key.get('prefix', ''), str):
            p.append('"key.prefix" must be a string')
    for section in ('params', 'headers'):
        val = spec.get(section, {})
        if not isinstance(val, dict):
            p.append(f'"{section}" must be an object')
            continue
        for k, v in val.items():
            _check_template(f'{section}.{k}', v, p)
    if isinstance(spec.get('headers'), dict) and isinstance(key, dict) and \
            key.get('in') == 'header' and str(key.get('name', '')).lower() in \
            {h.lower() for h in spec['headers']}:
        p.append('headers repeats the key header; the app adds it')
    tp = spec.get('time_param', 'iso')
    if not isinstance(tp, str) or (tp not in TIME_PARAMS and '%' not in tp):
        p.append(f'"time_param" must be one of {", ".join(TIME_PARAMS)} or a strftime pattern')
    tfs = spec.get('timeframes')
    if not isinstance(tfs, dict) or not tfs:
        p.append('"timeframes" must map at least one of 1s 1m 5m 15m 30m 1h 4h 1d 1w')
    else:
        bad = sorted(set(tfs) - set(TF_SECONDS))
        if bad:
            p.append(f'timeframes {bad} are not the app\'s; use 1s 1m 5m 15m 30m 1h 4h 1d 1w')
        if not all(isinstance(v, str) and v for v in tfs.values()):
            p.append('each timeframe maps to the vendor\'s string')
    if not isinstance(spec.get('rows', ''), str):
        p.append('"rows" must be a dot path string')
    layout = spec.get('layout', 'objects')
    if layout not in LAYOUTS:
        p.append(f'"layout" must be one of {", ".join(LAYOUTS)}')
    fields = spec.get('fields')
    if not isinstance(fields, dict):
        p.append('"fields" is required')
    else:
        missing = [f for f in FIELDS if f not in fields]
        if missing:
            p.append(f'fields needs {missing}')
        extra = sorted(set(fields) - set(FIELDS) - set(OPTIONAL_FIELDS))
        if extra:
            p.append(f'unknown fields {extra}; optional ones are {", ".join(OPTIONAL_FIELDS)}')
        want = int if layout == 'arrays' else str
        if not all(isinstance(v, want) and not isinstance(v, bool) for v in fields.values()):
            p.append('fields are list indexes for arrays, key names otherwise')
        if 'vwap' in fields and 'notional' in fields:
            p.append('give vwap or notional, not both')
    tf = spec.get('time_format', 'iso')
    if not isinstance(tf, str) or (tf not in TIME_FORMATS and '%' not in tf):
        p.append(f'"time_format" must be one of {", ".join(TIME_FORMATS)} or a strptime pattern')
    tz = spec.get('timezone', 'UTC')
    try:
        _zone(tz)
    except Exception:
        p.append(f'"timezone" {tz!r} is not an IANA zone')
    if spec.get('bar_time', 'open') not in ('open', 'close'):
        p.append('"bar_time" must be open or close')
    err = spec.get('error')
    if err is not None and (not isinstance(err, dict) or not isinstance(err.get('path'), str)):
        p.append('"error" must be {"path": ..., "equals": ..., "message": ...}')
    pages = spec.get('pages', {'type': 'none'})
    if not isinstance(pages, dict) or pages.get('type') not in PAGE_TYPES:
        p.append(f'"pages.type" must be one of {", ".join(PAGE_TYPES)}')
    else:
        t = pages['type']
        if t == 'window' and not (isinstance(pages.get('size'), int) and pages['size'] > 0):
            p.append('window pages need "size", the most bars one request returns')
        if t == 'token' and not (isinstance(pages.get('next'), str) and
                                 isinstance(pages.get('param'), str)):
            p.append('token pages need "next" (dot path in the reply) and "param"')
        if t == 'next_url' and not isinstance(pages.get('next'), str):
            p.append('next_url pages need "next" (dot path in the reply)')
    for k in ('per_minute', 'max_requests'):
        v = spec.get(k)
        if v is not None and not (isinstance(v, (int, float)) and not isinstance(v, bool)
                                  and v > 0):
            p.append(f'"{k}" must be a positive number')
    return p


def load(root, sid):
    """(spec, text) for a source id, or SourceError."""
    if not ID.fullmatch(sid or '') or sid in RESERVED:
        raise SourceError(f'{sid!r} is not a spec source id')
    path = spec_path(root, sid)
    try:
        text = path.read_text(encoding='utf-8')
    except OSError:
        raise SourceError(f'no spec at sources/{sid}.json; read source_spec for the format') \
            from None
    try:
        spec = json.loads(text)
    except ValueError as e:
        raise SourceError(f'sources/{sid}.json is not valid JSON: {e}') from None
    problems = validate(spec)
    if problems:
        raise SourceError(f'sources/{sid}.json: ' + '; '.join(problems))
    return spec, text


def host_of(spec):
    return (urllib.parse.urlsplit(spec['url']).hostname or '').lower()


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def verified(root):
    try:
        return json.loads(_verified_path(root).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def is_verified(root, sid, text):
    return verified(root).get(sid, {}).get('sha256') == digest(text)


def _mark_verified(root, sid, text, symbol, timeframe):
    data = verified(root)
    data[sid] = {'sha256': digest(text), 'symbol': symbol, 'timeframe': timeframe,
                 'at': datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')}
    path = _verified_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=1), encoding='utf-8')


# ---- keys -------------------------------------------------------------------

def key_name(sid):
    return f'source_{sid}'


def pack_key(key, host):
    return json.dumps({'key': key, 'host': host})


def unpack_key(value):
    """(key, host) from a saved value, or (None, None)."""
    try:
        d = json.loads(value)
        return str(d['key']), str(d['host'])
    except (TypeError, ValueError, KeyError):
        return None, None


# ---- requests ---------------------------------------------------------------

def _zone(name):
    if name in (None, '', 'UTC', 'utc'):
        return datetime.timezone.utc
    from zoneinfo import ZoneInfo
    return ZoneInfo(name)


def _fmt_time(epoch, how):
    dt = datetime.datetime.fromtimestamp(epoch, tz=datetime.timezone.utc)
    if how == 'iso':
        return dt.strftime('%Y-%m-%dT%H:%M:%SZ')
    if how == 'date':
        return dt.strftime('%Y-%m-%d')
    if how == 'unix_s':
        return str(int(epoch))
    if how == 'unix_ms':
        return str(int(epoch) * 1000)
    return dt.strftime(how)


def _fill(text, values, quote=False):
    def sub(m):
        v = values[m.group(1)]
        return urllib.parse.quote(v, safe='') if quote else v
    return re.sub(r'\{(' + '|'.join(PLACEHOLDERS) + r')\}', sub, text)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise SourceError(f'the vendor redirected to {urllib.parse.urlsplit(newurl).hostname}; '
                          'redirects are not followed, so put the final address in url')


_opener = urllib.request.build_opener(_NoRedirect)


class Client:
    """Requests for one fetch: the key, the rate limit and the request cap."""

    def __init__(self, spec, key, cap, say=None):
        self.spec, self.key, self.cap = spec, key, cap
        self.host = host_of(spec)
        self.count = 0
        self.gap = 60.0 / float(spec['per_minute']) if spec.get('per_minute') else 0.0
        self.last = 0.0
        self.say = say or (lambda _: None)

    def mask(self, text):
        text = str(text)
        if self.key:
            text = text.replace(self.key, '****')
            text = text.replace(urllib.parse.quote(self.key, safe=''), '****')
        return text

    def get(self, url, params=None):
        u = urllib.parse.urlsplit(url)
        if (u.hostname or '').lower() != self.host:
            raise SourceError(f'the reply pointed to {u.hostname}; only {self.host} is fetched')
        if u.scheme != 'https' and not (u.scheme == 'http' and _local_host(self.host)):
            raise SourceError('only https addresses are fetched')
        query = urllib.parse.parse_qsl(u.query, keep_blank_values=True)
        query += list((params or {}).items())
        headers = {'Accept': 'application/json', 'User-Agent': 'reamer-research-app'}
        headers.update(self.spec.get('headers') or {})
        k = self.spec.get('key')
        if k:
            if not self.key:
                raise SourceError('no key')
            if k['in'] == 'header':
                headers[k['name']] = k.get('prefix', '') + self.key
            else:
                query = [(a, b) for a, b in query if a != k['name']] + [(k['name'], self.key)]
        full = urllib.parse.urlunsplit((u.scheme, u.netloc, u.path,
                                        urllib.parse.urlencode(query), ''))
        last = None
        for attempt in range(RETRIES):
            if self.count >= self.cap:
                raise SourceError(f'stopped at the cap of {self.cap} requests per fetch; ask '
                                  f'for a shorter range, or the user can raise the cap {CAP_AT}')
            wait = self.last + self.gap - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self.count += 1
            self.last = time.monotonic()
            req = urllib.request.Request(full, headers=headers, method='GET')
            try:
                with _opener.open(req, timeout=60) as resp:
                    body = resp.read(MAX_REPLY_BYTES + 1)
                if len(body) > MAX_REPLY_BYTES:
                    raise SourceError('a reply was over 50 MB; ask for a shorter range per page')
                try:
                    return json.loads(body)
                except ValueError:
                    raise SourceError('the reply is not JSON: '
                                      + self.mask(body[:300].decode('utf-8', 'replace'))) from None
            except urllib.error.HTTPError as e:
                text = self.mask(e.read(400).decode('utf-8', 'replace'))
                if e.code in (401, 403):
                    raise SourceError(f'HTTP {e.code}: the vendor refused the request ({text}). '
                                      'Check the key section, or ask the user to check the key '
                                      f'saved {KEYS_AT} and their plan.') from None
                if e.code != 429 and e.code < 500:
                    raise SourceError(f'HTTP {e.code}: {text}') from None
                last = f'HTTP {e.code}'
                after = e.headers.get('Retry-After') if e.headers else None
                pause = float(after) if after and after.isdigit() else 2.0 ** attempt
            except (urllib.error.URLError, http.client.HTTPException, OSError) as e:
                last = self.mask(f'{type(e).__name__}: {getattr(e, "reason", e)}')
                pause = 2.0 ** attempt
            if attempt + 1 < RETRIES:
                self.say(f'retrying after {last}')
                time.sleep(min(pause, 60.0))
        raise SourceError(f'the request failed after {RETRIES} attempts ({last})')


# ---- replies ----------------------------------------------------------------

def _path(obj, dotted, symbol=''):
    if not dotted:
        return obj
    for part in dotted.replace('{symbol}', symbol).split('.'):
        if isinstance(obj, dict) and part in obj:
            obj = obj[part]
        elif isinstance(obj, list) and part.lstrip('-').isdigit() and \
                -len(obj) <= int(part) < len(obj):
            obj = obj[int(part)]
        else:
            return None
    return obj


def shape(obj, depth=0, limit=1500):
    """A short picture of a reply's structure for the agent: keys, types and
    the first element of each list."""
    def walk(o, d):
        if d > 4:
            return '...'
        if isinstance(o, dict):
            return {k: walk(v, d + 1) for k, v in list(o.items())[:20]}
        if isinstance(o, list):
            return [walk(o[0], d + 1), f'... {len(o)} items'] if o else []
        if isinstance(o, str):
            return o[:40]
        return o
    text = json.dumps(walk(obj, depth), default=str)
    return text[:limit] + ('...' if len(text) > limit else '')


def _parse_time(value, spec, zone):
    fmt = spec.get('time_format', 'iso')
    if fmt in ('unix_s', 'unix_ms', 'unix_us', 'unix_ns'):
        scale = {'unix_s': 1, 'unix_ms': 1e3, 'unix_us': 1e6, 'unix_ns': 1e9}[fmt]
        v = float(value) / scale
        if not math.isfinite(v):
            raise ValueError(value)
        return int(v // 1)
    text = str(value).strip()
    if fmt == 'iso':
        text = text.replace('Z', '+00:00')
        if len(text) == 10:
            dt = datetime.datetime.fromisoformat(text + 'T00:00:00')
        else:
            core = re.sub(r'(\.\d{6})\d+', r'\1', text)
            dt = datetime.datetime.fromisoformat(core)
    else:
        dt = datetime.datetime.strptime(text, fmt)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=zone)
    return int(dt.timestamp() // 1)


def _num(v):
    if v is None or v == '':
        return float('nan')
    return float(v)


def rows_to_bars(rows, spec, tf_seconds):
    """Bars (unsorted) from the reply's rows. Raises SourceError naming the
    first row it cannot read."""
    layout = spec.get('layout', 'objects')
    f = spec['fields']
    zone = _zone(spec.get('timezone', 'UTC'))
    if layout == 'columns':
        if not isinstance(rows, dict):
            raise SourceError('layout columns needs an object of lists at rows')
        cols = {name: rows.get(key) for name, key in f.items()}
        missing = [f[n] for n, c in cols.items() if not isinstance(c, list)]
        if missing:
            raise SourceError(f'columns {missing} are not lists in the reply; it has '
                              f'{sorted(rows)[:20]}')
        n = len(cols['time'])
        rows = [{name: c[i] if i < len(c) else None for name, c in cols.items()}
                for i in range(n)]
        get = lambda r, name: r.get(name)  # noqa: E731
    elif layout == 'arrays':
        get = lambda r, name: r[f[name]] if isinstance(r, (list, tuple)) and \
            -len(r) <= f[name] < len(r) else None  # noqa: E731
    else:
        get = lambda r, name: r.get(f[name]) if isinstance(r, dict) else None  # noqa: E731
    if not isinstance(rows, list):
        raise SourceError(f'rows is a {type(rows).__name__}, not a list')
    shift = -tf_seconds if spec.get('bar_time', 'open') == 'close' else 0
    bars = np.empty(len(rows), dtype=BAR_DTYPE)
    for i, r in enumerate(rows):
        try:
            t = get(r, 'time')
            if t is None:
                raise ValueError('no time')
            ts = _parse_time(t, spec, zone) + shift
            o, h, lo, c = (_num(get(r, k)) for k in ('open', 'high', 'low', 'close'))
            v = _num(get(r, 'volume')) if 'volume' in f else 0.0
            notional = 0.0
            if 'notional' in f:
                notional = _num(get(r, 'notional'))
            elif 'vwap' in f:
                notional = _num(get(r, 'vwap')) * v
            trades = get(r, 'trades') if 'trades' in f else None
            ticks = int(float(trades)) if trades not in (None, '') else -1
        except (ValueError, TypeError, OverflowError) as e:
            raise SourceError(f'row {i} cannot be read ({e}): '
                              f'{json.dumps(r, default=str)[:300]}') from None
        bars[i] = (ts, o, h, lo, c, v, notional if math.isfinite(notional) else 0.0,
                   ticks if ticks > 0 else -1)
    return bars


def _reply_error(spec, reply, client):
    err = spec.get('error')
    if not err:
        return None
    if _path(reply, err['path']) is None:
        return None
    if 'equals' in err and _path(reply, err['path']) != err['equals']:
        return None
    msg = _path(reply, err.get('message', '')) if err.get('message') else None
    return client.mask(f'the vendor reported an error: {msg if msg is not None else reply}')[:500]


def _windows(spec, tf, start, end):
    """Request ranges. Vendors differ on whether start and end are inclusive,
    so each range reaches one bar past both of its edges: a vendor that
    excludes both ends (OKX) still returns the edge bars, and one that
    includes both returns at most size bars per window. Windows overlap, the
    repeats are dropped, and fetch trims to the asked range."""
    sec = TF_SECONDS[tf]
    pages = spec.get('pages') or {'type': 'none'}
    if pages['type'] != 'window':
        return [(start - sec, end + sec)]
    step = max(1, pages['size'] - 3) * sec
    out, s = [], start
    while s < end:
        out.append((s - sec, min(s + step, end) + sec))
        s += step
    return out


def download(spec, symbol, tf, start, end, client):
    """One symbol's bars, sorted, with identical duplicates dropped.
    Returns (bars, info)."""
    if tf not in spec['timeframes']:
        raise SourceError(f'this source has timeframes {", ".join(spec["timeframes"])}')
    pages = spec.get('pages') or {'type': 'none'}
    tp = spec.get('time_param', 'iso')
    chunks, last_reply = [], None
    for ws, we in _windows(spec, tf, start, end):
        values = {'symbol': symbol, 'timeframe': spec['timeframes'][tf],
                  'start': _fmt_time(ws, tp), 'end': _fmt_time(we, tp)}
        url = _fill(spec['url'], values, quote=True)
        params = {k: _fill(v, values) for k, v in (spec.get('params') or {}).items()}
        seen_tokens = set()
        while True:
            reply = client.get(url, params)
            last_reply = reply
            problem = _reply_error(spec, reply, client)
            if problem:
                raise SourceError(problem)
            rows = _path(reply, spec.get('rows', ''), symbol)
            if rows is None:
                raise SourceError(f'no rows at {spec.get("rows")!r}; the reply looks like '
                                  + client.mask(shape(reply)))
            bars = rows_to_bars(rows, spec, TF_SECONDS[tf])
            chunks.append(bars)
            nxt = _path(reply, pages.get('next', ''), symbol) if pages['type'] in \
                ('token', 'next_url') else None
            if not nxt or not len(bars) or nxt in seen_tokens:
                break
            seen_tokens.add(nxt)
            if pages['type'] == 'token':
                params = dict(params, **{pages['param']: str(nxt)})
            else:
                url, params = str(nxt), {}
    bars = np.concatenate(chunks) if chunks else np.empty(0, dtype=BAR_DTYPE)
    bars = bars[np.argsort(bars['ts'], kind='stable')]
    info = {'requests': client.count, 'duplicates': 0, 'conflicts': 0}
    if len(bars) > 1:
        same = bars['ts'][1:] == bars['ts'][:-1]
        if same.any():
            dup_idx = np.nonzero(same)[0] + 1
            prev = bars[dup_idx - 1]
            cur = bars[dup_idx]
            conflict = ~((prev['open'] == cur['open']) & (prev['high'] == cur['high']) &
                         (prev['low'] == cur['low']) & (prev['close'] == cur['close']))
            info['duplicates'] = int(len(dup_idx))
            info['conflicts'] = int(conflict.sum())
            bars = np.delete(bars, dup_idx)
    # keep only the asked range: vendors differ on whether the ends are inclusive
    info['outside'] = int(((bars['ts'] < start - TF_SECONDS[tf]) |
                           (bars['ts'] > end + TF_SECONDS[tf])).sum())
    info['reply_shape'] = client.mask(shape(last_reply, limit=600)) if last_reply is not None \
        else None
    return bars, info


# ---- checks -----------------------------------------------------------------

def check(bars, info, tf, start, end, now=None):
    """[{check, ok, detail}] for one symbol's bars. Hard failures have ok
    False; warnings have ok True and a warning."""
    now = now if now is not None else time.time()
    sec = TF_SECONDS[tf]
    out = []

    def add(name, ok, detail='', warn=False):
        row = {'check': name, 'ok': bool(ok), 'detail': detail}
        if warn:
            row['warning'] = True
        out.append(row)

    n = len(bars)
    add('bars returned', n > 0, f'{n} bars' if n else 'the reply held no bars for this range')
    if not n:
        return out
    prices = np.stack([bars['open'], bars['high'], bars['low'], bars['close']])
    bad = ~np.isfinite(prices).all(axis=0) | (prices <= 0).any(axis=0)
    add('prices are positive numbers', not bad.any(),
        f'{int(bad.sum())} bars with a missing, zero or negative price, first at '
        f'{_stamp(bars["ts"][np.argmax(bad)])}' if bad.any() else '')
    hi_bad = bars['high'] < np.maximum(bars['open'], bars['close'])
    lo_bad = bars['low'] > np.minimum(bars['open'], bars['close'])
    hl = hi_bad | lo_bad | (bars['high'] < bars['low'])
    add('high and low contain open and close', not hl.any(),
        f'{int(hl.sum())} bars break it, first at {_stamp(bars["ts"][np.argmax(hl)])}; check '
        'the field mapping (some vendors order arrays time, low, high, open, close)'
        if hl.any() else '')
    vol = bars['volume']
    vbad = ~np.isfinite(vol) | (vol < 0)
    add('volume is not negative', not vbad.any(),
        f'{int(vbad.sum())} bars with missing or negative volume' if vbad.any() else '')
    add('no conflicting duplicate times', info.get('conflicts', 0) == 0,
        f'{info["conflicts"]} times appear twice with different prices'
        if info.get('conflicts') else
        (f'{info["duplicates"]} identical repeats dropped' if info.get('duplicates') else ''))
    gaps = np.diff(bars['ts'])
    if len(gaps):
        smallest = int(gaps.min())
        if sec < 86400:
            ok = smallest >= sec
            detail = (f'bars {smallest}s apart, closer than {tf}; the timeframe mapping is wrong'
                      if not ok else '')
            add('spacing matches the timeframe', ok, detail)
            # 30m and longer bars may open on the session, e.g. 13:30 UTC for US
            # stocks or 03:45 UTC for NSE, so off-grid times only warn there.
            aligned = bars['ts'] % min(sec, 3600) == 0
            if not aligned.all():
                add('times sit on the timeframe grid', sec >= 1800,
                    f'{int((~aligned).sum())} bars off the {tf} grid, e.g. '
                    f'{_stamp(bars["ts"][np.argmin(aligned)])}; check time_format, timezone and '
                    'bar_time', warn=sec >= 1800)
            else:
                add('times sit on the timeframe grid', True)
            median = float(np.median(gaps))
            if median > sec * 1.5:
                add('few gaps', True, f'median spacing {int(median)}s for {tf} bars; the '
                    'market may be thin or closed for much of the range', warn=True)
        else:
            floor = 20 * 3600 if sec == 86400 else 4 * 86400
            add('spacing matches the timeframe', smallest >= floor,
                f'bars {smallest}s apart, closer than {tf}; the timeframe mapping is wrong'
                if smallest < floor else '')
    future = bars['ts'] > now + sec
    add('no bars in the future', not future.any(),
        f'last bar at {_stamp(bars["ts"][-1])} is after now; the timezone or time_format is '
        'wrong' if future.any() else '')
    outside = info.get('outside', 0)
    add('bars fall inside the asked range', outside == 0,
        f'{outside} bars outside {_stamp(start)} to {_stamp(end)}, from {_stamp(bars["ts"][0])} '
        f'to {_stamp(bars["ts"][-1])}; check time_param, the start and end params and the '
        'timezone' if outside else '')
    return out


def _stamp(ts):
    try:
        return datetime.datetime.fromtimestamp(int(ts), tz=datetime.timezone.utc) \
            .strftime('%Y-%m-%d %H:%M:%SZ')
    except (ValueError, OverflowError, OSError):
        return f'{int(ts)} (not a date: check time_format)'


def _sample(bars):
    def row(b):
        return {'time': _stamp(b['ts']), 'open': float(b['open']), 'high': float(b['high']),
                'low': float(b['low']), 'close': float(b['close']), 'volume': float(b['volume'])}
    return [row(b) for b in bars[:3]] + ([{'...': f'{len(bars) - 6} more'}] if len(bars) > 6
                                         else []) + [row(b) for b in bars[max(3, len(bars) - 3):]]


# ---- entry points -----------------------------------------------------------

def _range(tf, start, end, now=None):
    now = int(now if now is not None else time.time())
    if end:
        e = _epoch(end, 'end')
    else:
        e = now - now % 3600
    s = _epoch(start, 'start') if start else e - TEST_SPAN[tf]
    if e <= s:
        raise SourceError('end must be after start')
    return s, e


def _epoch(text, field):
    text = str(text).strip()
    try:
        if 'T' in text:
            dt = datetime.datetime.fromisoformat(text.replace('Z', '+00:00'))
        else:
            dt = datetime.datetime.fromisoformat(text + 'T00:00:00')
    except ValueError:
        raise SourceError(f'{field} must be YYYY-MM-DD or an RFC 3339 time, got {text!r}') \
            from None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return int(dt.timestamp())


def _client(spec, key, cap, say=None):
    limit = cap
    if spec.get('max_requests'):
        limit = min(limit, int(spec['max_requests']))
    return Client(spec, key, max(1, limit), say)


def resolve_key(spec, saved):
    """The key to send for a spec, given the saved (key, host); raises
    SourceError with what the user must do."""
    if not spec.get('key'):
        return None
    key, host = saved
    if not key:
        raise SourceError(f'{spec["name"]} needs a key and none is saved. Ask the user to add '
                          f'it {KEYS_AT}. Never ask for a key in the chat.')
    if host != host_of(spec):
        raise SourceError(f'the saved key for {spec["name"]} was saved for {host}, and the '
                          f'spec now points to {host_of(spec)}. The key is sent only to the '
                          f'host it was saved for: ask the user to save it again {KEYS_AT}.')
    return key


def test(root, sid, symbol, tf, start='', end='', saved=(None, None), cap=DEFAULT_MAX_REQUESTS,
         now=None):
    """Run the checks on one symbol and timeframe; mark the spec verified
    when every hard check passes. Returns the report for the agent."""
    try:
        spec, text = load(root, sid)
    except SourceError as e:
        return {'ok': False, 'source': sid, 'checks': [
            {'check': 'spec is valid', 'ok': False, 'detail': str(e)}]}
    report = {'source': sid, 'symbol': symbol, 'timeframe': tf, 'host': host_of(spec),
              'checks': [{'check': 'spec is valid', 'ok': True, 'detail': ''}]}
    try:
        if tf not in spec['timeframes']:
            raise SourceError(f'timeframe {tf} is not in the spec\'s timeframes')
        key = resolve_key(spec, saved)
        s, e = _range(tf, start, end, now)
        client = _client(spec, key, cap)
        bars, info = download(spec, symbol, tf, s, e, client)
    except SourceError as err:
        report['checks'].append({'check': 'request and reply', 'ok': False, 'detail': str(err)})
        report['ok'] = False
        return report
    report['checks'].append({'check': 'request and reply', 'ok': True,
                             'detail': f'{info["requests"]} request'
                                       + ('s' if info['requests'] != 1 else '')})
    report['checks'] += check(bars, info, tf, s, e, now)
    report['range'] = {'start': _stamp(s), 'end': _stamp(e)}
    pages = spec.get('pages') or {'type': 'none'}
    if pages['type'] != 'none' and info['requests'] < 2:
        report['checks'].append({
            'check': 'paging', 'ok': True, 'warning': True,
            'detail': 'the range fit in one request, so paging was not exercised; test again '
                      'with a longer start and end to check it'})
    report['sample'] = _sample(bars)
    report['ok'] = all(c['ok'] for c in report['checks'])
    if report['ok']:
        _mark_verified(root, sid, text, symbol, tf)
        report['verified'] = True
        report['next'] = f'fetch_bars with source "{sid}" now works.'
    else:
        report['verified'] = False
        report['reply_shape'] = info.get('reply_shape')
    return report


def fetch(root, sid, symbols, tf, start, end, saved=(None, None), cap=DEFAULT_MAX_REQUESTS,
          say=None):
    """{symbol: bars} for fetch_bars. Refuses an unverified spec, and bars
    that fail a hard check."""
    spec, text = load(root, sid)
    if not is_verified(root, sid, text):
        raise SourceError(f'sources/{sid}.json has not passed test_source since it last changed; '
                          'run test_source first')
    if tf not in spec['timeframes']:
        raise SourceError(f'{sid} timeframes are {", ".join(spec["timeframes"])}')
    key = resolve_key(spec, saved)
    s, e = _epoch(start, 'start'), _epoch(end, 'end')
    client = _client(spec, key, cap, say)
    out = {}
    for symbol in symbols:
        bars, info = download(spec, symbol, tf, s, e, client)
        failed = [c for c in check(bars, info, tf, s, e) if not c['ok']]
        if failed:
            raise SourceError(f'{symbol}: ' + '; '.join(f'{c["check"]}: {c["detail"]}'
                                                       for c in failed))
        # from start up to, not including, end: back-to-back fetches never overlap
        bars = bars[(bars['ts'] >= s) & (bars['ts'] < e)]
        if not len(bars):
            raise SourceError(f'{symbol}: no bars between {start} and {end}')
        out[symbol] = bars
    return out, spec


def describe(root):
    """The spec sources in the workspace, for data_sources and the dialog."""
    out = {}
    for sid in spec_ids(root):
        try:
            spec, text = load(root, sid)
        except SourceError as e:
            out[sid] = {'valid': False, 'problem': str(e)}
            continue
        out[sid] = {'valid': True, 'name': spec['name'], 'what': spec.get('what', ''),
                    'host': host_of(spec), 'needs_key': bool(spec.get('key')),
                    'timeframes': list(spec['timeframes']),
                    'verified': is_verified(root, sid, text)}
    return out
