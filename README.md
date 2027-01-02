# Openworx Odoo addons

| Module | Purpose |
|---|---|
| ow_account_invoice_partner | Email invoices to the customer's invoice contact |
| ow_ai | AI assistant in Discuss that reads Odoo data and changes it after confirmation, on any OpenAI-compatible provider |
| ow_invoice_ocr | Reads vendor bills (PDF or image) with AI and fills in the draft bill, via OpenRouter, Mistral or any OpenAI-compatible provider |
| ow_mail | Mail client in the Odoo backend (IMAP/SMTP, multiple accounts, tags, safe mode) |
| ow_mail_oauth | OAuth2 (Gmail / Microsoft 365) for ow_mail accounts |
| ow_mcp_server | MCP server: exposes models and records safely to AI clients |
| ow_mcp_oauth | OAuth 2.1 authorization server with Dynamic Client Registration for ow_mcp_server |
| ow_payment_mollie_sepa | SEPA Direct Debit via Mollie: mandates (online request, printable form), collection batches and automatic booking of invoices. Requires `payment_mollie_official` from [mollie/mollie-odoo](https://github.com/mollie/mollie-odoo/tree/19.0) |
| ow_report_designer | Drag-and-drop PDF report designer: design documents visually, print them instead of Odoo's standard reports, with built-in templates for quotations, invoices, delivery slips and purchase orders |
| ow_shield | Web application firewall and security suite: request filtering, public blocklists, brute-force and master-password protection, session control, alerts on critical changes by e-mail and chat (ntfy, Mattermost, Slack, Google Chat), security scans. [Suggested blocklists](ow_shield/README.md) |
| ow_security_txt | `/.well-known/security.txt` (RFC 9116) |

One branch per Odoo version (`18.0`, `19.0`, `20.0`). The 19.0 and 20.0 code of `ow_ai`, `ow_mcp_server` and
`ow_security_txt` is mirrored from the internal Openworx repository where the production version is
maintained; changes there land here as one commit per release.
