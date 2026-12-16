"""Model clients. Two wire styles, one canonical message shape, no SDKs.

Canonical messages are OpenAI-shaped dicts:
    {"role": "system"|"user"|"assistant"|"tool", "content": str,
     "tool_calls": [{"id","name","arguments"}], "tool_call_id": str}
"""

import json
import os
import time
import urllib.error
import urllib.request

DEFAULT_BASE = os.environ.get("HARNESS_LLM_URL", "http://192.168.1.80:11434")
DEFAULT_MODEL = os.environ.get("HARNESS_MODEL", "gpt-oss:20b")
DEFAULT_STYLE = os.environ.get("HARNESS_LLM_STYLE", "openai")  # openai | anthropic


class Model(object):
    def __init__(self, base=None, model=None, style=None, timeout=90, api_key=None):
        self.base = (base or DEFAULT_BASE).rstrip("/")
        self.model = model or DEFAULT_MODEL
        self.style = style or DEFAULT_STYLE
        self.timeout = timeout
        self.retries = max(1, int(os.environ.get("HARNESS_LLM_RETRIES", "3") or 3))
        self.api_key = api_key or os.environ.get("HARNESS_LLM_KEY", "")

    # -- transport ---------------------------------------------------------
    def _post(self, path, body, headers):
        request = urllib.request.Request(
            self.base + path,
            data=json.dumps(body).encode(),
            headers=dict({"Content-Type": "application/json"}, **headers),
        )
        last = None
        for attempt in range(self.retries):
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    return json.load(response)
            except urllib.error.HTTPError as error:
                detail = error.read()[:400].decode("utf-8", "replace")
                last = "HTTP %s from %s: %s" % (error.code, path, detail)
                if error.code < 500 and error.code != 429:
                    break
            except Exception as error:  # connection reset, timeout
                last = "%s: %s" % (type(error).__name__, error)
            time.sleep(1.5 * (attempt + 1))
        raise RuntimeError(last or "model call failed")

    # -- canonical -> wire -------------------------------------------------
    def _openai_body(self, messages, tools):
        wire = []
        for message in messages:
            if message["role"] == "tool":
                wire.append({"role": "tool", "tool_call_id": message["tool_call_id"],
                             "content": message["content"]})
            elif message.get("tool_calls"):
                wire.append({"role": "assistant", "content": message["content"] or "",
                             "tool_calls": [
                                 {"id": call["id"], "type": "function",
                                  "function": {"name": call["name"],
                                               "arguments": json.dumps(call["arguments"])}}
                                 for call in message["tool_calls"]]})
            else:
                wire.append({"role": message["role"], "content": message["content"]})
        body = {"model": self.model, "messages": wire, "temperature": 0, "max_tokens": 900}
        if tools:
            body["tools"] = [{"type": "function", "function": tool} for tool in tools]
        return body

    def _anthropic_body(self, messages, tools):
        system = "\n".join(m["content"] for m in messages if m["role"] == "system")
        wire = []
        for message in messages:
            if message["role"] == "system":
                continue
            if message["role"] == "tool":
                wire.append({"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": message["tool_call_id"],
                     "content": message["content"]}]})
            elif message.get("tool_calls"):
                content = []
                if message["content"]:
                    content.append({"type": "text", "text": message["content"]})
                content.extend({"type": "tool_use", "id": call["id"], "name": call["name"],
                                "input": call["arguments"]} for call in message["tool_calls"])
                wire.append({"role": "assistant", "content": content})
            else:
                wire.append({"role": message["role"],
                             "content": [{"type": "text", "text": message["content"]}]})
        body = {"model": self.model, "max_tokens": 900, "temperature": 0, "messages": wire}
        if system:
            body["system"] = system
        if tools:
            body["tools"] = [{"name": t["name"], "description": t.get("description", ""),
                              "input_schema": t.get("parameters", {})} for t in tools]
        return body

    # -- wire -> canonical -------------------------------------------------
    def chat(self, messages, tools):
        """Return (assistant_message, usage_dict)."""
        if self.style == "anthropic":
            payload = self._post("/v1/messages", self._anthropic_body(messages, tools),
                                 {"anthropic-version": "2023-06-01",
                                  "x-api-key": self.api_key or "local"})
            text, calls = "", []
            for block in payload.get("content", []):
                if block.get("type") == "text":
                    text += block.get("text", "")
                elif block.get("type") == "tool_use":
                    calls.append({"id": block.get("id"), "name": block.get("name"),
                                  "arguments": block.get("input") or {}})
            usage = payload.get("usage") or {}
            return ({"role": "assistant", "content": text, "tool_calls": calls},
                    {"tokens": int(usage.get("input_tokens", 0)) +
                               int(usage.get("output_tokens", 0))})

        payload = self._post("/v1/chat/completions", self._openai_body(messages, tools),
                             {"Authorization": "Bearer " + (self.api_key or "local")})
        choice = (payload.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        calls = []
        for raw in message.get("tool_calls") or []:
            function = raw.get("function") or {}
            try:
                arguments = json.loads(function.get("arguments") or "{}")
            except ValueError:
                arguments = {"_raw": function.get("arguments")}
            calls.append({"id": raw.get("id") or "call_0", "name": function.get("name"),
                          "arguments": arguments})
        usage = payload.get("usage") or {}
        return ({"role": "assistant", "content": message.get("content") or "",
                 "tool_calls": calls},
                {"tokens": int(usage.get("total_tokens", 0) or 0)})
