import json
import time

import httpx

from app.core.config import Settings
from app.core.logging import get_logger
from app.llm.base import LLMError

log = get_logger(__name__)


class OpenAICompatProvider:
    name = "openai"

    def __init__(self, s: Settings, sleep=time.sleep):
        if not s.llm_api_key:
            raise LLMError("LLM provider 'openai' needs FNI_LLM_API_KEY (or OPENAI_API_KEY)")
        self.s, self.model, self._sleep = s, s.llm_model, sleep
        self.url = s.llm_base_url.rstrip("/") + "/chat/completions"

    def complete_json(self, task: str, system: str, prompt: str, context: dict | None = None) -> dict:
        body = {
            "model": self.model, "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        }
        headers = {"Authorization": f"Bearer {self.s.llm_api_key}"}
        last = "unknown error"
        for attempt in range(self.s.llm_max_retries + 1):
            try:
                r = httpx.post(self.url, json=body, headers=headers, timeout=self.s.llm_timeout_seconds)
            except httpx.HTTPError as e:
                last = f"network error: {type(e).__name__}"
            else:
                if r.status_code == 200:
                    try:
                        content = r.json()["choices"][0]["message"]["content"]
                        out = json.loads(content)
                    except (KeyError, IndexError, ValueError, TypeError):
                        last = "response was not valid JSON"
                    else:
                        if isinstance(out, dict):
                            return out
                        last = "response JSON was not an object"
                elif r.status_code in (429, 500, 502, 503, 504):
                    last = f"HTTP {r.status_code}"
                    ra = r.headers.get("retry-after")
                    if ra and ra.isdigit() and attempt < self.s.llm_max_retries:
                        self._sleep(min(int(ra), 30))
                        continue
                else:  # 4xx other than 429: retrying will not help; never echo the body (may contain prompts)
                    raise LLMError(f"LLM request rejected with HTTP {r.status_code}")
            if attempt < self.s.llm_max_retries:
                self._sleep(2 ** attempt)
        log.warning("llm_failed", extra={"task": task, "reason": last})
        raise LLMError(f"LLM call failed after retries: {last}")
