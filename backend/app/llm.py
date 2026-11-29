"""Any OpenAI-compatible chat API; Gemini's free tier by default. Ported from udyam-digital.

The model only reads documents. It never decides: every answer is checked by the rules engine,
and when the model is down or unsure the process still runs (regex fallback or human review).
"""

import base64
import json
import os
import re
import time

import httpx

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
GEMINI_DEFAULT_MODEL = "gemini-3.5-flash-lite"
RETRY_STATUS = {429, 500, 502, 503}
RETRY_WAITS = (2.0, 4.0)
MAX_RETRY_AFTER = 6.0


def _wait(response: httpx.Response, default: float) -> float:
    try:
        return min(float(response.headers.get("retry-after", default)), MAX_RETRY_AFTER)
    except ValueError:
        return default


class LlmClient:
    def __init__(self, base_url: str, api_key: str, model: str, timeout: float = 30.0, transport=None):
        self.model = model
        self.last_error: str | None = None
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._client = httpx.Client(headers={"Authorization": f"Bearer {api_key}"}, timeout=timeout,
                                    transport=transport)

    def complete_json(self, system: str, user: str, images: list[bytes] | None = None) -> dict | None:
        content: str | list = user
        if images:
            content = [{"type": "text", "text": user}] + [
                {"type": "image_url",
                 "image_url": {"url": "data:image/png;base64," + base64.b64encode(img).decode()}}
                for img in images
            ]
        body = {
            "model": self.model,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
        }
        self.last_error = None
        text = None
        for attempt in range(len(RETRY_WAITS) + 1):
            try:
                response = self._client.post(self._url, json=body)
                if response.status_code in RETRY_STATUS and attempt < len(RETRY_WAITS):
                    time.sleep(_wait(response, RETRY_WAITS[attempt]))
                    continue
                response.raise_for_status()
                text = response.json()["choices"][0]["message"]["content"]
                break
            except httpx.HTTPStatusError as error:
                self.last_error = f"HTTP {error.response.status_code}"
                return None
            except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as error:
                self.last_error = type(error).__name__
                return None
        match = re.search(r"\{.*\}", text or "", re.DOTALL)
        if not match:
            self.last_error = "no JSON in answer"
            return None
        try:
            parsed = json.loads(match.group())
        except ValueError:
            self.last_error = "invalid JSON in answer"
            return None
        return parsed if isinstance(parsed, dict) else None


def client_from_env() -> LlmClient | None:
    if os.environ.get("VO_LLM", "on") == "off":
        return None
    base_url = os.environ.get("LLM_BASE_URL")
    api_key = os.environ.get("LLM_API_KEY")
    model = os.environ.get("LLM_MODEL")
    if base_url and api_key and model:
        return LlmClient(base_url, api_key, model)
    # In the hosted sandbox the network proxy adds the real Gemini key, so a placeholder is enough.
    return LlmClient(GEMINI_BASE_URL, os.environ.get("GEMINI_API_KEY", "placeholder"),
                     os.environ.get("GEMINI_MODEL") or GEMINI_DEFAULT_MODEL)
