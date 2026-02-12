import os
import logging
from os import environ as env
from openai import AzureOpenAI
from dotenv import load_dotenv, find_dotenv
import asyncio
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception

logger = logging.getLogger(__name__)

def _is_retryable(exc: BaseException) -> bool:
    """Retry on 429 (rate limit) and 5xx (server errors)."""
    import httpx
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code == 429 or exc.response.status_code >= 500
    return False

def create_client() -> AzureOpenAI:
    dotenv_path = find_dotenv()
    load_dotenv(dotenv_path, override=True)
    api_key = env.get("AZURE_OPENAI_API_KEY")
    endpoint = env.get("AZURE_OPENAI_API_BASE")
    api_version = env.get("AZURE_OPENAI_API_VERSION")
    missing = [
        v for v in (
            "AZURE_OPENAI_API_BASE", 
            "AZURE_OPENAI_API_KEY", 
            "AZURE_OPENAI_API_VERSION"
        ) if not os.getenv(v)
    ]
    if missing:
        raise RuntimeError(f"Missing required environment variables: {', '.join(missing)}")

    client = AzureOpenAI(
        api_key=api_key,
        azure_endpoint=endpoint,
        api_version=api_version,
    )

    return client

@retry(
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=2, min=4, max=60),
    retry=retry_if_exception(_is_retryable),
    before_sleep=lambda rs: logger.warning(f"Retrying API call (attempt {rs.attempt_number}): {rs.outcome.exception()}")
)
def _sync_get_response(
        client: AzureOpenAI,
        prompt: str,
        system_message: str,
        temperature: float | None = None,
) -> str:
    
    kwargs = dict(
        model=env.get("AZURE_OPENAI_API_MODEL"),
        max_completion_tokens=50000,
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

async def get_response(client, prompt, system_message, temperature: float | None = None):
    return await asyncio.to_thread(_sync_get_response, client, prompt, system_message, temperature)