from functools import lru_cache

from app.core.config import get_settings
from app.llm.base import LLMError, LLMProvider
from app.llm.mock import MockProvider
from app.llm.openai_compat import OpenAICompatProvider


@lru_cache
def get_llm() -> LLMProvider:
    s = get_settings()
    if s.llm_provider == "mock":
        return MockProvider()
    if s.llm_provider == "openai":
        return OpenAICompatProvider(s)
    raise LLMError(f"Unknown FNI_LLM_PROVIDER '{s.llm_provider}' (use 'mock' or 'openai')")
