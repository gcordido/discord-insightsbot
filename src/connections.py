import os
import logging
from os import environ as env
from openai import OpenAI
from dotenv import load_dotenv, find_dotenv
import asyncio
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception

logger = logging.getLogger(__name__)

DEFAULT_MAX_COMPLETION_TOKENS = 16000


def _is_retryable(exc: BaseException) -> bool:
    """Retry on 429 (rate limit) and 5xx (server errors)."""
    import httpx
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code == 429 or exc.response.status_code >= 500
    return False

def create_client() -> OpenAI:
    dotenv_path = find_dotenv()
    load_dotenv(dotenv_path, override=True)
    api_key = env.get("AZURE_OPENAI_API_KEY")
    endpoint = env.get("AZURE_OPENAI_API_BASE")
    missing = [
        v for v in (
            "AZURE_OPENAI_API_BASE", 
            "AZURE_OPENAI_API_KEY", 
        ) if not os.getenv(v)
    ]
    if missing:
        raise RuntimeError(f"Missing required environment variables: {', '.join(missing)}")

    client = OpenAI(
        api_key=api_key,
        base_url=f"{endpoint}/openai/v1",
    )

    return client

@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=2, min=4, max=60),
    retry=retry_if_exception(_is_retryable),
    before_sleep=lambda rs: logger.warning(f"Retrying API call (attempt {rs.attempt_number}): {rs.outcome.exception()}")
)
def _sync_get_response(
        client: OpenAI,
        prompt: str,
        system_message: str,
        temperature: float | None = None,
        max_completion_tokens: int = DEFAULT_MAX_COMPLETION_TOKENS,
) -> str:
    
    kwargs = dict(
        model=env.get("AZURE_OPENAI_API_MODEL"),
        max_completion_tokens=max_completion_tokens,
        messages=[
            {"role": "system", "content": system_message},
            {"role": "user", "content": prompt}
        ]
    )
    if temperature is not None:
        kwargs["temperature"] = temperature

    response = client.chat.completions.create(**kwargs)
    
    logger.debug(f"Response finish_reason: {response.choices[0].finish_reason}")
    
    message = response.choices[0].message
    
    if hasattr(message, 'refusal') and message.refusal:
        logger.warning(f"Model refused: {message.refusal}")
        return f"[Model refused to respond: {message.refusal}]"
    
    return message.content or ""

async def get_response(
        client,
        prompt,
        system_message,
        temperature: float | None = None,
        max_completion_tokens: int = DEFAULT_MAX_COMPLETION_TOKENS,
):
    return await asyncio.to_thread(
        _sync_get_response,
        client,
        prompt,
        system_message,
        temperature,
        max_completion_tokens,
    )