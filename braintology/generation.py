import json
import os
from urllib.error import URLError

from .providers import OLLAMA_URL, post_json, provider_settings


class GenerationUnavailable(RuntimeError):
    """The configured model could not finish generation."""


class OllamaGeneration:
    def __init__(self, model="qwen3.5-4b:latest", url=OLLAMA_URL, *, timeout=120):
        self.model = model
        self.url = url.rstrip("/")
        self.timeout = timeout

    @classmethod
    def from_environment(cls):
        return cls(
            model=os.environ.get("BRAINTOLOGY_GENERATION_MODEL", "qwen3.5-4b:latest"),
            url=os.environ.get("BRAINTOLOGY_GENERATION_URL", os.environ.get("BRAINTOLOGY_OLLAMA_URL", OLLAMA_URL)),
        )

    def chat(self, messages, *, tools=None, schema=None):
        payload = {
            "model": self.model, "messages": messages, "stream": False, "think": False,
            "options": {"temperature": 0, "num_ctx": 8192},
        }
        if tools:
            payload["tools"] = tools
        if schema is not None:
            payload["format"] = schema
        try:
            message = post_json(self.url + "/api/chat", payload, timeout=self.timeout)["message"]
            if not isinstance(message, dict):
                raise ValueError
            return message
        except (URLError, OSError, ValueError, KeyError, TypeError) as error:
            raise GenerationUnavailable("The generation model could not answer. Check that the configured model is running.") from error


class OpenAICompatibleGeneration:
    """Adapt chat completions, including Gemini's compatibility endpoint."""

    def __init__(self, model, url, api_key, *, timeout=120):
        self.model = model
        self.url = url
        self.api_key = api_key
        self.timeout = timeout

    def chat(self, messages, *, tools=None, schema=None):
        try:
            payload = {"model": self.model, "messages": self._wire_messages(messages), "stream": False}
            if tools:
                payload["tools"] = tools
            if schema is not None:
                payload["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {"name": "braintology_reply", "schema": schema, "strict": False},
                }
            reply = post_json(self.url + "/chat/completions", payload, timeout=self.timeout, api_key=self.api_key)
            message = reply["choices"][0]["message"]
            if message.get("refusal"):
                raise ValueError
            result = {"role": "assistant", "content": message.get("content") or ""}
            if schema is not None:
                parsed = message.get("parsed")
                if isinstance(parsed, dict):
                    result["content"] = json.dumps(parsed)
                if not isinstance(json.loads(result["content"]), dict):
                    raise ValueError
            if message.get("tool_calls"):
                result["tool_calls"] = [
                    call for call in (self._decode_call(item) for item in message["tool_calls"]) if call is not None
                ]
            return result
        except (URLError, OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as error:
            raise GenerationUnavailable("The generation model could not return a usable reply.") from error

    @staticmethod
    def _decode_call(call):
        try:
            function = call["function"]
            arguments = function["arguments"]
            if isinstance(arguments, str):
                arguments = json.loads(arguments)
            if isinstance(arguments, dict) and isinstance(function["name"], str):
                return {**call, "function": {"name": function["name"], "arguments": arguments}}
        except (KeyError, TypeError, ValueError):
            return None

    @staticmethod
    def _wire_messages(messages):
        wire = []
        awaiting = []
        for message in messages:
            role = message["role"]
            outgoing = {"role": role}
            if "content" in message:
                outgoing["content"] = message["content"]
            if role == "assistant" and message.get("tool_calls"):
                calls = []
                for number, call in enumerate(message["tool_calls"], 1):
                    identifier = call.get("id") or f"braintology-{len(wire)}-{number}"
                    function = call["function"]
                    calls.append({**call, "id": identifier, "type": "function", "function": {
                        "name": function["name"], "arguments": json.dumps(function["arguments"], ensure_ascii=False),
                    }})
                    awaiting.append(identifier)
                outgoing["tool_calls"] = calls
            elif role == "tool":
                outgoing["tool_call_id"] = awaiting.pop(0)
            wire.append(outgoing)
        return wire


def generation_from_environment():
    provider, model, url, key = provider_settings(
        "GENERATION", local_model="qwen3.5-4b:latest",
        local_url=os.environ.get("BRAINTOLOGY_OLLAMA_URL", OLLAMA_URL),
    )
    if provider == "ollama":
        return OllamaGeneration(model, url)
    return OpenAICompatibleGeneration(model, url, key)
