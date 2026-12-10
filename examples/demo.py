"""Make a few real Claude calls through the instrumented client and watch them
appear in the dashboard (http://localhost:3000/traces).

Needs credentials:  ant auth login   # or set ANTHROPIC_API_KEY
Run:                python examples/demo.py
"""

import anthropic

import llmobs

client = llmobs.instrument(anthropic.Anthropic(), project="demo", prompt_version="v1")
MODEL = "claude-opus-5-5"
SYSTEM = "You are a concise assistant. Answer in at most three sentences."

# 1. A single call: becomes its own one-span trace.
msg = client.messages.create(
    model=MODEL,
    max_tokens=16000,
    system=SYSTEM,
    messages=[{"role": "user", "content": "What is prompt caching and when does it help?"}],
    llmobs_name="single-question",
)
print(next(b.text for b in msg.content if b.type == "text"), "\n")

# 2. A small pipeline grouped into one trace, with a non-LLM step and a streamed call.
with llmobs.trace("research-and-summarise", user_id="demo-user", metadata={"source": "examples/demo.py"}):
    with llmobs.span("lookup-notes") as step:
        notes = "Observability for LLM apps tracks cost, latency, time to first token, errors and output quality."
        step["output"] = notes

    outline = client.messages.create(
        model=MODEL,
        max_tokens=16000,
        system=SYSTEM,
        messages=[{"role": "user", "content": f"List three metrics worth alerting on, given these notes: {notes}"}],
        llmobs_name="outline",
    )
    outline_text = next(b.text for b in outline.content if b.type == "text")

    with client.messages.stream(
        model=MODEL,
        max_tokens=64000,
        system=SYSTEM,
        messages=[{"role": "user", "content": f"Turn this into a one-paragraph summary for a team lead:\n{outline_text}"}],
        llmobs_name="summary",
    ) as stream:
        for text in stream.text_stream:
            print(text, end="", flush=True)
    print()

llmobs.flush()
print("\nSent. Open http://localhost:3000/traces and filter by project 'demo'.")
