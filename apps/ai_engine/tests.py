from unittest.mock import Mock, patch
from django.test import SimpleTestCase
from apps.ai_engine.services.gateway import AIGateway

class GatewayHttpTests(SimpleTestCase):
    @patch("apps.ai_engine.services.gateway.requests.post")
    def test_openai_responses_usage_and_text_are_normalized(self, post):
        response = Mock()
        response.json.return_value = {
            "id": "resp_example",
            "status": "completed",
            "output": [{"type": "message", "content": [{"type": "output_text", "text": "hello"}]}],
            "usage": {"input_tokens": 12, "output_tokens": 4},
        }
        post.return_value = response
        result = AIGateway()._call("openai", "configured-model", {"api_key": "test", "base_url": "https://api.example/v1", "timeout": 10}, "prompt", "", None, 100)
        self.assertEqual(result[:5], (12, 4, "hello", None, "resp_example"))
        self.assertEqual(post.call_args.kwargs["timeout"], 10)

    @patch("apps.ai_engine.services.gateway.requests.post")
    def test_gemini_structured_output_is_parsed(self, post):
        response = Mock()
        response.json.return_value = {
            "responseId": "gemini-response",
            "candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}, "finishReason": "STOP"}],
            "usageMetadata": {"promptTokenCount": 8, "candidatesTokenCount": 3},
        }
        post.return_value = response
        schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
        result = AIGateway()._call("gemini", "configured-model", {"api_key": "test", "base_url": "https://gemini.example/v1beta", "timeout": 10}, "prompt", "system", schema, 100)
        self.assertEqual(result[:5], (8, 3, '{"ok": true}', {"ok": True}, "gemini-response"))
        self.assertIn("systemInstruction", post.call_args.kwargs["json"])

    @patch("apps.ai_engine.services.gateway.requests.post")
    def test_reasoning_effort_is_sent_only_when_set(self, post):
        response = Mock()
        response.json.return_value = {"id": "r", "status": "completed", "output": [{"type": "message", "content": [{"type": "output_text", "text": "x"}]}], "usage": {}}
        post.return_value = response
        config = {"api_key": "test", "base_url": "https://api.example/v1", "timeout": 10}
        AIGateway()._call("openai", "m", config, "p", "", None, 100)
        self.assertNotIn("reasoning", post.call_args.kwargs["json"])
        AIGateway()._call("openai", "m", config, "p", "", None, 100, reasoning_effort="high")
        self.assertEqual(post.call_args.kwargs["json"]["reasoning"], {"effort": "high"})
        response.json.return_value = {"candidates": [{"content": {"parts": [{"text": "x"}]}}], "usageMetadata": {}}
        AIGateway()._call("gemini", "m", {**config, "base_url": "https://g.example/v1beta"}, "p", "", None, 100, reasoning_effort="high")
        self.assertEqual(post.call_args.kwargs["json"]["generationConfig"]["thinkingConfig"], {"thinkingLevel": "high"})

    @patch("apps.ai_engine.services.gateway.requests.post")
    def test_openai_falls_back_when_responses_route_is_missing(self, post):
        missing = Mock(status_code=404)
        compatible = Mock(status_code=200)
        compatible.json.return_value = {
            "id": "chat_example",
            "choices": [{"message": {"content": "# ideas"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 3},
        }
        post.side_effect = [missing, compatible]
        result = AIGateway()._call("openai", "gpt-5", {"api_key": "test", "base_url": "https://api.example/v1", "timeout": 10}, "prompt", "system", None, 100)
        self.assertEqual(result[:5], (20, 3, "# ideas", None, "chat_example"))
        self.assertEqual(post.call_args_list[1].args[0], "https://api.example/v1/chat/completions")

    def test_unknown_reasoning_effort_is_refused_before_any_call(self):
        with self.assertRaises(ValueError):
            AIGateway().generate("p", reasoning_effort="extreme")


class ModelPricingTests(SimpleTestCase):
    def test_model_specific_rate_is_used_for_cost(self):
        from decimal import Decimal
        from apps.ai_engine.services.gateway import AIGateway

        cost = AIGateway()._estimate_cost("openai", 1_000_000, 1_000_000, None, model="gpt-6-luna")
        self.assertEqual(cost, Decimal("0.6"))  # $0.10 in + $0.50 out per million tokens
        self.assertIsNone(AIGateway()._estimate_cost("openai", 1000, 1000, None, model="some-other-model"))
