"""Finds the Reamer Research engine and runs backtests through it.

The engine is the reamer-py package from PyPI, a dependency of this
server, so `uvx reamer-research-mcp` installs both into one environment. Its
interpreter is found in this order:

1. REAMER_PYTHON, if set: the path of a Python that has reamer_research.
2. The interpreter running this server, where the dependency installs it.
3. python3, then python, on PATH (platforms PyPI has no engine wheel for).

Every backtest runs in a child process of that interpreter, so a strategy's
prints, a crash or an endless loop never reach the MCP connection.
"""
import ast
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

RUNNER = Path(__file__).with_name('_runner.py')
PYPI = 'https://pypi.org/project/reamer-py/'
PROBE = ('import json, sys, reamer_research as rr; '
         'print(json.dumps({"version": getattr(rr, "__version__", ""), '
         '"abi": getattr(rr, "REAMER_ABI_VERSION", None), "python": sys.executable, '
         '"defaults": {k: (list(v) if isinstance(v, tuple) else v) for k, v in rr.DEFAULTS.items()}}))')

NOT_FOUND = (
    'Reamer Research is not installed in any Python this server can find. '
    'It installs with this server on Linux x86_64, macOS on Apple Silicon '
    'and Windows x64; elsewhere it is not available. To use an existing install, '
    'run pip install reamer-py in that environment and set REAMER_PYTHON to its '
    "python (for example ~/venv/bin/python) in this MCP server's config."
)


def runs_root():
    root = os.environ.get('REAMER_MCP_RUNS')
    if root:
        return Path(root).expanduser()
    base = os.environ.get('XDG_CACHE_HOME') or Path.home() / '.cache'
    return Path(base) / 'reamer-research-mcp' / 'runs'


def _candidates():
    env = os.environ.get('REAMER_PYTHON', '').strip()
    if env:
        yield os.path.expanduser(env)
        return
    yield sys.executable
    for name in ('python3', 'python'):
        found = shutil.which(name)
        if found:
            yield found


_found = None


def _child_env():
    # UTF-8 mode, so a strategy's prints and files read the same on Windows,
    # whose default encoding is otherwise the ANSI code page.
    # Vendor keys stay out: a backtest reads files and never buys data.
    return dict({k: v for k, v in os.environ.items()
                 if not k.upper().startswith(('DATABENTO_', 'REAMER_SOURCE_'))}, PYTHONUTF8='1')


BUYS_DATA = ('This strategy file uses Databento, which bills per request. A backtest runs on files '
             'and never downloads data. Ask the user to get the data first, then pass its path.')


def buys_data(path):
    """True when a strategy file uses the Databento client or address. A check
    against mistakes, not a sandbox."""
    try:
        tree = ast.parse(Path(path).read_bytes())
    except (SyntaxError, ValueError):
        return False       # the run reports it
    for node in ast.walk(tree):
        names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
            [node.module or ''] if isinstance(node, ast.ImportFrom) else \
            [node.value] if isinstance(node, ast.Constant) and isinstance(node.value, str) else []
        if any(n == 'databento' or (n.startswith('databento.') and ' ' not in n) or
               'hist.databento.com' in n for n in names):
            return True
    return False


def find_engine(refresh=False):
    """(info dict, None) for the first interpreter with reamer_research, else (None, message)."""
    global _found
    if _found and not refresh:
        return _found, None
    tried = []
    for py in _candidates():
        if py in tried:
            continue
        tried.append(py)
        try:
            p = subprocess.run([py, '-c', PROBE], capture_output=True, encoding='utf-8',
                               errors='replace', timeout=60, env=_child_env())
        except (OSError, subprocess.TimeoutExpired):
            continue
        if p.returncode == 0 and p.stdout.strip():
            _found = json.loads(p.stdout.strip().splitlines()[-1])
            return _found, None
    return None, NOT_FOUND + f' Tried: {", ".join(tried) or "none"}.'


def new_run_dir():
    run_id = time.strftime('%Y%m%d-%H%M%S-') + uuid.uuid4().hex[:6]
    d = runs_root() / run_id
    d.mkdir(parents=True, exist_ok=False)
    return run_id, d


def run_dir(run_id):
    if not run_id or '/' in run_id or '\\' in run_id or run_id.startswith('.'):
        raise ValueError(f'unknown run_id {run_id!r}')
    d = runs_root() / run_id
    if not (d / 'spec.json').exists():
        raise ValueError(f'unknown run_id {run_id!r}; run backtest first')
    return d


def execute(d, spec, timeout_s):
    """Run the spec in d with the engine's interpreter; return the outcome dict."""
    info, err = find_engine()
    if err:
        return {'ok': False, 'error_type': 'EngineNotFound', 'error': err}
    (d / 'spec.json').write_text(json.dumps(spec, indent=1), encoding='utf-8')
    try:
        p = subprocess.run([info['python'], str(RUNNER), str(d)], capture_output=True,
                           encoding='utf-8', errors='replace', timeout=timeout_s, cwd=spec['working_dir'],
                           env=_child_env())
    except subprocess.TimeoutExpired:
        return {'ok': False, 'error_type': 'Timeout',
                'error': f'the backtest ran past {timeout_s} s and was stopped; '
                         'raise timeout_s or run fewer bars'}
    outcome_file = d / 'outcome.json'
    if not outcome_file.exists():
        return {'ok': False, 'error_type': 'RunnerFailed',
                'error': (p.stderr or p.stdout or 'no output')[-2000:]}
    outcome = json.loads(outcome_file.read_text(encoding='utf-8'))
    native = (p.stdout + p.stderr).strip()
    if native:  # lines the engine wrote straight to the process's stdout or stderr
        with open(d / 'stdout.txt', 'a', encoding='utf-8') as f:
            f.write(native + '\n')
    return outcome
