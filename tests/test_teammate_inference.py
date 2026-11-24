import asyncio
import httpx
import pytest
from mcp_layer.qf_bot import teammates

@pytest.mark.parametrize('failure', ['http', 'timeout'])
def test_failure_is_reported_honestly(monkeypatch, failure):
    class Client:
        def __init__(self, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, *args, **kwargs):
            if failure == 'timeout': raise httpx.ReadTimeout('test')
            return httpx.Response(404, json={'error': 'model missing'})
    monkeypatch.setattr(teammates.httpx, 'AsyncClient', Client)
    result = asyncio.run(teammates.AriaTeammate().generate_response('hello'))
    assert 'unavailable' in result.lower()
    assert 'verified' not in result.lower()
    assert 'equilibrium' not in result.lower()

def test_model_can_use_installed_configuration(monkeypatch):
    monkeypatch.setenv('QF_BOT_MODEL', 'gemma3:4b')
    assert teammates.AriaTeammate().model == 'gemma3:4b'

def test_athena_dispatch_uses_rag_answer_and_string_sources(monkeypatch):
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "mcp_layer"))
    from mcp_layer.qf_bot import orchestrator
    monkeypatch.setattr(orchestrator, 'log_memory', lambda *a: None)
    bot = orchestrator.QFBotOrchestrator()
    monkeypatch.setattr(bot.athena, 'query_vector_store', lambda *a, **k: {'answer': 'Grounded answer', 'chunks': ['guide.md'], 'sources': ['guide.md']})
    result = asyncio.run(bot._dispatch_single_bot(bot.athena, 'question'))
    assert result['response'] == 'Grounded answer'

def test_timeout_is_logged_with_exception_type(monkeypatch, caplog):
    class Client:
        def __init__(self, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, *args, **kwargs):
            raise httpx.ReadTimeout('')
    monkeypatch.setattr(teammates.httpx, 'AsyncClient', Client)
    with caplog.at_level('WARNING', logger='qf_bot.teammates'):
        asyncio.run(teammates.AriaTeammate().generate_response('hello'))
    assert 'ReadTimeout' in caplog.text

def test_chat_transcript_is_capped():
    from mcp_layer.qf_bot import bot_server
    previous = [{'sender_type': 'USER', 'content': 'x' * 3000} for _ in range(20)]
    transcript = bot_server.build_transcript(previous)
    assert len(transcript) <= bot_server.MAX_TRANSCRIPT_CHARS
    assert bot_server.MAX_TRANSCRIPT_CHARS <= 4000
    assert transcript.endswith('x')
