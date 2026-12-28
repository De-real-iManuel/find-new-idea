from typing import Protocol

from app.core.errors import AppError


class LLMError(AppError):
    status_code = 502
    code = "llm_error"


class LLMProvider(Protocol):
    name: str
    model: str

    def complete_json(self, task: str, system: str, prompt: str, context: dict | None = None) -> dict:
        """Return a JSON object. `task` names the schema (e.g. 'extract_projects'); `context` carries
        structured inputs for providers that do not use free text (the mock)."""
        ...
