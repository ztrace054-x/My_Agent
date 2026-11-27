from unittest.mock import patch,Mock
import pytest
from app.conversation.providers import GroqFree,ProviderFailure,Control

def test_free_gate_and_quota(tmp_path):
    with patch.dict("os.environ",{"XDG_STATE_HOME":str(tmp_path),"MY_AGENT_GROQ_FREE_CONFIRMED":"no"}):
        p=GroqFree(5)
    with pytest.raises(ProviderFailure,match="confirm_free_plan"):
        list(p.stream([],Control()))
    response=Mock(status=429)
    response.getheader=lambda name: {"retry-after":"30"}.get(name)
    with pytest.raises(ProviderFailure,match="groq_quota_stop"):
        p.observe_headers(response)
    p.confirmed=True
    with pytest.raises(ProviderFailure,match="groq_quota_stop"):
        list(p.stream([],Control()))
    assert p.metrics["retry-after"]==30

def test_groq_usage():
    p=GroqFree(5)
    p.observe_usage({"x_groq":{"usage":{"prompt_tokens":7,"completion_tokens":4,"total_tokens":11}}})
    assert p.metrics["total_tokens"]==11
