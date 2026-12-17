import base64
import json
import time
import uuid
from decimal import Decimal, InvalidOperation
import requests
from django.conf import settings
from django.utils import timezone
from apps.activity.models import ActivityEvent
from apps.ai_engine.models import AIProviderConfig, AIRoutingRule, AIRequest, AIResponse

def _gemini_schema(schema):
    """Gemini's responseSchema takes an OpenAPI subset; drop the OpenAI strict-mode key it does not need."""
    if isinstance(schema, dict):
        return {key: _gemini_schema(value) for key, value in schema.items() if key != "additionalProperties"}
    if isinstance(schema, list):
        return [_gemini_schema(value) for value in schema]
    return schema


class AIProviderUnavailable(RuntimeError):
    pass


class BackgroundResponseFailed(RuntimeError):
    def __init__(self, message, *, status=""):
        super().__init__(message)
        self.status = status

class AIGateway:
    """Single entry point for supported text generation providers."""
    def _provider_config(self, provider):
        env_config = settings.AI_PROVIDER_SETTINGS.get(provider)
        if not env_config:
            raise AIProviderUnavailable(f"Unsupported AI provider: {provider}")
        db_config = AIProviderConfig.objects.filter(provider=provider).first()
        merged = dict(env_config)
        if db_config:
            merged.update({"enabled": merged["enabled"] and db_config.enabled, "default_model": db_config.default_model or merged["default_model"], "timeout": db_config.timeout_seconds, "max_retries": db_config.max_retries})
        if not merged["enabled"]:
            raise AIProviderUnavailable(f"Provider {provider} is disabled.")
        if not merged["api_key"]:
            raise AIProviderUnavailable(f"No API key configured for {provider}.")
        return merged, db_config

    def _route(self, task_category, input_chars, requested_provider=None, requested_model=None):
        if requested_provider:
            provider, model = requested_provider, requested_model or ""
        else:
            rule = AIRoutingRule.objects.filter(task_category=task_category, enabled=True).first()
            if rule:
                if rule.max_input_chars and input_chars > rule.max_input_chars:
                    provider = settings.AI_ROUTING_DEFAULTS.get("large_context", "gemini")
                    model = ""
                else:
                    provider, model = rule.provider, rule.model
            else:
                provider = settings.AI_ROUTING_DEFAULTS.get(task_category, settings.AI_ROUTING_DEFAULTS.get("fast_precise", "openai"))
                model = ""
        config, db_config = self._provider_config(provider)
        model = model or config.get("default_model", "")
        if not model:
            raise AIProviderUnavailable(f"Set the default model for {provider} in environment settings or Django admin.")
        return provider, model, config, db_config

    def generate(self, prompt, *, task_category="fast_precise", system_instruction="", response_schema=None, provider=None, model=None, user=None, organization=None, restaurant=None, request_id=None, max_output_tokens=None, tools=None, images=None, strict=True, timeout=None, reasoning_effort=None):
        """Run one generation. `reasoning_effort` (low/medium/high, optional): how hard the model thinks (OpenAI `reasoning.effort`, Gemini `thinkingConfig.thinkingLevel`); reasoning tokens count against the output limit. `tools` (OpenAI only) e.g. [{"type": "web_search"}]; `images` is a list of
        (content_type, bytes) sent inline as base64 (OpenAI only)."""
        request_id = request_id or str(uuid.uuid4())
        if reasoning_effort not in (None, "", "low", "medium", "high"):
            raise ValueError("reasoning_effort must be low, medium or high")
        reasoning_effort = reasoning_effort or None
        self._check_openai_only_options(provider, tools, images)
        if len(prompt) > settings.AI_MAX_INPUT_CHARS:
            raise ValueError("AI input exceeds AI_MAX_INPUT_CHARS.")
        try:
            provider, model, config, db_config = self._route(task_category, len(prompt) + len(system_instruction), provider, model)
        except Exception as exc:
            attempted_provider = provider or settings.AI_ROUTING_DEFAULTS.get(task_category, settings.AI_ROUTING_DEFAULTS.get("fast_precise", "openai"))
            failed = AIRequest.objects.create(request_id=request_id, user=user, organization=organization, restaurant=restaurant, provider=attempted_provider, model=model or "", task_category=task_category, status=AIRequest.Status.FAILED, input_summary=f"Input length: {len(prompt)} characters", error_message=str(exc)[:4000], completed_at=timezone.now())
            ActivityEvent.objects.create(event_type="error", user=user, organization=organization, restaurant=restaurant, object_type="AIRequest", object_id=str(failed.pk), request_id=request_id, metadata={"message": str(exc)[:300]})
            raise
        if timeout:
            config = {**config, "timeout": timeout}
        record = AIRequest.objects.create(request_id=request_id, user=user, organization=organization, restaurant=restaurant, provider=provider, model=model, task_category=task_category, input_summary=f"Input length: {len(prompt)} characters" + (f", {len(images)} images" if images else ""))
        ActivityEvent.objects.create(event_type="ai_request_started", user=user, organization=organization, restaurant=restaurant, object_type="AIRequest", object_id=str(record.pk), request_id=request_id)
        started = time.monotonic()
        error = None
        for attempt in range(config["max_retries"] + 1):
            try:
                if provider == "openai":
                    result = self._call_openai(model, config, prompt, system_instruction, response_schema, max_output_tokens or settings.AI_MAX_OUTPUT_TOKENS, tools=tools, images=images, strict=strict, reasoning_effort=reasoning_effort)
                else:
                    result = self._call(provider, model, config, prompt, system_instruction, response_schema, max_output_tokens or settings.AI_MAX_OUTPUT_TOKENS, reasoning_effort=reasoning_effort)
                input_tokens, output_tokens, text, output, provider_id, metadata = result
                record.status = AIRequest.Status.SUCCEEDED
                record.input_tokens, record.output_tokens = input_tokens, output_tokens
                record.total_tokens = (input_tokens or 0) + (output_tokens or 0) if input_tokens is not None or output_tokens is not None else None
                record.estimated_cost_usd = self._estimate_cost(provider, input_tokens, output_tokens, db_config, tool_calls=metadata.get("web_search_calls", 0), model=model)
                record.duration_ms = int((time.monotonic() - started) * 1000)
                record.completed_at = timezone.now()
                record.save()
                AIResponse.objects.create(request=record, text=text, structured_output=output, provider_response_id=provider_id, provider_metadata=metadata)
                ActivityEvent.objects.create(event_type="ai_request_completed", user=user, organization=organization, restaurant=restaurant, object_type="AIRequest", object_id=str(record.pk), request_id=request_id, metadata={"provider": provider, "model": model, "tokens": record.total_tokens})
                return {"request_id": request_id, "provider": provider, "model": model, "text": text, "structured_output": output, "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens, "total_tokens": record.total_tokens}, "estimated_cost_usd": str(record.estimated_cost_usd) if record.estimated_cost_usd is not None else None, "metadata": metadata}
            except Exception as exc:
                error = exc
                if attempt < config["max_retries"] and self._is_retryable(exc):
                    time.sleep(min(2 ** attempt, 4))
                else:
                    break
        record.status, record.error_message = AIRequest.Status.FAILED, str(error)[:4000]
        record.duration_ms, record.completed_at = int((time.monotonic() - started) * 1000), timezone.now()
        record.save()
        ActivityEvent.objects.create(event_type="error", user=user, organization=organization, restaurant=restaurant, object_type="AIRequest", object_id=str(record.pk), request_id=request_id, metadata={"message": str(error)[:300]})
        raise error

    def _call(self, provider, model, config, prompt, system_instruction, response_schema, max_output_tokens, reasoning_effort=None):
        if provider == "openai":
            arguments = {"model": model, "input": prompt, "max_output_tokens": max_output_tokens}
            if reasoning_effort:
                arguments["reasoning"] = {"effort": reasoning_effort}
            if system_instruction:
                arguments["instructions"] = system_instruction
            if response_schema:
                arguments["text"] = {"format": {"type": "json_schema", "name": "structured_result", "strict": True, "schema": response_schema}}
            response = requests.post(f"{config['base_url'].rstrip('/')}/responses", headers={"Authorization": f"Bearer {config['api_key']}", "Content-Type": "application/json"}, json=arguments, timeout=config["timeout"])
            if response.status_code == 404:
                return self._call_openai_chat_completions(model, config, prompt, system_instruction, response_schema, max_output_tokens, reasoning_effort=reasoning_effort)
            if response.status_code == 401:
                raise AIProviderUnavailable(
                    "OpenAI rejected the API credentials (401). Check OPENAI_API_KEY "
                    "in the local environment and restart Django before retrying."
                )
            response.raise_for_status()
            data = response.json()
            usage = data.get("usage") or {}
            text = "".join(part.get("text", "") for item in data.get("output", []) if item.get("type") == "message" for part in item.get("content", []) if part.get("type") in {"output_text", "text"})
            output = None
            if response_schema:
                try:
                    output = json.loads(text)
                except ValueError:
                    output = None
            return usage.get("input_tokens"), usage.get("output_tokens"), text, output, data.get("id", ""), {"status": data.get("status", "")}
        if provider == "gemini":
            body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}], "generationConfig": {"maxOutputTokens": max_output_tokens}}
            if reasoning_effort:
                body["generationConfig"]["thinkingConfig"] = {"thinkingLevel": reasoning_effort}
            if system_instruction:
                body["systemInstruction"] = {"parts": [{"text": system_instruction}]}
            if response_schema:
                body["generationConfig"].update({"responseMimeType": "application/json", "responseSchema": _gemini_schema(response_schema)})
            endpoint = f"{config['base_url'].rstrip('/')}/models/{model}:generateContent"
            response = requests.post(endpoint, headers={"Content-Type": "application/json", "x-goog-api-key": config["api_key"]}, json=body, timeout=config["timeout"])
            response.raise_for_status()
            data = response.json()
            usage = data.get("usageMetadata") or {}
            candidates = data.get("candidates", [])
            text = "".join(part.get("text", "") for candidate in candidates for part in candidate.get("content", {}).get("parts", []))
            output = None
            if response_schema:
                try:
                    output = json.loads(text)
                except ValueError:
                    output = None
            return usage.get("promptTokenCount"), usage.get("candidatesTokenCount"), text, output, data.get("responseId", ""), {"finish_reason": candidates[0].get("finishReason", "") if candidates else ""}
        raise AIProviderUnavailable(f"Unsupported AI provider: {provider}")

    def _is_retryable(self, exc):
        if isinstance(exc, requests.Timeout) or isinstance(exc, requests.ConnectionError):
            return True
        if isinstance(exc, requests.HTTPError) and exc.response is not None:
            body = (exc.response.text or "").lower()
            if "insufficient_quota" in body or "credit_balance_exhausted" in body:
                return False
            return exc.response.status_code in {408, 409, 429} or exc.response.status_code >= 500
        return False

    def generate_image(self, prompt, *, model, size="1536x1024", quality="medium", output_format="jpeg", user=None, organization=None, restaurant=None, timeout=180, task_category="image"):
        """One OpenAI image (Images API `/images/generations`, GPT Image models return base64). Returns {"request_id", "model", "bytes", "content_type", "estimated_cost_usd"}.

        The prompt text and image bytes are not stored on the AIRequest (only a length summary); callers keep the bytes. The cost is only
        estimated when `OPENAI_IMAGE_COST_USD` (per image) is configured, otherwise it stays unknown."""
        request_id = str(uuid.uuid4())
        if len(prompt) > 4000:
            raise ValueError("The image prompt is too long.")
        config, _ = self._provider_config("openai")
        record = AIRequest.objects.create(request_id=request_id, user=user, organization=organization, restaurant=restaurant, provider="openai", model=model, task_category=task_category, input_summary=f"Image prompt length: {len(prompt)} characters, {size}, {quality}")
        started = time.monotonic()
        try:
            response = requests.post(f"{config['base_url'].rstrip('/')}/images/generations", headers=self._openai_headers(config), timeout=timeout,
                                     json={"model": model, "prompt": prompt, "size": size, "quality": quality, "n": 1, "output_format": output_format})
            if response.status_code == 401:
                raise AIProviderUnavailable("OpenAI rejected the API credentials (401).")
            if not response.ok:  # keep the provider's own reason (it holds no secrets) so a bad model or parameter is visible
                raise ValueError(f"OpenAI image request failed ({response.status_code}): {response.text[:400]}")
            encoded = (response.json().get("data") or [{}])[0].get("b64_json")
            if not encoded:
                raise ValueError("The image response had no image data.")
            data = base64.b64decode(encoded)
        except Exception as exc:
            record.status, record.error_message = AIRequest.Status.FAILED, str(exc)[:4000]
            record.duration_ms, record.completed_at = int((time.monotonic() - started) * 1000), timezone.now()
            record.save()
            raise
        try:
            cost = Decimal(str(getattr(settings, "OPENAI_IMAGE_COST_USD", "")))
        except (InvalidOperation, TypeError):
            cost = None
        record.status, record.estimated_cost_usd = AIRequest.Status.SUCCEEDED, cost
        record.duration_ms, record.completed_at = int((time.monotonic() - started) * 1000), timezone.now()
        record.save()
        return {"request_id": request_id, "model": model, "bytes": data, "content_type": f"image/{output_format}", "estimated_cost_usd": str(cost) if cost is not None else None}

    def _estimate_cost(self, provider, input_tokens, output_tokens, db_config, tool_calls=0, model=None):
        prices = settings.AI_COST_PER_MILLION_TOKENS_BY_MODEL.get(model)  # a rate for this exact model is the most specific
        if not prices:
            prices = db_config.pricing_per_million_tokens if db_config and db_config.pricing_per_million_tokens else settings.AI_COST_PER_MILLION_TOKENS.get(provider, {})
        try:
            in_rate, out_rate = Decimal(str(prices.get("input", ""))), Decimal(str(prices.get("output", "")))
            if input_tokens is None or output_tokens is None:
                return None
            cost = ((in_rate * input_tokens) + (out_rate * output_tokens)) / Decimal(1_000_000)
        except (InvalidOperation, TypeError):
            return None
        if tool_calls:
            try:
                cost += Decimal(str(settings.OPENAI_WEB_SEARCH_COST_PER_CALL_USD)) * tool_calls
            except (InvalidOperation, TypeError):
                return None  # a per-call fee applies but is not configured: the total is unknown
        return cost

    # ----- OpenAI Responses API: tools, inline images, background mode -----

    @staticmethod
    def _check_openai_only_options(provider, tools, images):
        if (tools or images) and provider not in (None, "openai"):
            raise AIProviderUnavailable("Tools and image inputs are only wired for OpenAI.")

    @staticmethod
    def _openai_body(model, prompt, system_instruction, response_schema, max_output_tokens, *, tools=None, images=None, strict=True, background=False, reasoning_effort=None):
        body = {"model": model, "max_output_tokens": max_output_tokens}
        if reasoning_effort:
            body["reasoning"] = {"effort": reasoning_effort}
        if images:
            content = [{"type": "input_text", "text": prompt}]
            for content_type, data in images:
                encoded = base64.b64encode(data).decode("ascii")
                content.append({"type": "input_image", "image_url": f"data:{content_type};base64,{encoded}", "detail": "high"})
            body["input"] = [{"role": "user", "content": content}]
        else:
            body["input"] = prompt
        if system_instruction:
            body["instructions"] = system_instruction
        if response_schema:
            body["text"] = {"format": {"type": "json_schema", "name": "structured_result", "strict": strict, "schema": response_schema}}
        if tools:
            body["tools"] = tools
        if background:
            body["background"] = True
        return body

    @staticmethod
    def _parse_openai(data, response_schema):
        usage = data.get("usage") or {}
        outputs = data.get("output", []) or []
        text = "".join(part.get("text", "") for item in outputs if item.get("type") == "message" for part in item.get("content", []) if part.get("type") in {"output_text", "text"})
        output = None
        if response_schema:
            try:
                output = json.loads(text)
            except ValueError:
                output = None
        search_calls = sum(1 for item in outputs if item.get("type") == "web_search_call")
        metadata = {"status": data.get("status", ""), "web_search_calls": search_calls}
        if data.get("incomplete_details"):
            metadata["incomplete_details"] = data["incomplete_details"]
        return usage.get("input_tokens"), usage.get("output_tokens"), text, output, data.get("id", ""), metadata

    @staticmethod
    def _openai_headers(config):
        return {"Authorization": f"Bearer {config['api_key']}", "Content-Type": "application/json"}

    def _call_openai(self, model, config, prompt, system_instruction, response_schema, max_output_tokens, *, tools=None, images=None, strict=True, reasoning_effort=None):
        body = self._openai_body(model, prompt, system_instruction, response_schema, max_output_tokens, tools=tools, images=images, strict=strict, reasoning_effort=reasoning_effort)
        response = requests.post(f"{config['base_url'].rstrip('/')}/responses", headers=self._openai_headers(config), json=body, timeout=config["timeout"])
        # A few OpenAI-compatible gateways expose Chat Completions but not the
        # newer Responses route. Keep the preferred route first, then fall back
        # only for a route-level 404; model/auth errors still surface normally.
        if response.status_code == 404 and not tools and not images:
            return self._call_openai_chat_completions(model, config, prompt, system_instruction, response_schema, max_output_tokens, strict=strict, reasoning_effort=reasoning_effort)
        if response.status_code == 401:
            raise AIProviderUnavailable("OpenAI rejected the API credentials (401). Check OPENAI_API_KEY in the local environment and restart Django before retrying.")
        response.raise_for_status()
        return self._parse_openai(response.json(), response_schema)

    def _call_openai_chat_completions(self, model, config, prompt, system_instruction, response_schema, max_output_tokens, *, strict=True, reasoning_effort=None):
        """Compatibility path for OpenAI-compatible hosts without /responses."""
        messages = ([{"role": "system", "content": system_instruction}] if system_instruction else [])
        messages.append({"role": "user", "content": prompt})
        body = {"model": model, "messages": messages, "max_completion_tokens": max_output_tokens}
        if reasoning_effort:
            body["reasoning_effort"] = reasoning_effort
        if response_schema:
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "structured_result", "strict": strict, "schema": response_schema}}
        response = requests.post(f"{config['base_url'].rstrip('/')}/chat/completions", headers=self._openai_headers(config), json=body, timeout=config["timeout"])
        if response.status_code == 401:
            raise AIProviderUnavailable("OpenAI rejected the API credentials (401). Check OPENAI_API_KEY in the local environment and restart Django before retrying.")
        response.raise_for_status()
        data = response.json()
        choices = data.get("choices") or []
        message = (choices[0].get("message") or {}) if choices else {}
        text = message.get("content") or ""
        output = None
        if response_schema:
            try:
                output = json.loads(text)
            except ValueError:
                output = None
        usage = data.get("usage") or {}
        return usage.get("prompt_tokens"), usage.get("completion_tokens"), text, output, data.get("id", ""), {"status": choices[0].get("finish_reason", "") if choices else "", "compatibility_route": "chat_completions"}

    def submit_background(self, prompt, *, task_category="structured", system_instruction="", response_schema=None, model=None, max_output_tokens=None, tools=None, strict=True, user=None, organization=None, restaurant=None):
        """Start a long OpenAI request in background mode. Returns {"request_id", "response_id", "status"}.

        Use `collect_background` later to finish it. The AIRequest stays STARTED until then.
        """
        request_id = str(uuid.uuid4())
        if len(prompt) > settings.AI_MAX_INPUT_CHARS:
            raise ValueError("AI input exceeds AI_MAX_INPUT_CHARS.")
        provider, model, config, _ = self._route(task_category, len(prompt) + len(system_instruction), "openai", model)
        record = AIRequest.objects.create(request_id=request_id, user=user, organization=organization, restaurant=restaurant, provider=provider, model=model, task_category=task_category, input_summary=f"Input length: {len(prompt)} characters (background)")
        body = self._openai_body(model, prompt, system_instruction, response_schema, max_output_tokens or settings.AI_MAX_OUTPUT_TOKENS, tools=tools, strict=strict, background=True)
        try:
            response = requests.post(f"{config['base_url'].rstrip('/')}/responses", headers=self._openai_headers(config), json=body, timeout=config["timeout"])
            if response.status_code == 401:
                raise AIProviderUnavailable("OpenAI rejected the API credentials (401).")
            response.raise_for_status()
            data = response.json()
        except Exception as exc:
            record.status, record.error_message, record.completed_at = AIRequest.Status.FAILED, str(exc)[:4000], timezone.now()
            record.save()
            raise
        return {"request_id": request_id, "response_id": data.get("id", ""), "status": data.get("status", "")}

    def collect_background(self, request_id, response_id, *, response_schema=None):
        """Check a background request once. Returns None while still running, else the generate()-style result."""
        record = AIRequest.objects.get(request_id=request_id)
        config, db_config = self._provider_config(record.provider)
        response = requests.get(f"{config['base_url'].rstrip('/')}/responses/{response_id}", headers=self._openai_headers(config), timeout=config["timeout"])
        response.raise_for_status()
        data = response.json()
        status = data.get("status")
        if status in {"queued", "in_progress"}:
            return None
        input_tokens, output_tokens, text, output, provider_id, metadata = self._parse_openai(data, response_schema)
        record.input_tokens, record.output_tokens = input_tokens, output_tokens
        record.total_tokens = (input_tokens or 0) + (output_tokens or 0) if input_tokens is not None or output_tokens is not None else None
        record.estimated_cost_usd = self._estimate_cost(record.provider, input_tokens, output_tokens, db_config, tool_calls=metadata.get("web_search_calls", 0), model=record.model)
        record.duration_ms = int((timezone.now() - record.created_at).total_seconds() * 1000)
        record.completed_at = timezone.now()
        if status != "completed":
            detail = data.get("error") or data.get("incomplete_details") or {}
            record.status, record.error_message = AIRequest.Status.FAILED, f"OpenAI background response ended {status}: {json.dumps(detail)[:3000]}"
            record.save()
            raise BackgroundResponseFailed(record.error_message, status=status)
        record.status = AIRequest.Status.SUCCEEDED
        record.save()
        AIResponse.objects.create(request=record, text=text, structured_output=output, provider_response_id=provider_id, provider_metadata=metadata)
        return {"request_id": request_id, "provider": record.provider, "model": record.model, "text": text, "structured_output": output, "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens, "total_tokens": record.total_tokens}, "estimated_cost_usd": str(record.estimated_cost_usd) if record.estimated_cost_usd is not None else None}
