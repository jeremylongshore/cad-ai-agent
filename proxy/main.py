"""Optional Cloud Run service for license-authenticated Gemini generation."""

from __future__ import annotations

import base64
import logging
import os
import time
from collections import defaultdict
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from google import genai
from google.genai import types
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

logger = logging.getLogger(__name__)

# ------------------------------------------------------------------
# Configuration
# ------------------------------------------------------------------

ALLOWED_LICENSE_KEYS: set[str] = set()
_raw = os.getenv("CAD_ALLOWED_LICENSE_KEYS", "")
if _raw:
    ALLOWED_LICENSE_KEYS = {k.strip() for k in _raw.split(",") if k.strip()}

GCP_PROJECT = os.getenv("CAD_GCP_PROJECT", "")
GCP_LOCATION = os.getenv("CAD_GCP_LOCATION", "us-central1")
DEFAULT_MODEL = os.getenv("CAD_GEMINI_MODEL", "gemini-2.5-flash")

# Rate limiting (per-key, in-memory — good enough for MVP)
MAX_REQUESTS_PER_MINUTE = int(os.getenv("CAD_RATE_LIMIT_RPM", "30"))

app = FastAPI(title="CAD DXF Agent Proxy", version="1.0.0")


# ------------------------------------------------------------------
# Request / response models
# ------------------------------------------------------------------


class GenerateRequest(BaseModel):
    """Proxied Gemini generate request."""

    model: str = Field(default="", description="Model name override")
    contents: list[dict[str, Any]] = Field(description="Gemini contents array")
    system_instruction: str | None = None
    tools: list[dict[str, Any]] | None = None
    generation_config: dict[str, Any] | None = None


# ------------------------------------------------------------------
# In-memory rate limiter
# ------------------------------------------------------------------

_rate_buckets: dict[str, list[float]] = defaultdict(list)


def _check_rate_limit(key: str) -> bool:
    """Return True if the key is within the rate limit."""
    now = time.time()
    window = 60.0
    _rate_buckets[key] = [t for t in _rate_buckets[key] if now - t < window]
    if len(_rate_buckets[key]) >= MAX_REQUESTS_PER_MINUTE:
        return False
    _rate_buckets[key].append(now)
    return True


# ------------------------------------------------------------------
# Auth middleware
# ------------------------------------------------------------------


def _validate_license(request: Request) -> str:
    """Extract and validate the license key from the request."""
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing Authorization header")
    key = auth[7:].strip()

    if not ALLOWED_LICENSE_KEYS:
        raise HTTPException(
            status_code=500,
            detail="Server misconfigured: CAD_ALLOWED_LICENSE_KEYS not set",
        )
    if key not in ALLOWED_LICENSE_KEYS:
        raise HTTPException(status_code=403, detail="Invalid license key")

    if not _check_rate_limit(key):
        raise HTTPException(status_code=429, detail="Rate limit exceeded")

    return key


# ------------------------------------------------------------------
# Routes
# ------------------------------------------------------------------


@app.get("/health")
async def health():
    return {"status": "ok", "project": GCP_PROJECT}


@app.post("/v1/generate")
async def generate(body: GenerateRequest, request: Request):
    """Forward generate request to Vertex AI Gemini."""
    _validate_license(request)

    try:
        return JSONResponse(content=await run_in_threadpool(_generate, body))
    except Exception as e:
        logger.error("Gemini generation failed (%s)", type(e).__name__)
        raise HTTPException(status_code=502, detail="Upstream generation failed") from e


# The old wire contract accepts Vertex GenerationConfig fields. The new SDK
# also has client-side settings on its config object, including HTTP routing.
_GENERATION_FIELDS = {
    "temperature",
    "top_p",
    "top_k",
    "candidate_count",
    "max_output_tokens",
    "stop_sequences",
    "response_logprobs",
    "logprobs",
    "presence_penalty",
    "frequency_penalty",
    "seed",
    "response_mime_type",
    "response_schema",
    "response_json_schema",
    "routing_config",
    "audio_timestamp",
    "response_modalities",
    "media_resolution",
    "speech_config",
    "thinking_config",
    "model_config",
    "image_config",
}


def _generate(body: GenerateRequest) -> dict[str, Any]:
    config = dict(body.generation_config or {})
    if config.keys() - _GENERATION_FIELDS:
        raise ValueError("Unsupported generation_config field")
    if "model_config" in config:
        config["model_selection_config"] = config.pop("model_config")
    declarations = [
        types.FunctionDeclaration(
            name=fd["name"],
            description=fd.get("description", ""),
            parameters=fd.get("parameters", {}),
        )
        for group in body.tools or []
        for fd in group.get("function_declarations", [])
    ]
    options = types.GenerateContentConfig(
        **config,
        system_instruction=body.system_instruction,
        tools=[types.Tool(function_declarations=declarations)] if declarations else None,
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        automatic_continuation=False,
    )
    contents = []
    for msg in body.contents:
        parts = []
        for part in msg.get("parts", []):
            if isinstance(part, str):
                parts.append(types.Part(text=part))
            elif isinstance(part, dict):
                fields = {
                    key: part[key]
                    for key in (
                        "text",
                        "function_call",
                        "function_response",
                        "thought_signature",
                        "thought",
                    )
                    if key in part
                }
                if fields:
                    parts.append(types.Part.model_validate(fields))
        contents.append(types.Content(role=msg.get("role", "user"), parts=parts))

    with genai.Client(
        enterprise=True,
        project=GCP_PROJECT or None,
        location=GCP_LOCATION,
        http_options=types.HttpOptions(api_version="v1"),
    ) as client:
        response = client.models.generate_content(
            model=body.model or DEFAULT_MODEL, contents=contents, config=options
        )
    return _serialize_response(response)


def _serialize_response(response: types.GenerateContentResponse) -> dict[str, Any]:
    """Preserve the proxy's candidate, text and function-call wire format."""
    candidates = []
    for candidate in response.candidates or []:
        content = candidate.content or types.Content()
        parts = []
        for part in content.parts or []:
            result = {}
            if part.function_call:
                fc = part.function_call
                call = {"name": fc.name, "args": fc.args or {}}
                if fc.id is not None:
                    call["id"] = fc.id
                result["function_call"] = call
            elif part.text is not None:
                result["text"] = part.text
            if part.thought_signature is not None:
                result["thought_signature"] = base64.b64encode(part.thought_signature).decode(
                    "ascii"
                )
            if part.thought is not None:
                result["thought"] = part.thought
            if result:
                parts.append(result)
        candidates.append({"content": {"role": content.role or "", "parts": parts}})
    return {"candidates": candidates}
