import io
from unittest.mock import patch

import requests

from odoo.tests import BaseCase, tagged
from odoo.tools.pdf import PdfFileReader

from ..services import ocr_client as oc
from .common import SAMPLE, FakeResp, ok_resp


class ClientCase(BaseCase):
    def _extract(self, client, response):
        """Run an extraction with a mocked answer."""
        kwargs = {"side_effect": response} if isinstance(response, Exception) else {"return_value": response}
        with patch.object(oc.requests, "post", **kwargs) as post:
            self.post = post
            return client.extract("QkFTRTY0", "f.pdf")


@tagged("post_install", "-at_install")
class TestParseInvoiceJson(BaseCase):
    def test_plain_json(self):
        self.assertEqual(oc.parse_invoice_json(SAMPLE)["supplier_name"], "ACME BV")

    def test_fenced_json(self):
        fenced = "```json\n" + SAMPLE + "\n```"
        self.assertEqual(oc.parse_invoice_json(fenced)["invoice_number"], "2026-0042")

    def test_json_with_surrounding_text(self):
        noisy = "Here is the result:\n" + SAMPLE + "\nYou're welcome!"
        self.assertEqual(oc.parse_invoice_json(noisy)["total_amount"], 242.0)

    def test_invalid_json_raises(self):
        for text in ("no json here", "[]", "null", '{"a": '):
            with self.subTest(text=text), self.assertRaises(oc.OcrError):
                oc.parse_invoice_json(text)


@tagged("post_install", "-at_install")
class TestOpenRouterClient(ClientCase):
    def _client(self, **kwargs):
        return oc.OpenRouterClient(**{"api_key": "sk-test", "model": "m", **kwargs})

    def test_auto_engine_has_no_plugins(self):
        payload = self._client(pdf_engine="auto").build_payload("QkFTRTY0", "f.pdf")
        self.assertNotIn("plugins", payload)
        self.assertNotIn("zdr", payload)
        file_part = payload["messages"][1]["content"][1]
        self.assertEqual(file_part["type"], "file")
        self.assertEqual(
            file_part["file"]["file_data"], "data:application/pdf;base64,QkFTRTY0")

    def test_explicit_engine_adds_plugins(self):
        payload = self._client(pdf_engine="mistral-ocr").build_payload("QkFTRTY0", "f.pdf")
        self.assertEqual(
            payload["plugins"], [{"id": "file-parser", "pdf": {"engine": "mistral-ocr"}}])

    def test_privacy_strict_adds_provider_and_zdr(self):
        payload = self._client(privacy_strict=True).build_payload("QkFTRTY0", "f.pdf")
        self.assertTrue(payload["zdr"])
        self.assertEqual(payload["provider"], {"data_collection": "deny"})

    def test_default_model_used_when_blank(self):
        payload = self._client(model=None).build_payload("QkFTRTY0", "f.pdf")
        self.assertEqual(payload["model"], oc.OpenRouterClient.default_model)

    def test_happy_path(self):
        result = self._extract(self._client(), ok_resp("```json\n" + SAMPLE + "\n```"))
        self.assertEqual(result["supplier_vat"], "NL001234567B01")
        self.assertEqual(len(result["lines"]), 1)
        self.assertEqual(
            self.post.call_args.args[0], "https://openrouter.ai/api/v1/chat/completions")
        self.assertEqual(
            self.post.call_args.kwargs["headers"]["Authorization"], "Bearer sk-test")

    def test_missing_api_key_raises(self):
        with self.assertRaises(oc.OcrError):
            self._extract(self._client(api_key=""), ok_resp(SAMPLE))
        self.post.assert_not_called()

    def test_http_401_raises_with_hint(self):
        with self.assertRaisesRegex(oc.OcrError, "OpenRouter error 401. Invalid API key. no key"):
            self._extract(self._client(), FakeResp(401, {"error": {"message": "no key"}}))

    def test_empty_content_raises(self):
        with self.assertRaises(oc.OcrError):
            self._extract(self._client(), ok_resp("   "))

    def test_content_as_list_parts(self):
        result = self._extract(self._client(), ok_resp([{"type": "text", "text": SAMPLE}]))
        self.assertEqual(result["currency"], "EUR")

    def test_truncated_answer_raises(self):
        with self.assertRaisesRegex(oc.OcrError, "cut off"):
            self._extract(self._client(), ok_resp(SAMPLE, finish_reason="length"))

    def test_network_and_format_errors(self):
        for response in (
            requests.ConnectionError("down"), FakeResp(200), FakeResp(200, {}),
            FakeResp(500, text="<html>"), FakeResp(400, {"error": "text"}),
            FakeResp(422, {"detail": [{"msg": "x"}]}), FakeResp(400, ["list"]),
        ):
            with self.subTest(response=response), self.assertRaises(oc.OcrError):
                self._extract(self._client(), response)


@tagged("post_install", "-at_install")
class TestOtherClients(ClientCase):
    def test_mistral_request(self):
        client = oc.MistralClient(api_key="k", model="mistral-5-nano")
        result = self._extract(client, ok_resp(SAMPLE))
        self.assertEqual(result["supplier_name"], "ACME BV")
        self.assertEqual(
            self.post.call_args.args[0], "https://api.mistral.ai/v1/chat/completions")
        payload = self.post.call_args.kwargs["json"]
        self.assertEqual(payload["model"], "mistral-5-nano")
        self.assertEqual(payload["messages"][1]["content"][1], {
            "type": "document_url",
            "document_url": "data:application/pdf;base64,QkFTRTY0",
        })

    def test_images_are_sent_as_image(self):
        for client_class in oc.CLIENTS.values():
            with self.subTest(client=client_class.label):
                payload = client_class(base_url="http://x", model="m").build_payload(
                    "QQ==", "receipt.png", "image/png")
                self.assertEqual(payload["messages"][1]["content"][1], {
                    "type": "image_url",
                    "image_url": {"url": "data:image/png;base64,QQ=="},
                })

    def test_openai_compatible_without_key(self):
        client = oc.OpenAICompatibleClient(
            base_url="http://localhost:11434/v1/", model="local", privacy_strict=True,
            pdf_engine="mistral-ocr")
        self._extract(client, ok_resp(SAMPLE))
        self.assertEqual(
            self.post.call_args.args[0], "http://localhost:11434/v1/chat/completions")
        self.assertNotIn("Authorization", self.post.call_args.kwargs["headers"])
        # OpenRouter fields do not belong in requests to other providers.
        self.assertEqual(
            set(self.post.call_args.kwargs["json"]), {"model", "messages", "response_format"})

    def test_sample_pdf_is_readable(self):
        pdf = oc.build_sample_pdf(["Number (A\\1)", "Total"])
        text = PdfFileReader(io.BytesIO(pdf)).pages[0].extract_text()
        self.assertIn("Number (A\\1)", text)
        self.assertIn("Total", text)
