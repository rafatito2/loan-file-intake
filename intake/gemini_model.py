"""A real model behind the gateway (I-3). Optional: chosen with INTAKE_MODEL=gemini, key read from
GEMINI_API_KEY in .env. Tests never use it.

Text in, text out: the model is given no tools and cannot act (AI-2). Use it with the synthetic
samples only; real documents need a provider under a no-retention agreement first (NFR-3)."""
import json
import os
import time
from pathlib import Path

from intake.gateway import ModelError

MODELS = ("gemini-3.5-flash-lite", "gemini-2.5-flash-lite")     # the second answers when the first is busy
BUSY = (429, 503)


class GeminiModel:
    name = "gemini"

    def __init__(self, models=MODELS, wait=5):
        try:
            from dotenv import load_dotenv
            from google import genai
        except ImportError:
            raise ModelError("install requirements-model.txt to use INTAKE_MODEL=gemini")
        load_dotenv(Path(__file__).resolve().parent.parent / ".env")
        key = os.environ.get("GEMINI_API_KEY")
        if not key:
            raise ModelError("GEMINI_API_KEY is not set; see .env.example")
        self.client, self.models, self.wait = genai.Client(api_key=key), models, wait
        self.version = models[0]                                 # the model that answered last

    def complete(self, prompt, request, timeout):
        from google.genai import errors, types
        config = types.GenerateContentConfig(
            temperature=0, http_options=types.HttpOptions(timeout=timeout * 1000),
            response_mime_type="application/json" if "pages" in request else "text/plain")
        contents = prompt + "\n\n" + json.dumps(request, ensure_ascii=False)
        problem = "no answer"
        for model in self.models:
            for _ in range(2):
                try:
                    reply = self.client.models.generate_content(model=model, contents=contents, config=config)
                    self.version = model
                    return reply.text or ""
                except errors.APIError as e:
                    problem = f"{model}: {e.code} {str(e.message)[:120]}"
                    if e.code not in BUSY:
                        break
                    time.sleep(self.wait)                        # quota or overload: wait, then try again
                except Exception as e:                           # transport errors
                    if "timeout" in type(e).__name__.lower():
                        raise TimeoutError(str(e))
                    problem = f"{model}: {type(e).__name__}"
                    break
        raise ModelError(problem)
