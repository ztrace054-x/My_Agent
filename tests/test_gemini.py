import io
import json
from email.message import Message
from unittest.mock import Mock, patch

import pytest
from app.conversation.providers import Gemini, GroqFree, InvalidProfile, Control, ProviderFailure, configured_provider
from test_conversation_engine import ConversationAPI


def test_selection_and_secret_isolation():
    with patch.dict('os.environ', {'MY_AGENT_PROVIDER':'Gemini', 'GEMINI_API_KEY':'synthetic-gemini', 'GROQ_API_KEY':'synthetic-groq', 'MY_AGENT_BASE_URL':'https://example.invalid'}, clear=True):
        p = configured_provider()
    assert isinstance(p, Gemini)
    assert p.config.key == 'synthetic-gemini'
    assert p.config.base == 'https://generativelanguage.googleapis.com/v1beta/openai'
    assert 'synthetic-gemini' not in repr(p.config)
    with patch.dict('os.environ', {}, clear=True):
        assert isinstance(configured_provider(), Gemini)
    with patch.dict('os.environ', {'MY_AGENT_PROVIDER':'typo'}, clear=True):
        assert isinstance(configured_provider(), InvalidProfile)
    with patch.dict('os.environ', {'MY_AGENT_PROVIDER':'Gemini', 'MY_AGENT_MODEL':'openai/gpt-oss-120b'}, clear=True):
        assert isinstance(configured_provider(), InvalidProfile)
    with patch.dict('os.environ', {'MY_AGENT_PROVIDER':'Gemini','GROQ_API_KEY':'synthetic'}, clear=True):
        assert not configured_provider().configured


@pytest.mark.parametrize('status', [200, 401, 429, 302])
def test_gemini_wire_and_errors(status):
    with patch.dict('os.environ', {'GEMINI_API_KEY':'synthetic-key'}, clear=True):
        provider=Gemini(5)
    response=Mock(status=status)
    response.headers=Message(); response.headers['Content-Type']='text/event-stream'
    packet={'choices':[{'index':0,'delta':{'content':'Hello'},'finish_reason':'stop'}]}
    response.readline=io.BytesIO(('data: '+json.dumps(packet)+'\n\ndata: [DONE]\n\n').encode()).readline
    with patch('http.client.HTTPSConnection') as transport:
        conn=transport.return_value; conn.getresponse.return_value=response
        if status==200:
            assert list(provider.stream([{'role':'user','text':'Hi'}],Control()))==['Hello']
        else:
            with pytest.raises(ProviderFailure) as error:
                list(provider.stream([{'role':'user','text':'Hi'}],Control()))
            assert str(error.value) == {401: 'provider_auth', 429: 'provider_quota',
                                        302: 'provider_http_error'}[status]
        transport.assert_called_once_with('generativelanguage.googleapis.com',None,timeout=5)
        args=conn.request.call_args.args
        assert args[1]=='/v1beta/openai/chat/completions'
        assert json.loads(args[2])['messages'][1:]==[{'role':'user','content':'Hi'}]
        assert args[3]['Authorization']=='Bearer synthetic-key'
        conn.close.assert_called_once()
        if status == 429:
            with pytest.raises(ProviderFailure, match='^provider_quota$'):
                list(provider.stream([{'role':'user','text':'Hi'}],Control()))
            conn.request.assert_called_once()


class TestGeminiConsent(ConversationAPI):
    def test_gemini_requires_approval(self):
        self.server.engine.router.provider.name='Gemini'
        assert self.submit('Hi')==(403,{'error':'context_approval_required'})
        import uuid
        status,result=self.req('POST',f'conversations/{self.cid}/messages',{'text':'Hi','request_id':str(uuid.uuid4()),'approved_context':True, 'approved_provider':'Gemini'})
        assert status==202
        assert self.events(result['id'])[-1]['state']=='completed'


def test_usage_rejects_unrelated_fields_and_preserves_reported_zero():
    from app.conversation.usage import Attempt
    attempt = Attempt()
    attempt.observe({"usageMetadata": {"promptTokenCount": 32}})
    attempt.observe({"usage": {"prompt_tokens": True, "completion_tokens": -1,
                               "total_tokens": "42", "authorization": "private"}})
    assert attempt.tokens == {}
    attempt.observe({"usage": {"prompt_tokens": 0, "completion_tokens": 2}})
    attempt.observe({"choices": [], "usage": {"total_tokens": 2}})
    assert attempt.tokens == {"prompt_tokens": 0, "completion_tokens": 2, "total_tokens": 2}
