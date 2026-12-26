"""A scripted stand-in for the LLM, so agent and safety behaviour can be tested offline."""
import json


class FakeLLM:
    """`script` is a list of steps: a string (reply text) or a list of (tool, args) calls."""
    configured = True

    def __init__(self, script):
        self.script = list(script)
        self.tools_seen: list = []
        self.prompt_tokens = self.completion_tokens = self.calls = 0

    async def stream(self, messages, tools):
        self.tools_seen = tools
        self.calls += 1
        step = self.script.pop(0)
        if callable(step):
            step = step(messages)
        if isinstance(step, str):
            yield "token", step
            yield "message", {"role": "assistant", "content": step}
        else:
            yield "message", {"role": "assistant", "content": None, "tool_calls": [
                {"id": f"c{self.calls}_{i}", "type": "function",
                 "function": {"name": name, "arguments": json.dumps(args)}}
                for i, (name, args) in enumerate(step)]}
