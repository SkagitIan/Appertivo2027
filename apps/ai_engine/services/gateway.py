import json
import time
import uuid
from decimal import Decimal, InvalidOperation
import requests
from django.conf import settings
from django.utils import timezone
from apps.activity.models import ActivityEvent
from apps.ai_engine.models import AIProviderConfig, AIRoutingRule, AIRequest, AIResponse

class AIProviderUnavailable(RuntimeError):
    pass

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

    def generate(self, prompt, *, task_category="fast_precise", system_instruction="", response_schema=None, provider=None, model=None, user=None, organization=None, restaurant=None, request_id=None, max_output_tokens=None):
        request_id = request_id or str(uuid.uuid4())
        if len(prompt) > settings.AI_MAX_INPUT_CHARS:
            raise ValueError("AI input exceeds AI_MAX_INPUT_CHARS.")
        try:
            provider, model, config, db_config = self._route(task_category, len(prompt) + len(system_instruction), provider, model)
        except Exception as exc:
            attempted_provider = provider or settings.AI_ROUTING_DEFAULTS.get(task_category, settings.AI_ROUTING_DEFAULTS.get("fast_precise", "openai"))
            failed = AIRequest.objects.create(request_id=request_id, user=user, organization=organization, restaurant=restaurant, provider=attempted_provider, model=model or "", task_category=task_category, status=AIRequest.Status.FAILED, input_summary=f"Input length: {len(prompt)} characters", error_message=str(exc)[:4000], completed_at=timezone.now())
            ActivityEvent.objects.create(event_type="error", user=user, organization=organization, restaurant=restaurant, object_type="AIRequest", object_id=str(failed.pk), request_id=request_id, metadata={"message": str(exc)[:300]})
            raise
        record = AIRequest.objects.create(request_id=request_id, user=user, organization=organization, restaurant=restaurant, provider=provider, model=model, task_category=task_category, input_summary=f"Input length: {len(prompt)} characters")
        ActivityEvent.objects.create(event_type="ai_request_started", user=user, organization=organization, restaurant=restaurant, object_type="AIRequest", object_id=str(record.pk), request_id=request_id)
        started = time.monotonic()
        error = None
        for attempt in range(config["max_retries"] + 1):
            try:
                result = self._call(provider, model, config, prompt, system_instruction, response_schema, max_output_tokens or settings.AI_MAX_OUTPUT_TOKENS)
                input_tokens, output_tokens, text, output, provider_id, metadata = result
                record.status = AIRequest.Status.SUCCEEDED
                record.input_tokens, record.output_tokens = input_tokens, output_tokens
                record.total_tokens = (input_tokens or 0) + (output_tokens or 0) if input_tokens is not None or output_tokens is not None else None
                record.estimated_cost_usd = self._estimate_cost(provider, input_tokens, output_tokens, db_config)
                record.duration_ms = int((time.monotonic() - started) * 1000)
                record.completed_at = timezone.now()
                record.save()
                AIResponse.objects.create(request=record, text=text, structured_output=output, provider_response_id=provider_id, provider_metadata=metadata)
                ActivityEvent.objects.create(event_type="ai_request_completed", user=user, organization=organization, restaurant=restaurant, object_type="AIRequest", object_id=str(record.pk), request_id=request_id, metadata={"provider": provider, "model": model, "tokens": record.total_tokens})
                return {"request_id": request_id, "provider": provider, "model": model, "text": text, "structured_output": output, "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens, "total_tokens": record.total_tokens}, "estimated_cost_usd": str(record.estimated_cost_usd) if record.estimated_cost_usd is not None else None}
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

    def _call(self, provider, model, config, prompt, system_instruction, response_schema, max_output_tokens):
        if provider == "openai":
            arguments = {"model": model, "input": prompt, "max_output_tokens": max_output_tokens}
            if system_instruction:
                arguments["instructions"] = system_instruction
            if response_schema:
                arguments["text"] = {"format": {"type": "json_schema", "name": "structured_result", "strict": True, "schema": response_schema}}
            response = requests.post(f"{config['base_url'].rstrip('/')}/responses", headers={"Authorization": f"Bearer {config['api_key']}", "Content-Type": "application/json"}, json=arguments, timeout=config["timeout"])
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
            if system_instruction:
                body["systemInstruction"] = {"parts": [{"text": system_instruction}]}
            if response_schema:
                body["generationConfig"].update({"responseMimeType": "application/json", "responseSchema": response_schema})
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
            return exc.response.status_code in {408, 409, 429} or exc.response.status_code >= 500
        return False

    def _estimate_cost(self, provider, input_tokens, output_tokens, db_config):
        prices = db_config.pricing_per_million_tokens if db_config and db_config.pricing_per_million_tokens else settings.AI_COST_PER_MILLION_TOKENS.get(provider, {})
        try:
            in_rate, out_rate = Decimal(str(prices.get("input", ""))), Decimal(str(prices.get("output", "")))
            if input_tokens is None or output_tokens is None:
                return None
            return ((in_rate * input_tokens) + (out_rate * output_tokens)) / Decimal(1_000_000)
        except (InvalidOperation, TypeError):
            return None
