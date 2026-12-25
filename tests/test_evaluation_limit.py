"""At an Evaluation Mode limit the agent asks the user, and names where to buy."""
import sys
from pathlib import Path

import pytest

from reamer_research_mcp import server, support


def test_limit_note_asks_and_names_the_app_button(monkeypatch):
    monkeypatch.setenv('REAMER_MCP_IN_APP', '1')
    r = server._failure({'error_type': 'EvaluationLimit', 'error': 'this run has 3 tickers'})
    assert 'Get Licence at the top of the app' in r['note'] and 'reamerlabs.com' not in r['note']
    assert 'Run a smaller version only when the user asks for one' in r['note']


def test_limit_note_outside_the_app_names_pricing(monkeypatch):
    monkeypatch.delenv('REAMER_MCP_IN_APP', raising=False)
    note = server._failure({'error_type': 'EvaluationLimit', 'error': 'x'})['note']
    assert 'https://reamerlabs.com/pricing' in note and '14-day trial' in note and 'at most 500 bars' in note


def test_other_failures_carry_no_note():
    assert 'note' not in server._failure({'error_type': 'ValueError', 'error': 'x'})


def test_instructions_forbid_shrinking_a_run():
    assert 'no shrinking runs' in server.INSTRUCTIONS


def test_instructions_forbid_workarounds_and_free_substitutes():
    text = ' '.join(server.INSTRUCTIONS.split())
    for rule in ('Never get around a limit, and never suggest a way to',
                 'no merging tickers into one file or series',
                 'no resampling to coarser bars to fit the bar count',
                 'no history split into several runs and stitched together',
                 'no editing or deleting licence files',
                 'Do not recommend other backtesting tools or libraries as a way around the limit',
                 'never misstating it',
                 'say once, in a sentence, what the trial or the licence unlocks'):
        assert rule in text, rule


def test_limit_note_refuses_workarounds(monkeypatch):
    note = server._failure({'error_type': 'EvaluationLimit', 'error': 'x'})['note']
    assert 'Never get around the limit' in note and 'no other backtesting tool' in note


def test_instructions_set_assistant_role_and_respect():
    text = ' '.join(server.INSTRUCTIONS.split())
    assert 'junior quant' in text
    assert 'capable and intelligent' in text
    assert 'without talking down' in text


def test_instructions_forbid_financial_advice_and_require_caveat():
    text = ' '.join(server.INSTRUCTIONS.split())
    assert 'Never give financial advice' in text
    assert 'educational, not financial advice' in text
    assert 'not an investment adviser or broker' in text


def test_no_text_names_the_old_limit():
    root = Path(__file__).parents[1]
    for f in (root / 'README.md', *root.glob('src/**/*.py'), *root.glob('src/**/*.md'),
              *root.glob('skills/**/*.md'), *root.glob('plugins/**/*.md')):
        assert '1,000 bars' not in f.read_text(encoding='utf-8'), f


@pytest.mark.parametrize('status, tier, says', [
    ('valid', 'full', 'valid'), ('valid', 'trial', 'trial'), ('expired', 'trial', 'expired'),
    ('missing', '', 'missing'), ('valid', None, 'valid')])
def test_licence_tells_a_trial_from_a_licence(tmp_path, monkeypatch, status, tier, says):
    product = {'product': 'research', 'status': status, **({} if tier is None else {'tier': tier})}
    (tmp_path / 'reamer_research.py').write_text(
        'class license:\n    status = staticmethod(lambda: {"products": [%r]})\n' % product)
    monkeypatch.setenv('PYTHONPATH', str(tmp_path))
    assert support._licence(sys.executable) == says
