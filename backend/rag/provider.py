from fastapi import HTTPException

from core.config import settings


def require_google_api_key() -> str:
    """Return the configured Google API key or raise a safe config error.

    The key is never validated by prefix, length, or regex: Google's Gemini
    API is the sole authority on whether a key is valid. A blank/whitespace
    key is a server misconfiguration and surfaces as a generic 503 without
    exposing the key or any provider payload.
    """
    key = (settings.GOOGLE_API_KEY or "").strip()
    if not key:
        raise HTTPException(
            status_code=503, detail="RAG provider is not configured"
        )
    return key