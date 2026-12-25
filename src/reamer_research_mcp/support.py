"""Support: a GitHub issue or an email to Reamer Labs, drafted by the agent.

Neither tool sends anything. report_issue opens GitHub's new-issue form on
reamerlabs/reamer-research with the title and body filled in, and
email_support opens a draft in the user's own mail app. The user reads the
draft and submits it themselves.

Both append a diagnostics block: the versions, the OS and whether this
machine is licensed. It never holds the licence key, the machine id, strategy
code or data; a failed run's error and traceback are added only when the
agent passes its run_id.
"""
import json
import platform
import subprocess
import sys
import webbrowser
from urllib.parse import quote, urlencode

from . import __version__, engine

REPO = 'reamerlabs/reamer-research'
ISSUES = f'https://github.com/{REPO}/issues'
EMAIL = 'support@reamerlabs.com'
# GitHub refuses a new-issue URL much past 8 KB; many mail apps cut a mailto:
# link near 2 KB.
ISSUE_URL_LIMIT = 7500
MAILTO_LIMIT = 1900
TRACEBACK_LINES = 25
CUT = '\n\n[cut to fit the link: paste the rest here]'

LICENCE_PROBE = ('import json, reamer_research as rr\n'
                 'try:\n'
                 '    s = rr.license.status()\n'
                 '    p = [x for x in s["products"] if x.get("product") == "research"]\n'
                 '    s = p[0]["status"] if p else "missing"\n'
                 '    print(json.dumps("trial" if s == "valid" and p[0].get("tier") == "trial" else s))\n'
                 'except Exception as e:\n'
                 '    print(json.dumps("unknown (" + type(e).__name__ + ")"))\n')


def _licence(python):
    try:
        p = subprocess.run([python, '-c', LICENCE_PROBE], capture_output=True, encoding='utf-8', errors='replace',
                           timeout=30)
        return json.loads(p.stdout.strip().splitlines()[-1])
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
        return 'unknown'


def _run_error(run_id):
    """A failed run's error and traceback tail, or None."""
    try:
        d = engine.run_dir(run_id)
    except ValueError:
        return None
    f = d / 'outcome.json'
    if not f.exists():
        return None
    try:
        outcome = json.loads(f.read_text(encoding='utf-8'))
    except ValueError:
        return None
    if outcome.get('ok'):
        return None
    lines = [f"{outcome.get('error_type') or 'Error'}: {outcome.get('error') or ''}"]
    tb = (outcome.get('traceback') or '').strip().splitlines()
    if tb:
        lines += ['', *tb[-TRACEBACK_LINES:]]
    return '\n'.join(lines)


def diagnostics(run_id=None, client=None):
    """The diagnostics block as a dict, the same one the drafts carry."""
    info, err = engine.find_engine()
    d = {'reamer-research-mcp': __version__,
         'engine': info['version'] if info else f'not found ({err.split(".")[0]})',
         'abi': info.get('abi') if info else None,
         'python': platform.python_version(),
         'os': f'{platform.system()} {platform.release()} {platform.machine()}',
         'licence': _licence(info['python']) if info else 'unknown'}
    if client:
        d['client'] = client
    if run_id:
        d['run_error'] = _run_error(run_id) or f'run {run_id}: no error recorded'
    return d


def _block(d):
    rows = [f'- {k}: {v}' for k, v in d.items() if k != 'run_error' and v is not None]
    text = '**Diagnostics**\n' + '\n'.join(rows)
    if d.get('run_error'):
        text += '\n\n**Run error**\n```\n' + d['run_error'] + '\n```'
    return text


def _fit(make, body, block, limit):
    """make(body + block) within limit, cutting body from its end so the
    diagnostics block always stays whole."""
    whole = lambda b: make(b.rstrip() + '\n\n' + block)
    url = whole(body)
    if len(url) <= limit:
        return url, False
    lo, hi = 0, len(body)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if len(whole(body[:mid] + CUT)) <= limit:
            lo = mid
        else:
            hi = mid - 1
    return whole(body[:lo] + CUT), True


def _open(url, open_browser):
    if not open_browser:
        return False
    try:
        return bool(webbrowser.open(url))
    except Exception:
        return False


def issue_url(title, body, run_id=None, client=None):
    make = lambda b: f'{ISSUES}/new?' + urlencode({'title': title, 'body': b})
    return _fit(make, body, _block(diagnostics(run_id, client)), ISSUE_URL_LIMIT)


def mailto_url(subject, body, run_id=None, client=None):
    make = lambda b: f'mailto:{EMAIL}?subject={quote(subject)}&body={quote(b)}'
    block = _block(diagnostics(run_id, client)).replace('**', '').replace('```\n', '').replace('\n```', '')
    return _fit(make, body, block, MAILTO_LIMIT)


def report_issue(title, body, run_id=None, client=None, open_browser=True):
    url, cut = issue_url(title, body, run_id, client)
    return {'ok': True, 'opened': _open(url, open_browser), 'url': url, 'cut': cut,
            'repository': f'https://github.com/{REPO}',
            'next': ('GitHub opened a new-issue form with this text filled in. The user reviews '
                     'it and clicks Create; it needs a GitHub account. Without one, use '
                     'email_support.')}


def email_support(subject, body, run_id=None, client=None, open_browser=True):
    url, cut = mailto_url(subject, body, run_id, client)
    return {'ok': True, 'opened': _open(url, open_browser), 'url': url, 'cut': cut,
            'to': EMAIL,
            'next': (f'A draft to {EMAIL} opened in the mail app. The user reviews it and '
                     f'sends it. If no mail app opened, they can write to {EMAIL} directly.')}
