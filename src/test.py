import os
from os import environ as env
from dotenv import load_dotenv, find_dotenv
from openai import AzureOpenAI

def show():
    print(env.get("AZURE_OPENAI_API_KEY"))
    print(env.get("AZURE_OPENAI_API_BASE"))
    print(env.get("AZURE_OPENAI_API_VERSION"))


def test():
    client = AzureOpenAI(
        api_key=env.get("AZURE_OPENAI_API_KEY"),
        azure_endpoint=env.get("AZURE_OPENAI_API_BASE"),
        api_version=env.get("AZURE_OPENAI_API_VERSION"),
    )

    completion = client.chat.completions.create(
        model=env.get("AZURE_OPENAI_API_MODEL"),
        temperature=1,
        messages=[
            {"role": "system", "content": "You are a helpful assistant."},
            {"role": "user", "content": "When was microsoft founded?"}
        ]
    )
    print(completion.model_dump_json(indent=2))

if __name__ == "__main__":
    # locate .env in project root and override any existing env vars
    dotenv_path = find_dotenv()  # search up from cwd
    load_dotenv(dotenv_path, override=True)
    show()
    test()