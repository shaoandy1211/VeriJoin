"""Request-scoped OpenAI-compatible transport. No redirects, retries, proxies or logging."""
from contextlib import closing
from http.client import HTTPConnection, HTTPSConnection
import json
import os
import re
from urllib.parse import urlsplit

from verijoin.pipeline import CONFIG


def configured():
    return bool(os.getenv("MODEL") and os.getenv("OPENAI_BASE_URL"))


class Provider:
    def __init__(self, options=None):
        if options is None:
            url = os.getenv("OPENAI_BASE_URL", "")
            model = os.getenv("MODEL", "")
            key = os.getenv("OPENAI_API_KEY", "")
        else:
            if not isinstance(options, dict) or set(options) != {"url", "model", "key"}:
                raise ValueError()
            url, model, key = (options[k] for k in ("url", "model", "key"))
        if not all(isinstance(s, str) and (not s or s.isprintable()) for s in (url, model, key)):
            raise ValueError()
        uri = urlsplit(url)
        if (not model.strip() or uri.scheme not in ("http", "https") or not uri.hostname
                or uri.username is not None or uri.query or uri.fragment or "\\" in url
                or any(c.isspace() for c in url) or uri.path.startswith("//") or uri.port == 0):
            raise ValueError()
        self._uri, self._model, self._key = uri, model, key
        self._base = uri.path.rstrip("/") or "/v1"

    def _request(self, suffix, payload=None):
        cls = HTTPSConnection if self._uri.scheme == "https" else HTTPConnection
        headers = {"Content-Type": "application/json"}
        if self._key:
            headers["Authorization"] = "Bearer " + self._key
        body = None if payload is None else json.dumps(payload)
        with closing(cls(self._uri.hostname, self._uri.port, timeout=8 if not body else 60)) as conn:
            conn.request("GET" if body is None else "POST", self._base + suffix, body, headers)
            response = conn.getresponse()
            if response.status != 200:
                raise ValueError()
            return json.loads(response.read(262144))

    def test(self):
        listing = self._request("/models")
        return any(item.get("id") == self._model for item in listing["data"])

    def contains_key(self, data):
        return bool(self._key and self._key in json.dumps(data, ensure_ascii=False))

    def __call__(self, stage, messages):
        if self.contains_key(messages):
            return ""
        payload = dict(model=self._model, messages=messages, temperature=0, seed=CONFIG["seed"],
                       stream=False, max_tokens=1024 if stage == "audit" else 768)
        choice = self._request("/chat/completions", payload)["choices"][0]
        content = choice["message"]["content"]
        if choice["finish_reason"] != "stop" or not isinstance(content, str):
            return ""
        if self._key and self._key in content:
            return ""
        if re.search(r"(?i)\b(?:OPENAI_BASE_URL|OPENAI_API_KEY)\b", content):
            return ""
        return content
