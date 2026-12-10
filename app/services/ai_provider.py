"""Shared OpenAI-compatible provider configuration for ExamGuard AI."""

import os

from openai import OpenAI


def get_ai_api_key(*, allow_openai_fallback: bool = True) -> str | None:
    """Prefer the mentor-provided compatible API, with optional OpenAI fallback."""
    mentor_key = (os.getenv("MENTORS_API_KEY") or "").strip()
    if mentor_key:
        return mentor_key
    if allow_openai_fallback:
        return (os.getenv("OPENAI_API_KEY") or "").strip() or None
    return None


def get_ai_model(task_setting: str | None = None) -> str:
    """Resolve the shared model, preferring the mentor-configured model."""
    mentor_model = (os.getenv("MENTORS_API_MODEL") or "").strip()
    task_model = (os.getenv(task_setting) or "").strip() if task_setting else ""
    general_model = (os.getenv("OPENAI_MODEL") or "").strip()
    return mentor_model or task_model or general_model or "gpt-4o-mini"


def create_ai_client(*, allow_openai_fallback: bool = True, timeout: float = 60.0) -> OpenAI:
    """Create the configured OpenAI-compatible client."""
    api_key = get_ai_api_key(allow_openai_fallback=allow_openai_fallback)
    if not api_key:
        raise RuntimeError(
            "AI is not configured. Set MENTORS_API_KEY or OPENAI_API_KEY in the backend environment."
        )

    options = {
        "api_key": api_key,
        "timeout": timeout,
        "max_retries": 2,
    }
    # The mentor credential and custom endpoint are a single provider config.
    if (os.getenv("MENTORS_API_KEY") or "").strip():
        base_url = (os.getenv("MENTORS_API_BASE_URL") or "").strip()
        if base_url:
            options["base_url"] = base_url
    return OpenAI(**options)
