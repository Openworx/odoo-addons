"""Clients that extract invoice data through an AI provider.

Every client speaks the OpenAI chat protocol; the subclasses only define what
a provider does differently. A new provider is a subclass plus an entry in
``CLIENTS``.
"""
import json
import re

import requests

TIMEOUT = 120

# The prompts are in Dutch on purpose: the supported models were tested with
# exactly this text. They are never shown to users.
SYSTEM_PROMPT = (
    "Je bent een nauwkeurige factuur-extractie-assistent. Lees de bijgevoegde "
    "leveranciersfactuur en geef de gegevens terug als EEN JSON-object dat exact "
    "voldoet aan het opgegeven schema. Regels: gebruik ISO-datums (YYYY-MM-DD); "
    "getallen als decimalen met een punt, zonder duizendtalscheiding of "
    "valutasymbool; btw-percentage als getal (bijv. 21 voor 21%); als een veld "
    "ontbreekt gebruik null; verzin niets. De factuur kan in het Nederlands, "
    "Engels, Duits of Frans zijn. 'supplier' is de verkoper/leverancier, niet de "
    "klant/ontvanger. 'document_type' is credit_note voor een creditnota of "
    "creditfactuur, anders invoice. 'unit_price' en 'line_total' zijn exclusief "
    "btw. Neem mintekens over zoals ze op het document staan."
)
USER_PROMPT = "Extraheer de factuurgegevens uit dit document en geef alleen JSON terug."

_NSTR = {"type": ["string", "null"]}
_NNUM = {"type": ["number", "null"]}

INVOICE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "document_type": {"type": "string", "enum": ["invoice", "credit_note"]},
        "supplier_name": _NSTR,
        "supplier_vat": _NSTR,
        "supplier_iban": _NSTR,
        "supplier_email": _NSTR,
        "supplier_address": _NSTR,
        "invoice_number": _NSTR,
        "invoice_date": _NSTR,
        "due_date": _NSTR,
        "currency": _NSTR,
        "payment_reference": _NSTR,
        "lines": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "description": _NSTR,
                    "quantity": _NNUM,
                    "unit_price": _NNUM,
                    "tax_percent": _NNUM,
                    "line_total": _NNUM,
                },
                "required": [
                    "description", "quantity", "unit_price",
                    "tax_percent", "line_total",
                ],
            },
        },
        "untaxed_amount": _NNUM,
        "tax_amount": _NNUM,
        "total_amount": _NNUM,
    },
    "required": [
        "document_type", "supplier_name", "supplier_vat", "supplier_iban", "supplier_email",
        "supplier_address", "invoice_number", "invoice_date", "due_date",
        "currency", "payment_reference", "lines", "untaxed_amount",
        "tax_amount", "total_amount",
    ],
}


class OcrError(Exception):
    """Error while calling the provider or reading its answer."""


def _no_translation(source, *args):
    return source % args if args else source


def _as_data_url(content_b64, mimetype="application/pdf"):
    """Return the content as a ``data:<mimetype>;base64,...`` URL."""
    if isinstance(content_b64, bytes):
        content_b64 = content_b64.decode("ascii")
    return "data:%s;base64,%s" % (mimetype, content_b64)


class OpenAICompatibleClient:
    """Base client for any server with an OpenAI-compatible chat API."""

    label = "AI provider"
    default_base_url = ""
    default_model = ""
    api_key_required = False  # local servers often have no key

    def __init__(self, *, base_url=None, api_key=None, model=None, translate=None, **options):
        self.base_url = (base_url or self.default_base_url).rstrip("/")
        self.api_key = api_key
        self.model = model or self.default_model
        self.options = options
        self._ = translate or _no_translation

    # -- Customizable per provider ----------------------------------------- #
    def _pdf_part(self, pdf_b64, filename):
        return {
            "type": "file",
            "file": {
                "filename": filename or "invoice.pdf",
                "file_data": _as_data_url(pdf_b64),
            },
        }

    def _extra_payload(self):
        """Provider-specific fields for the request."""
        # No ``temperature``: the GPT-5 models reject any non-default value.
        return {}

    def _extra_headers(self):
        return {}

    # -- Request ------------------------------------------------------------ #
    def build_payload(self, content_b64, filename, mimetype="application/pdf"):
        if mimetype == "application/pdf":
            document = self._pdf_part(content_b64, filename)
        else:
            document = {
                "type": "image_url",
                "image_url": {"url": _as_data_url(content_b64, mimetype)},
            }
        return {
            "model": self.model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": [
                    {"type": "text", "text": USER_PROMPT},
                    document,
                ]},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "invoice",
                    "strict": True,
                    "schema": INVOICE_SCHEMA,
                },
            },
            **self._extra_payload(),
        }

    def extract(self, content_b64, filename, mimetype="application/pdf"):
        """Send the document to the provider and return the invoice data as a dict."""
        if self.api_key_required and not self.api_key:
            raise OcrError(self._("No API key set for %s.", self.label))
        if not self.base_url or not self.model:
            raise OcrError(self._("Enter a base URL and a model."))
        headers = self._extra_headers()
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        try:
            resp = requests.post(
                self.base_url + "/chat/completions", headers=headers,
                json=self.build_payload(content_b64, filename, mimetype), timeout=TIMEOUT)
        except requests.RequestException as e:
            raise OcrError(self._("Could not reach %s: %s", self.label, e)) from e
        if resp.status_code != 200:
            raise OcrError(self._http_error_message(resp))
        try:
            data = resp.json()
        except ValueError as e:
            raise OcrError(self._("Invalid (non-JSON) answer from %s: %s", self.label, e)) from e
        return parse_invoice_json(self._message_content(data), self._)

    def _message_content(self, data):
        """Get the answer text from a chat completion."""
        try:
            choice = data["choices"][0]
            content = choice["message"].get("content")
        except (KeyError, IndexError, TypeError, AttributeError) as e:
            raise OcrError(self._("Unexpected response structure from %s.", self.label)) from e
        if choice.get("finish_reason") == "length":
            raise OcrError(self._("The answer from %s was cut off; the document is too long.", self.label))
        # Some providers return the content as a list of parts.
        if isinstance(content, list):
            content = "".join(
                part.get("text") or "" for part in content if isinstance(part, dict)
            )
        if not content or not content.strip():
            raise OcrError(self._("%s returned an empty response.", self.label))
        return content

    def _http_error_message(self, resp):
        """Turn a failed request into a readable message."""
        try:
            body = resp.json()
        except ValueError:
            body = None
        error = body.get("error") if isinstance(body, dict) else None
        if isinstance(error, dict):
            detail = error.get("message")
        else:
            detail = error or (isinstance(body, dict) and body.get("message"))
        if not isinstance(detail, str):
            detail = json.dumps(body) if body else (resp.text or "")
        hint = {
            401: self._("Invalid API key."),
            402: self._("Insufficient credit."),
            403: self._("Access denied by the provider."),
            404: self._("Model or URL not found."),
            429: self._("Rate limit reached; try again later."),
        }.get(resp.status_code, "")
        parts = [self._("%s error %s.", self.label, resp.status_code), hint, detail[:300]]
        return " ".join(part for part in parts if part)


class OpenRouterClient(OpenAICompatibleClient):
    label = "OpenRouter"
    default_base_url = "https://openrouter.ai/api/v1"
    default_model = "mistralai/mistral-small-2603"
    api_key_required = True

    def _extra_payload(self):
        payload = {"temperature": 0}
        # With ``auto`` OpenRouter decides: the model itself or a PDF parser.
        engine = self.options.get("pdf_engine")
        if engine and engine != "auto":
            payload["plugins"] = [{"id": "file-parser", "pdf": {"engine": engine}}]
        if self.options.get("privacy_strict"):
            payload["zdr"] = True
            payload["provider"] = {"data_collection": "deny"}
        return payload

    def _extra_headers(self):
        return {"X-Title": "Odoo Invoice OCR"}


class MistralClient(OpenAICompatibleClient):
    label = "Mistral"
    default_base_url = "https://api.mistral.ai/v1"
    default_model = "mistral-small-latest"
    api_key_required = True

    def _pdf_part(self, pdf_b64, filename):
        return {"type": "document_url", "document_url": _as_data_url(pdf_b64)}

    def _extra_payload(self):
        return {"temperature": 0}


CLIENTS = {
    "openrouter": OpenRouterClient,
    "mistral": MistralClient,
    "openai": OpenAICompatibleClient,
}


def parse_invoice_json(content, _=_no_translation):
    """Read the JSON object from the model text, also with text around it."""
    text = content.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    for candidate in (text, text[start:end + 1] if start != -1 else ""):
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return data
    raise OcrError(_("No valid JSON found in the answer of the model."))


def build_sample_pdf(lines):
    """Build a minimal one-page PDF with the given ASCII lines."""
    text = " T* ".join(
        "(%s) Tj" % re.sub(r"([\\()])", r"\\\1", line) for line in lines)
    stream = ("BT /F1 12 Tf 16 TL 50 780 Td %s ET" % text).encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R"
        b" /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    pdf, offsets = b"%PDF-1.4\n", []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf += b"%d 0 obj\n%s\nendobj\n" % (number, obj)
    xref = len(pdf)
    pdf += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    pdf += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    pdf += b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1, xref)
    return pdf
