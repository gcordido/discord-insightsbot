from os import environ as env
from openai import AzureOpenAI
from dotenv import load_dotenv
import asyncio

def create_client() -> AzureOpenAI:
    load_dotenv("./.env")
    api_key = env.get("AZURE_OPENAI_API_KEY")
    endpoint = env.get("AZURE_OPENAI_API_ENDPOINT")
    api_version = env.get("AZURE_OPENAI_API_VERSION")

    client = AzureOpenAI(
        api_key=api_key,
        azure_endpoint=endpoint,
        api_version=api_version,
    )

    return client

def _sync_get_response(
        client: AzureOpenAI,
        prompt: str,
        system_message: str,
) -> str:
    
    response = client.chat.completions.create(
        model=env.get("AZURE_OPENAI_API_MODEL"),
        temperature=1,
        max_tokens=4000,
        messages=[
            {"role": "system", "content": system_message},
            {"role": "user", "content": prompt}
        ]
    )
    return response.choices[0].message.content

async def get_response(client, prompt, system_message):
    return await asyncio.to_thread(_sync_get_response, client, prompt, system_message)