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
