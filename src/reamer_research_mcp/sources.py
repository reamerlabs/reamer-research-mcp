"""Spec data sources for MCP clients: bars from any vendor's REST API.

The agent writes sources/<id>.json in the working directory (source_spec
gives the format), test_source checks a short range, and fetch_bars
downloads verified sources into data/, one CSV per symbol. The rules live in
rest_source.py, shared with the Reamer Research app: GET over HTTPS only, no
redirects, a key sent only to the host it was set for, a cap on requests.

Keys come from this server's environment, REAMER_SOURCE_<ID>_KEY with
REAMER_SOURCE_<ID>_HOST, or from the app's keychain entry when keyring is
installed. REAMER_SOURCE_MAX_REQUESTS sets the cap (default 100, at most
2000). Inside the app these tools are left out: its own bridge offers them,
with its consent cards and Data sources dialog.
"""
import csv
import datetime
import os
import re
from pathlib import Path

APP_SERVICE = 'reamer-research-gui'


def in_app():
    return ' in the Reamer Research app' in (os.environ.get('REAMER_MCP_CLIENT') or '')


def _rs():
    from . import rest_source   # numpy only when a source tool is used
    return rest_source


def root():
    return Path.cwd()


def max_requests():
    rs = _rs()
    try:
        n = int(os.environ.get('REAMER_SOURCE_MAX_REQUESTS') or rs.DEFAULT_MAX_REQUESTS)
    except ValueError:
        n = rs.DEFAULT_MAX_REQUESTS
    return max(1, min(n, rs.MAX_REQUESTS_LIMIT))


def source_key(sid):
    """(key, host) for a spec source, or (None, None)."""
    rs = _rs()
    env = re.sub(r'[^A-Z0-9]', '_', sid.upper())
    key = (os.environ.get(f'REAMER_SOURCE_{env}_KEY') or '').strip()
    if key:
        host = (os.environ.get(f'REAMER_SOURCE_{env}_HOST') or '').strip().lower() or None
        return key, host
    try:
        import keyring
        value = keyring.get_password(APP_SERVICE, rs.key_name(sid))
    except Exception:
        value = None
    return rs.unpack_key(value) if value else (None, None)


def _slug(text):
    return re.sub(r'[^A-Za-z0-9.]+', '-', str(text)).strip('-.') or 'bars'


def _iso(ts):
    return datetime.datetime.fromtimestamp(int(ts), tz=datetime.timezone.utc) \
        .isoformat().replace('+00:00', 'Z')


def write_csv(bars, path):
    """Date, Time (UTC), Open, High, Low, Close, Volume, plus Notional and
    Tick_count when the vendor supplied them: the CSV the engine reads."""
    import numpy as np
    has_notional = bool(len(bars)) and bool(np.any(bars['notional'] != 0.0))
    has_ticks = bool(len(bars)) and bool(np.any(bars['tick_count'] >= 0))
    header = ['Date', 'Time', 'Open', 'High', 'Low', 'Close', 'Volume']
    header += ['Notional'] * has_notional + ['Tick_count'] * has_ticks
    tmp = Path(str(path) + '.part')
    with open(tmp, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(header)
        for b in bars:
            stamp = datetime.datetime.fromtimestamp(int(b['ts']), tz=datetime.timezone.utc)
            row = [stamp.strftime('%Y-%m-%d'), stamp.strftime('%H:%M:%S'),
                   repr(float(b['open'])), repr(float(b['high'])), repr(float(b['low'])),
                   repr(float(b['close'])), repr(float(b['volume']))]
            if has_notional:
                row.append(repr(float(b['notional'])))
            if has_ticks:
                row.append(int(b['tick_count']))
            w.writerow(row)
    os.replace(tmp, path)
    return header


def spec():
    return _rs().SPEC_REFERENCE


def test(source, symbol, timeframe, start='', end=''):
    rs = _rs()
    sid, symbol, tf = str(source or ''), str(symbol or '').strip(), str(timeframe or '').strip()
    if not symbol or tf not in rs.TF_SECONDS:
        return {'ok': False, 'error': 'symbol and timeframe (1s 1m 5m 15m 30m 1h 4h 1d 1w) '
                                      'are required'}
    saved = source_key(sid) if rs.ID.fullmatch(sid) else (None, None)
    return rs.test(root(), sid, symbol, tf, str(start or ''), str(end or ''), saved,
                   max_requests())


def fetch(source, symbols, timeframe, start, end):
    rs = _rs()
    sid = str(source or '')
    if isinstance(symbols, str):
        symbols = symbols.split(',')
    symbols = [str(s).strip() for s in symbols or [] if str(s).strip()]
    if not symbols:
        return {'ok': False, 'error': 'symbols is required, e.g. ["BTCUSDT"]'}
    if len(symbols) > 50:
        return {'ok': False, 'error': 'at most 50 symbols per request'}
    if not rs.is_custom(root(), sid):
        ids = rs.spec_ids(root())
        return {'ok': False, 'error': f'no spec source "{sid}" in sources/ (have: '
                                      f'{", ".join(ids) or "none"}); see source_spec'}
    try:
        bars, spec_ = rs.fetch(root(), sid, symbols, str(timeframe), str(start), str(end),
                               saved=source_key(sid), cap=max_requests())
    except (rs.SourceError, ValueError, OSError) as e:
        return {'ok': False, 'error': str(e)}
    out = root() / 'data'
    out.mkdir(exist_ok=True)
    files = []
    for symbol, arr in bars.items():
        name = f'{_slug(symbol)}_{timeframe}_{_slug(str(start)[:10])}_{_slug(str(end)[:10])}.csv'
        columns = write_csv(arr, out / name)
        files.append({'symbol': symbol, 'path': str(out / name), 'bars': int(len(arr)),
                      'columns': columns, 'first': _iso(arr['ts'][0]),
                      'last': _iso(arr['ts'][-1])})
    return {'ok': True, 'source': sid, 'files': files,
            'note': f'{spec_.get("name") or sid} bars through the spec in sources/{sid}.json. '
                    'Pass the paths to backtest.'}
