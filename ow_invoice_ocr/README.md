# Invoice OCR

Reads vendor bills (PDF or image) in **Odoo 19 Community** with an AI model and fills in
the **draft** vendor bill, for you to check before posting. Works with OpenRouter, Mistral
or any OpenAI-compatible server.

The user interface is available in English and Dutch.

## How it works

1. Create a vendor bill as usual: upload, drag and drop, or email to the journal.
2. Click **Digitize Document** (mode *On demand only*), or let it happen by itself
   (mode *Automatically*). PDF, JPEG, PNG and WebP are supported.
3. The document is read in the background. Vendor, dates, reference, lines, taxes and IBAN
   are filled in and the bill refreshes by itself. The extracted data is logged in the chatter.
4. **You check and post the bill.** The module never posts anything itself.

Good to know:

- Fields and lines that were already filled in are kept.
- **Points to check** are shown at the top of the draft bill, for example when the total or
  the tax amount differs from the document.
- **Taxes:** only purchase taxes that were really charged are used. With 0%, an unknown rate or
  a foreign VAT number the tax stays empty and you get a message. Only a fiscal position with
  reverse charge is applied automatically at 0%.
- **Credit notes** are recognized, also with negative amounts, and converted.
- **IBAN:** a known bank account is never replaced. A different, archived or invalid IBAN is
  reported and not linked. A new IBAN is always untrusted.
- An electronic invoice (UBL, Factur-X) takes priority and is not sent to the AI.
- If it fails, the reason is shown on the bill and you can click **Digitize Again**.
- An unknown vendor is created, even if the user may not create contacts.
- In the mode *Automatically*, every email with a PDF to the journal starts a paid request.

## Configuration

1. **Invoicing → Configuration → Accounting → AI Providers**: add a provider (system
   administrators only).
2. **Test Connection** lets the model read a sample invoice with a random number, so only a
   model that really reads the PDF passes. This is a small paid request.
3. **Settings → Invoicing → Digitization**: choose per company the mode, the provider and
   optionally one line per tax rate.

| Type | PDF handling | Details |
|---|---|---|
| OpenRouter | the model itself or a PDF parser of OpenRouter | choice of PDF engine; *Strict Privacy* = `zdr` + `data_collection: deny` |
| Mistral | Mistral reads the PDF with its own OCR | needs an API key from Mistral |
| OpenAI-compatible | the model has to read PDFs itself | also local servers; API key optional |

Tested with the real models through OpenRouter: `mistralai/mistral-small-2603` and
`mistralai/mistral-5-nano`. The direct Mistral connection and other OpenAI-compatible servers
are only covered by automated tests with mocked answers.

> **Privacy:** the whole document is sent to the provider you choose. With OpenRouter, enable
> *Strict Privacy* for sensitive data.

## Tests

```bash
odoo -d test -i ow_invoice_ocr --test-tags /ow_invoice_ocr --stop-after-init
```

The JavaScript tests run at `/web/tests?filter="@ow_invoice_ocr"`.

## License

LGPL-3
