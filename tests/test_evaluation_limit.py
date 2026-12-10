"""At an Evaluation Mode limit the agent asks the user, and names where to buy."""
from reamer_research_mcp import server


def test_limit_note_asks_and_names_the_app_button(monkeypatch):
    monkeypatch.setenv('REAMER_MCP_IN_APP', '1')
    r = server._failure({'error_type': 'EvaluationLimit', 'error': 'this run has 3 tickers'})
    assert 'Get Licence button' in r['note'] and 'reamerlabs.com' not in r['note']
    assert 'Do not run a smaller version until the user chooses it' in r['note']


def test_limit_note_outside_the_app_names_pricing(monkeypatch):
    monkeypatch.delenv('REAMER_MCP_IN_APP', raising=False)
    note = server._failure({'error_type': 'EvaluationLimit', 'error': 'x'})['note']
    assert 'https://reamerlabs.com/pricing' in note and 'Get Licence' not in note


def test_other_failures_carry_no_note():
    assert 'note' not in server._failure({'error_type': 'ValueError', 'error': 'x'})


def test_instructions_forbid_shrinking_a_run():
    assert 'Never shrink a run to fit on your own' in server.INSTRUCTIONS
