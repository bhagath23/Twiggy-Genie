import asyncio
import json

import httpx
import pytest

from backend.app.agent import provider as p


@pytest.fixture(autouse=True)
def reset_circuit():
    p.circuit.cache_clear()
    yield
    p.circuit.cache_clear()


def gemini(action="discover"):
    return httpx.Response(200, json={"candidates":[{"content":{"parts":[
        {"functionCall":{"name":"record_intent","args":{"action":action}}}]}}],
        "usageMetadata":{"promptTokenCount":42,"candidatesTokenCount":5}})


def groq():
    return httpx.Response(200,json={"choices":[{"message":{"tool_calls":[{"function":{
        "name":"record_intent","arguments":json.dumps({"action":"order","filters":{"quantity":1}})}}]}}],
        "usage":{"prompt_tokens":20,"completion_tokens":3}})


def exercise(handler, names=("gemini","groq"), **settings):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            return await p.resolve(http,[p.HTTPProvider(n,"openai/gpt-oss-20b" if n=="groq" else n+"-test",
                                                       n+"-credential") for n in names],
                                   "food",**({"timeout":.03,"budget":2,"retries":1,
                                             "threshold":3,"cooldown":30}|settings))
    return asyncio.run(run())


@pytest.mark.parametrize("kind", ["timeout","rate_limit","upstream"])
def test_transient_primary_retry(kind):
    count=0
    async def handler(req):
        nonlocal count
        count+=1
        assert req.url.host=="generativelanguage.googleapis.com"
        if count==1:
            if kind=="timeout":
                await asyncio.sleep(1)
            else:
                return httpx.Response(429 if kind=="rate_limit" else 503,text="private details")
        return gemini()
    intent,usage=exercise(handler)
    assert intent.action=="discover"
    assert [a["outcome"] for a in usage["attempts"]]==[kind,"ok"]
    assert "private details" not in str(usage)


def test_long_retry_after_routes_to_groq_and_opens_circuit():
    def handler(req):
        if req.url.host=="generativelanguage.googleapis.com":
            assert "authorization" not in req.headers
            return httpx.Response(429,headers={"Retry-After":"20"})
        assert req.headers["authorization"]=="Bearer groq-credential"
        assert "x-goog-api-key" not in req.headers
        body=json.loads(req.content)
        assert body["model"]=="openai/gpt-oss-20b"
        assert [tool["function"]["name"] for tool in body["tools"]]==["record_intent"]
        return groq()
    intent,usage=exercise(handler)
    assert intent.action=="order" and usage["provider"]=="groq"
    assert [a["outcome"] for a in usage["attempts"]]==["rate_limit","ok"]
    assert exercise(handler)[1]["attempts"][0]["outcome"]=="circuit_open"


def test_invalid_output_triggers_fallback():
    intent,usage=exercise(lambda req: gemini("place_order") if req.url.host.startswith("generative") else groq())
    assert intent.action=="order" and usage["attempts"][0]["outcome"]=="malformed"
    assert usage["attempts"][0]["usage"]["promptTokenCount"]==42


def test_outage_and_nonretryable_credentials():
    with pytest.raises(p.ProviderUnavailable) as error:
        exercise(lambda request: httpx.Response(503,text="sensitive provider body"))
    assert [a["http_status"] for a in error.value.attempts]==[503]*4
    assert "sensitive" not in repr(error.value.attempts)
    with pytest.raises(p.ProviderUnavailable) as error:
        exercise(lambda request: httpx.Response(401))
    assert len(error.value.attempts)==1 and error.value.attempts[0]["outcome"]=="credentials"


def test_circuit_allows_single_probe_and_ignores_late_success(monkeypatch):
    now=[0.0]
    monkeypatch.setattr(p,"monotonic",lambda:now[0])
    c=p.Circuit()
    first=c.enter()
    late=c.enter()
    assert first==late
    c.finish(first,True,1,5)
    c.finish(late,False,1,5)
    assert c.enter() is None
    now[0]=6
    probe=c.enter()
    assert probe is not None and c.enter() is None
    c.finish(probe,False,1,5)
    assert c.enter() is not None

def test_live_groq(monkeypatch):
    import os
    from dotenv import load_dotenv
    load_dotenv()
    key=os.getenv("GROQ_API_KEY")
    if not key:
        pytest.skip("No Groq credential configured")
    async def run():
        async with httpx.AsyncClient(timeout=15,trust_env=False) as client:
            try:
                intent, _ = await p.HTTPProvider("groq",os.getenv("GENIE_GROQ_MODEL","llama-3.3-70b-versatile"),
                                                key).generate(client,'{"request":"Find a vegetarian dosa"}')
            except (p.ProviderError,httpx.HTTPError) as exc:
                pytest.fail(f"Groq smoke failed: {getattr(exc,'code',type(exc).__name__)}")
        assert intent.action=="discover"
    asyncio.run(run())
