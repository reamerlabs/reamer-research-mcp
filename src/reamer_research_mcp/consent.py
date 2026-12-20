"""The person's yes before any download.

The server asks through MCP elicitation: the client shows the question to the
person, and the model cannot answer it. Anything but an explicit yes means no,
and a client that cannot ask downloads nothing. There is no setting that turns
this off. Inside the Reamer Research app the app asks with its own cards.
"""
import hashlib

from pydantic import BaseModel, Field

from . import sources

DENIED = ('The user did not approve this download, so nothing was downloaded. Do not try it '
          'again another way; say what you wanted to do and ask them.')
CANNOT_ASK = ('This client cannot show the user an approval question, so nothing was downloaded. '
              'Downloads need the user\'s approval each time. They can use a client that supports '
              'MCP elicitation, use the Reamer Research app (uv tool install reamer-research), or '
              'save the bars as CSV files themselves.')


class Approval(BaseModel):
    approve: bool = Field(title='Approve this download',
                          description='I have checked what the vendor charges for it.')


def question(source, what):
    """(message, None), or (None, error) where there is nothing to approve."""
    rs = sources._rs()
    try:
        spec, _ = rs.load(sources.root(), source)
    except rs.SourceError as e:
        return None, str(e)
    host = rs.host_of(spec)
    key = 'with your key for that host' if spec.get('key') else 'with no key'
    return (f'{what}\n\nFrom: {host}, {key}, at most {sources.max_requests()} requests.\n'
            f'Cost: unknown. This server cannot see what {host} charges. Check your plan with '
            'them first: any charge is theirs and goes to your account, not through Reamer '
            'Labs.\n\nApprove this download?'), None


async def _ask(ctx, message):
    """The person's answer: (yes, None), or (False, the request the client must
    show them). From protocol 2026-07-28 on, the tool returns the question and
    the client calls again with the answer; before that, it is asked mid-call.
    Raises where the client cannot ask."""
    if (getattr(ctx, 'protocol_version', None) or '') < '2026-07-28':
        answer = await ctx.elicit(message, Approval)
        return answer.action == 'accept' and answer.data.approve is True, None
    from mcp_types import ElicitRequest, ElicitRequestFormParams, InputRequiredResult
    caps = ctx.client_capabilities
    if caps is None or caps.elicitation is None:
        raise RuntimeError('no elicitation')
    # The key holds the question, so a yes counts for this exact download only.
    key = 'approve-' + hashlib.sha256(message.encode()).hexdigest()
    answer = (ctx.input_responses or {}).get(key)
    if answer is None:
        return False, InputRequiredResult(input_requests={key: ElicitRequest(
            params=ElicitRequestFormParams(message=message,
                                           requested_schema=Approval.model_json_schema()))})
    content = getattr(answer, 'content', None) or {}
    return getattr(answer, 'action', None) == 'accept' and content.get('approve') is True, None


async def refusal(ctx, source, what):
    """None once the person approved the download, else what the tool returns."""
    message, error = question(source, what)
    if error:
        return {'ok': False, 'error': error}
    try:
        yes, ask = await _ask(ctx, message)
    except Exception:    # no elicitation in this client or this version of mcp
        return {'ok': False, 'error': CANNOT_ASK}
    if ask is not None:
        return ask
    return None if yes else {'ok': False, 'error': DENIED}
