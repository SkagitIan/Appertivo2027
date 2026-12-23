from unittest import mock

from django.test import SimpleTestCase, TestCase, override_settings

from .models import SocialContent
from .services import clean_channels, execute


PACK = {
    "facebook": {"text": "A useful menu idea for owners.", "hashtags": ["restaurantowners", "pricegap"]},
    "instagram": {"text": "A sharper way to look at your menu.", "hashtags": ["#restaurantowners", "#pricegap"]},
    "twitter": {"text": "A clearer menu starts with a clearer view of your market.", "hashtags": ["#Appertivo"]},
    "image_prompt": "A warm editorial restaurant table with a printed menu, no text, crop-safe composition.",
}


class SocialCopyTests(SimpleTestCase):
    def test_clean_channels_normalizes_hashtags_and_keeps_platform_copy(self):
        cleaned = clean_channels(PACK)
        self.assertEqual(cleaned["facebook"]["hashtags"], ["#restaurantowners", "#pricegap"])
        self.assertIn("#Appertivo", cleaned["twitter"]["copy"])
        self.assertLessEqual(cleaned["twitter"]["length"], 280)

    def test_twitter_overflow_is_refused(self):
        too_long = {**PACK, "twitter": {"text": "x" * 281, "hashtags": []}}
        with self.assertRaises(ValueError):
            clean_channels(too_long)


@override_settings(SOCIAL_CONTENT={
    "MAX_PER_DAY": 10, "MAX_OUTPUT_TOKENS": 2400, "IMAGES": True,
    "IMAGE_MODEL": "image-test", "IMAGE_SIZE": "1536x1024", "IMAGE_QUALITY": "medium", "DISPATCH": "inline",
})
class SocialGenerationTests(TestCase):
    @mock.patch("apps.social_content.services.AIGateway")
    def test_generation_saves_copy_and_image(self, gateway_class):
        gateway = gateway_class.return_value
        gateway.generate.return_value = {"structured_output": PACK, "provider": "openai", "model": "copy-test", "request_id": "copy-1", "usage": {}}
        gateway.generate_image.return_value = {"bytes": b"jpeg", "content_type": "image/jpeg", "request_id": "image-1"}
        record = SocialContent.objects.create(brief="Promote menu intelligence")

        execute(record.pk)

        record.refresh_from_db()
        self.assertEqual(record.status, SocialContent.Status.COMPLETE)
        self.assertEqual(record.image_status, "ready")
        self.assertEqual(record.channels["instagram"]["hashtags"], ["#restaurantowners", "#pricegap"])
        gateway.generate.assert_called_once()
        gateway.generate_image.assert_called_once()
