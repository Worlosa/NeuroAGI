"""
P1-3 A2A ECOSYSTEM — discovery registry + OAuth2 client-credentials + rate-limit/trace.

A2A already works (kind="a2a", Agent-Card discovery, a static per-partner bearer).
What it lacked to scale to an ECOSYSTEM, this proves:

  REGISTRY  — catalog many Agent Cards; DISCOVER partners by capability/tag/skill/text;
              wire the chosen one onto the bus in one call.
  OAUTH2    — swap the static bearer for the client-credentials grant: a rotatable
              (client_id, client_secret) exchanged for a short-lived token, cached
              until just before expiry, re-fetched on expiry and on secret rotation.
              Capabilities without an `oauth` block fall back to the static token.
  RATE+TRACE— every invoke passes a per-capability rate limiter (one chatty partner
              can't starve the rest) and emits an audit span (ok/err + latency); a
              refused call is audited and raised; a broken tracer never breaks calls.

All in-process: the OAuth token fetch and card fetch are injected, so there is no
network and the assertions are exact.
"""
import asyncio

from brain import Brain, InMemoryStore
from brain.bus import RateLimitExceeded, TokenBucket
from integrations.a2a import AgentRegistry, OAuth2ClientCredentials, agent_card, skill


async def registry_part() -> None:
    reg = AgentRegistry()
    reg.add(agent_card(name="scribe", url="https://scribe.example/rpc",
                       description="speech to text",
                       skills=[skill("transcribe", "Transcribe", "audio to text",
                                     tags=["asr", "audio"])]))
    reg.add(agent_card(name="scheduler", url="https://sched.example/rpc",
                       description="calendar agent",
                       skills=[skill("book", "Book", "reserve a slot", tags=["calendar"])]))
    reg.add(agent_card(name="researcher", url="https://research.example/rpc",
                       description="web research",
                       skills=[skill("search", "Search", "search the web", tags=["web"])]))

    assert [c["name"] for c in reg.discover(tag="calendar")] == ["scheduler"]
    assert [c["name"] for c in reg.discover(skill="transcribe")] == ["scribe"]
    assert {c["name"] for c in reg.discover(q="audio")} == {"scribe"}
    assert len(reg.discover()) == 3                       # no filter -> everything

    # discover over HTTP, with the fetch injected (no network)
    async def fake_fetch(base_url):
        return agent_card(name="vision", url=base_url + "/rpc", description="image captioning",
                          skills=[skill("caption", "Caption", "describe an image",
                                        tags=["vision"])])
    await reg.add_from_url("https://vision.example", fetch=fake_fetch)
    assert [c["name"] for c in reg.discover(tag="vision")] == ["vision"]

    # wire the chosen agent onto a real bus as a kind="a2a" capability
    brain = Brain(InMemoryStore(), subject="alice")
    await reg.wire(brain.bus, "scheduler", manifest={"auth_token": "static-xyz"})
    cap = await brain.store.get_capability("scheduler")
    assert cap["kind"] == "a2a" and cap["endpoint"] == "https://sched.example/rpc"
    assert cap["manifest"]["auth_token"] == "static-xyz"
    assert cap["manifest"]["skills"][0]["id"] == "book"   # card metadata carried over


async def oauth_part() -> None:
    calls = []
    clk = [1000.0]

    async def fetch(oauth):
        calls.append(dict(oauth))
        return {"access_token": f"tok-{len(calls)}", "expires_in": 100}

    prov = OAuth2ClientCredentials(fetch=fetch, clock=lambda: clk[0], skew=30.0)
    cap = {"name": "partner", "manifest": {"oauth": {
        "token_url": "https://idp.example/token", "client_id": "cid",
        "client_secret": "s1", "scope": "recall"}}}

    assert await prov.bearer(cap) == "tok-1" and len(calls) == 1
    assert await prov.bearer(cap) == "tok-1" and len(calls) == 1   # cached, no refetch
    clk[0] = 1075.0                                                # past (expiry - skew)=1070
    assert await prov.bearer(cap) == "tok-2" and len(calls) == 2   # refreshed on expiry

    # rotating the secret forces a fresh exchange even if not expired
    cap["manifest"]["oauth"]["client_secret"] = "s2"
    assert await prov.bearer(cap) == "tok-3" and len(calls) == 3

    # a non-OAuth capability returns None -> bus falls back to the static token
    assert await prov.bearer({"manifest": {"auth_token": "static"}}) is None

    # precedence through the bus seam: OAuth wins, static is the fallback
    brain = Brain(InMemoryStore(), subject="alice")
    brain.bus.token_provider = prov
    assert await brain.bus._bearer(cap) == "tok-3"                 # oauth resolved
    assert await brain.bus._bearer({"manifest": {"auth_token": "static"}}) == "static"


async def rate_and_trace_part() -> None:
    brain = Brain(InMemoryStore(), subject="alice")
    spans = []

    async def tracer(span):
        spans.append(span)

    async def echo(action, args):
        return {"ok": True, "echo": args}

    await brain.bus.register("echo", kind="local", handler=echo,
                             manifest={"actions": {"say": {}}})
    brain.bus.tracer = tracer
    brain.bus.rate_limiter = TokenBucket(capacity=2, rate=0.0, clock=lambda: 100.0)

    assert (await brain.bus.invoke("echo", "say", {"n": 1}))["echo"] == {"n": 1}
    assert (await brain.bus.invoke("echo", "say", {"n": 2}))["echo"] == {"n": 2}
    refused = False
    try:
        await brain.bus.invoke("echo", "say", {"n": 3})           # bucket empty
    except RateLimitExceeded:
        refused = True
    assert refused, "the third rapid call must be rate-limited"

    assert len(spans) == 3
    assert [s["ok"] for s in spans] == [True, True, False]
    assert spans[2]["error"] == "rate_limited"
    assert all(s["capability"] == "echo" and "ms" in s for s in spans)

    # a broken tracer must NEVER break the call it observes
    async def boom(span):
        raise RuntimeError("tracer down")
    brain.bus.tracer = boom
    brain.bus.rate_limiter = None
    assert (await brain.bus.invoke("echo", "say", {"n": 4}))["echo"] == {"n": 4}


async def run() -> None:
    await registry_part()
    await oauth_part()
    await rate_and_trace_part()
    print("A2A-OAUTH-REGISTRY OK — discover partners by capability, OAuth2 tokens "
          "cached/rotated, per-capability rate-limit + audit trace, tracing never breaks calls")


if __name__ == "__main__":
    asyncio.run(run())
