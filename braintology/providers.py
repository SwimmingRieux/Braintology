"""Shared configuration and transport for model providers."""

import json
import os
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener


OLLAMA_URL = "http://127.0.0.1:11434"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
PROVIDERS = ("ollama", "gemini", "openai-compatible")


def provider_settings(kind, *, local_model, local_url):
    prefix = f"BRAINTOLOGY_{kind}"
    provider = os.environ.get(prefix + "_PROVIDER", "ollama")
    if provider not in PROVIDERS:
        raise ValueError(f"{prefix}_PROVIDER must be ollama, gemini, or openai-compatible.")
    model = os.environ.get(prefix + "_MODEL", local_model if provider == "ollama" else "")
    if not model.strip():
        raise ValueError(f"Set {prefix}_MODEL for the configured provider.")
    default_url = local_url if provider == "ollama" else GEMINI_URL if provider == "gemini" else ""
    url = os.environ.get(prefix + "_URL", default_url).rstrip("/")
    try:
        parts = urlsplit(url)
        valid = parts.scheme in ("http", "https") and parts.hostname and not (
            parts.username is not None or parts.password is not None or parts.query or parts.fragment
        )
        _ = parts.port
    except ValueError:
        valid = False
    if not valid:
        raise ValueError(f"{prefix}_URL must be an HTTP(S) base URL without credentials or URL parameters.")
    api_key = os.environ.get(prefix + "_API_KEY", "") if provider != "ollama" else ""
    if provider == "gemini" and not api_key.strip():
        raise ValueError(f"Set {prefix}_API_KEY for Gemini.")
    return provider, model, url, api_key


def post_json(url, payload, *, timeout, api_key=""):
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = Request(url, headers=headers, data=json.dumps(payload).encode())
    with build_opener(ProxyHandler({})).open(request, timeout=timeout) as response:
        return json.load(response)
