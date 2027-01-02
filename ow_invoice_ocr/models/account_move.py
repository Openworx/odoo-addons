import base64
import json
import logging
import math
import re

from markupsafe import Markup

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

OCR_MIMETYPES = ('application/pdf', 'image/jpeg', 'image/png', 'image/webp')


class AccountMove(models.Model):
    _inherit = 'account.move'

    ow_ocr_state = fields.Selection(
        selection=[
            ('queued', "Queued"),
            ('processing', "Processing"),
            ('done', "Digitized"),
            ('failed', "Failed"),
        ],
        string="Digitization", copy=False, readonly=True, index='btree_not_null',
    )
    ow_ocr_error = fields.Char(string="Digitization Error", copy=False, readonly=True)
    ow_ocr_warnings = fields.Text(string="Points to Check", copy=False, readonly=True)
    ow_ocr_lang = fields.Char(string="Language of Digitization Messages", copy=False, readonly=True)
    ow_ocr_can_digitize = fields.Boolean(string="Can Be Digitized", compute='_compute_ow_ocr_can_digitize')
    ow_ocr_raw = fields.Text(
        string="AI Extraction (raw JSON)",
        copy=False,
        readonly=True,
        help="The raw JSON that the AI model read from the document. For "
             "checking and debugging; not copied.",
    )

    # ------------------------------------------------------------------ #
    # Start: button or automatic                                         #
    # ------------------------------------------------------------------ #
    @api.depends('state', 'move_type', 'ow_ocr_state', 'company_id',
                 'message_main_attachment_id', 'attachment_ids.mimetype')
    def _compute_ow_ocr_can_digitize(self):
        for move in self:
            move.ow_ocr_can_digitize = bool(
                move.state == 'draft'
                and move.ow_ocr_state in (False, 'failed')
                and move._ow_ocr_enabled()
                and move._ow_ocr_get_attachment()
            )

    def _ow_ocr_enabled(self, modes=('manual', 'auto')):
        """Whether digitizing is enabled for this document in one of the modes."""
        self.ensure_one()
        # sudo: accountants may not read the provider (it holds the API key); this
        # only checks whether there is an active one.
        company = self.company_id.sudo()
        return (
            self.is_purchase_document(include_receipts=True)
            and company.ow_ocr_mode in modes
            and company.ow_ocr_provider_id.active
        )

    def _ow_ocr_get_attachment(self):
        """The main attachment if it is readable, else the first one that is."""
        self.ensure_one()
        attachments = self.message_main_attachment_id | self.attachment_ids
        return attachments.filtered(lambda a: a.mimetype in OCR_MIMETYPES)[:1]

    def action_ow_ocr_digitize(self):
        """Queue the documents; also used for a new attempt."""
        for move in self:
            if not move.ow_ocr_can_digitize:
                raise UserError(_(
                    "This document cannot be digitized. It must be a draft vendor "
                    "bill with a PDF or an image."))
        self._ow_ocr_enqueue()

    def action_ow_ocr_refresh(self):
        return {'type': 'ir.actions.client', 'tag': 'soft_reload'}

    def _ow_ocr_enqueue(self):
        for move in self:
            # The cron runs as superuser; remember the language of who asked for it.
            user = self.env.user if self.env.uid != SUPERUSER_ID else move.company_id.partner_id
            move.write({
                'ow_ocr_state': 'queued', 'ow_ocr_error': False, 'ow_ocr_warnings': False,
                'ow_ocr_lang': user.lang,
            })
        self.env.ref('ow_invoice_ocr.ir_cron_ow_ocr')._trigger()

    def _get_edi_decoder(self, file_data, new=False):
        # An electronic invoice (UBL, Factur-X) is more exact, so it goes first.
        decoder = super()._get_edi_decoder(file_data, new=new)
        if (
            not decoder
            and len(self) == 1
            and file_data['mimetype'] in OCR_MIMETYPES
            and self.state == 'draft'
            and not self.ow_ocr_state
            and not self.invoice_line_ids
            and self._ow_ocr_enabled(modes=('auto',))
        ):
            return {'priority': 5, 'decoder': self._ow_ocr_decoder}
        return decoder

    @staticmethod
    def _ow_ocr_decoder(invoice, file_data, new):
        invoice._ow_ocr_enqueue()

    # ------------------------------------------------------------------ #
    # Processing in the cron                                             #
    # ------------------------------------------------------------------ #
    @api.model
    def _cron_ow_ocr_process(self):
        """Process the queue, with a commit per document."""
        cron = self.env['ir.cron']
        # Only one run is active at a time, so anything 'processing' was interrupted.
        for move in self.search([('ow_ocr_state', '=', 'processing')]):
            move = move.with_context(lang=move.ow_ocr_lang)
            move._ow_ocr_set_failed(move.env._("Processing was interrupted. Please try again."))
        queue = self.search([('ow_ocr_state', '=', 'queued')], order='id')
        cron._commit_progress(remaining=len(queue))
        for move in queue:
            move = move.with_company(move.company_id).with_context(lang=move.ow_ocr_lang)
            try:
                move._ow_ocr_process()
                self.env.flush_all()
            except Exception as e:  # one document must not stop the queue
                self.env.cr.rollback()
                if isinstance(e, UserError):
                    message = str(e)
                else:
                    _logger.exception("Digitizing account.move %s failed", move.id)
                    message = move.env._("Unexpected error. Try again or fill in the bill yourself.")
                move.exists()._ow_ocr_set_failed(message)
            if not cron._commit_progress(1):
                break

    def _ow_ocr_set_failed(self, message):
        self.write({'ow_ocr_state': 'failed', 'ow_ocr_error': message})

    def _ow_ocr_process(self):
        """Read the attachment and complete the bill."""
        self.ensure_one()
        if not self.exists() or self.ow_ocr_state != 'queued':
            return
        attachment = self._ow_ocr_get_attachment()
        if self.state != 'draft' or not attachment or not self._ow_ocr_enabled():
            raise UserError(_(
                "The document is no longer a draft, has no readable attachment, or "
                "digitizing is disabled."))
        self.ow_ocr_state = 'processing'
        # sudo: only administrators can read the provider with its API key.
        provider = self.company_id.sudo().ow_ocr_provider_id
        content, name, mimetype = base64.b64encode(attachment.raw or b''), attachment.name, attachment.mimetype
        # No open transaction during the request, which can take up to two minutes.
        self.env['ir.cron']._commit_progress()
        data = provider._extract_invoice(content, name, mimetype)
        # New transaction, so that changes made by the user are visible.
        self.env['ir.cron']._commit_progress()
        self.env.invalidate_all()
        if not self.exists():
            return
        if self.state != 'draft':
            raise UserError(_("The bill was already processed while it was being digitized."))
        self._ow_ocr_fill(data)

    def _ow_ocr_fill(self, data):
        """Fill in empty fields only; what the user entered is kept."""
        self.ensure_one()
        company = self.company_id
        keep_lines = bool(self.invoice_line_ids)
        sign, warnings = self._ow_ocr_apply_document_type(data, keep_lines)
        vals = {
            'ref': data.get('invoice_number'),
            'invoice_date': self._ow_ocr_parse_date(data.get('invoice_date')),
            'payment_reference': data.get('payment_reference'),
        }
        if not self.invoice_date:
            vals['invoice_date_due'] = self._ow_ocr_parse_date(data.get('due_date'))
        vals = {
            key: value for key, value in vals.items()
            if value and (key == 'invoice_date_due' or not self[key])
        }
        new_partner = False
        if not self.partner_id:
            partner, warning = self._ow_ocr_find_or_create_partner(data, company)
            vals['partner_id'] = partner.id
            if warning:
                new_partner = bool(partner)
                warnings.append(warning)
        if not keep_lines:
            currency = self._ow_ocr_match_currency(data.get('currency'))
            if currency:
                vals['currency_id'] = currency.id
        self.write(vals)
        if keep_lines:
            warnings.append(_("The bill already had lines; they were not changed."))
        else:
            line_cmds, line_warnings = self._ow_ocr_build_lines(data, company, sign)
            self.write({'invoice_line_ids': line_cmds})
            warnings += line_warnings
        warnings += self._ow_ocr_set_partner_bank(data, new_partner)
        warnings += self._ow_ocr_check_totals(data)
        self.write({
            'ow_ocr_state': 'done',
            'ow_ocr_error': False,
            'ow_ocr_warnings': '\n'.join('• %s' % warning for warning in warnings) or False,
            'ow_ocr_raw': json.dumps(data, ensure_ascii=False, indent=2),
        })
        self._ow_ocr_post_summary(data, warnings)

    # ------------------------------------------------------------------ #
    # Converting the data                                                #
    # ------------------------------------------------------------------ #
    def _ow_ocr_apply_document_type(self, data, keep_lines):
        """Turn the bill into a credit note if the document is one.

        Odoo expects positive amounts on a credit note, while vendors also print
        them as negative. Returns the sign for the lines.
        """
        to_float = self._ow_ocr_to_float
        amounts = [to_float(data.get('total_amount')), to_float(data.get('untaxed_amount'))]
        lines = data.get('lines') if isinstance(data.get('lines'), list) else []
        amounts.append(sum(
            to_float(line.get('line_total'), default=0.0) for line in lines if isinstance(line, dict)))
        negative = next((amount for amount in amounts if amount), 0.0) < 0
        is_credit = negative or data.get('document_type') == 'credit_note'
        sign = -1 if negative else 1
        if is_credit == (self.move_type == 'in_refund'):
            return sign, []
        if not is_credit:
            return sign, [_("The document looks like a regular invoice, not a credit note.")]
        if keep_lines or self.posted_before or self.move_type != 'in_invoice':
            return sign, [_("The document looks like a credit note; change the type yourself.")]
        # Same steps as Odoo's action_switch_move_type.
        self.name = False
        self.move_type = 'in_refund'
        return sign, [_("Recognized as a credit note; the bill was converted.")]

    def _ow_ocr_find_or_create_partner(self, data, company):
        Partner = self.env['res.partner']
        name = (data.get('supplier_name') or '').strip()
        vat = (data.get('supplier_vat') or '').strip()

        # The cron runs as superuser: filter on company explicitly.
        company_domain = Partner._check_company_domain(company)
        partner = Partner.browse()
        if vat:
            norm = self._ow_ocr_normalize_vat(vat)
            partner = Partner.search([*company_domain, ('vat', '!=', False)]).filtered(
                lambda p: self._ow_ocr_normalize_vat(p.vat) == norm
            )[:1]
        if not partner and name:
            partner = Partner.search([*company_domain, ('name', '=ilike', name)], limit=1)
        if partner:
            return partner, None
        if not name and not vat:
            return Partner, _("No vendor recognized; fill it in manually.")

        vals = {
            'name': name or vat,
            'company_type': 'company',
            'supplier_rank': 1,
        }
        if vat:
            vals['vat'] = vat
        if data.get('supplier_email'):
            vals['email'] = data['supplier_email']
        if data.get('supplier_address'):
            vals['street'] = data['supplier_address']
        partner = Partner.create(vals)
        return partner, _(
            "New vendor created: %s — check the details."
        ) % partner.display_name

    def _ow_ocr_set_partner_bank(self, data, new_partner):
        """Link the IBAN, but never silently replace a known account."""
        iban = re.sub(r'[^A-Z0-9]', '', str(data.get('supplier_iban') or '').upper())
        partner = self.commercial_partner_id
        # On a credit note this is our own account, which receives the refund.
        if not iban or not partner or self.move_type == 'in_refund':
            return []
        if not self._ow_ocr_is_valid_iban(iban):
            return [_("Bank account %s is not a valid IBAN and was not linked.", iban)]
        banks = self.env['res.partner.bank'].with_context(active_test=False).search([
            *self.env['res.partner.bank']._check_company_domain(self.company_id),
            ('partner_id', '=', partner.id),
        ])
        bank = banks.filtered(lambda b: b.sanitized_acc_number == iban)[:1]
        if bank.active:
            self.partner_bank_id = bank
            return []
        if bank:
            return [_("IBAN %s is archived for this vendor and was not linked.", iban)]
        known = banks.filtered('active')
        if known:
            return [_(
                "Caution: IBAN %(new)s on the document differs from the known account "
                "(%(known)s) and was not linked. Check this with the vendor, using a "
                "phone number you already had.",
                new=iban, known=', '.join(known.mapped('acc_number')))]
        self.partner_bank_id = self.env['res.partner.bank'].create({
            'acc_number': iban, 'partner_id': partner.id,
        })
        if new_partner:
            return []  # already covered by the message about the new vendor
        return [_("IBAN %s is new for this vendor. Check it before you pay.", iban)]

    @staticmethod
    def _ow_ocr_is_valid_iban(iban):
        """Check the format and the check digits, to catch misread numbers."""
        if not re.fullmatch(r'[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}', iban):
            return False
        return int(''.join(str(int(char, 36)) for char in iban[4:] + iban[:4])) % 97 == 1

    def _ow_ocr_build_lines(self, data, company, sign=1):
        """Build the lines; ``sign`` is -1 if the amounts are printed as negative."""
        to_float = self._ow_ocr_to_float
        warnings = []
        label = (_("Bill %s") % (data.get('invoice_number') or '')).strip()
        raw_lines = data.get('lines') if isinstance(data.get('lines'), list) else []
        lines = []
        for line in raw_lines:
            if not isinstance(line, dict):
                continue
            quantity = to_float(line.get('quantity'), default=1.0) or 1.0
            total = to_float(line.get('line_total'))
            price = to_float(line.get('unit_price'))
            if price is None:
                price = (total or 0.0) / quantity
            if sign < 0:
                if quantity < 0:
                    quantity = -quantity
                else:
                    price = -price
            lines.append({
                'name': (line.get('description') or '').strip() or _("Bill line"),
                'quantity': quantity,
                'price': price,
                'total': quantity * price if total is None else sign * total,
                'percent': to_float(line.get('tax_percent')),
            })
        if not lines:
            untaxed = to_float(data.get('untaxed_amount'))
            if untaxed is None:
                untaxed = to_float(data.get('total_amount'), default=0.0) - to_float(
                    data.get('tax_amount'), default=0.0)
            lines = [{'name': label, 'quantity': 1.0, 'price': sign * untaxed,
                      'total': sign * untaxed, 'percent': None}]
            warnings.append(_("No bill lines recognized; created a single summary line."))

        if all(line['percent'] is None for line in lines):
            percent = self._ow_ocr_derive_percent(data, company)
            for line in lines:
                line['percent'] = percent

        if company.sudo().ow_ocr_single_line_per_tax and raw_lines:
            totals = {}
            for line in lines:
                totals[line['percent']] = totals.get(line['percent'], 0.0) + line['total']
            lines = [{
                'name': label if percent is None else _(
                    "%(label)s (tax %(pct)g%%)", label=label, pct=percent),
                'quantity': 1.0,
                'price': self.currency_id.round(total),
                'percent': percent,
            } for percent, total in totals.items()]

        commands, taxes = [], {}
        for line in lines:
            percent = line['percent']
            if percent not in taxes:
                taxes[percent], warning = self._ow_ocr_find_tax(percent, data, company)
                if warning:
                    warnings.append(warning)
            tax, price = taxes[percent], line['price']
            if tax.price_include:  # the prices that were read exclude tax
                price *= 1 + tax.amount / 100
            commands.append(fields.Command.create({
                'name': line['name'],
                'quantity': line['quantity'],
                'price_unit': price,
                # Always explicit, otherwise Odoo fills in the default tax itself.
                'tax_ids': [fields.Command.set(tax.ids)],
            }))
        return commands, warnings

    def _ow_ocr_tax_domain(self, company):
        return [
            *self.env['account.tax']._check_company_domain(company),
            ('type_tax_use', '=', 'purchase'),
            ('amount_type', '=', 'percent'),
            ('country_id', '=', company.account_fiscal_country_id.id),
        ]

    def _ow_ocr_derive_percent(self, data, company):
        """Derive the tax rate from the totals, if that is an existing rate."""
        untaxed = self._ow_ocr_to_float(data.get('untaxed_amount'))
        tax_amount = self._ow_ocr_to_float(data.get('tax_amount'))
        if not untaxed or tax_amount is None:
            return None
        percent = tax_amount / untaxed * 100
        if not percent:
            return 0.0
        rates = self.env['account.tax'].search(self._ow_ocr_tax_domain(company)).mapped('amount')
        return next((rate for rate in rates if rate and abs(rate - percent) < 0.1), None)

    def _ow_ocr_find_tax(self, percent, data, company):
        """Find the purchase tax for the rate on the document.

        :return: (tax or empty, warning or None). When in doubt the tax stays
            empty: a wrong choice would end up unnoticed in the tax return.
        """
        Tax = self.env['account.tax']

        def net_rate(tax):
            # With reverse charge the lines cancel each other out: 0% net.
            lines = tax.invoice_repartition_line_ids.filtered(lambda l: l.repartition_type == 'tax')
            return tax.amount * sum(lines.mapped('factor_percent')) / 100

        if percent is None:
            return Tax, _("The tax rate could not be read; choose the tax yourself.")
        if not percent:
            # 0% does not tell exempt, reverse charge or EU apart. Only the fiscal
            # position of the vendor is conclusive.
            mapped = self.fiscal_position_id.map_tax(company.account_purchase_tax_id)
            if self.fiscal_position_id and mapped and not any(net_rate(tax) for tax in mapped):
                return mapped, None
            return Tax, _("The document charges 0% tax (exempt, reverse charge or EU); choose the tax yourself.")

        vat = self._ow_ocr_normalize_vat(data.get('supplier_vat'))
        country_code = company.account_fiscal_country_id.code
        country_code = {'GR': 'EL'}.get(country_code, country_code)  # different VAT prefix
        if country_code and vat[:2].isalpha() and vat[:2] != country_code:
            return Tax, _(
                "A vendor with foreign VAT number %(vat)s charges %(pct)g%% tax. You can "
                "usually not deduct it in your own tax return; choose the tax yourself.",
                vat=vat, pct=percent)
        taxes = Tax.search([
            *self._ow_ocr_tax_domain(company), ('amount', '=', percent),
        ]).filtered(lambda tax: abs(net_rate(tax) - percent) < 0.001)
        if not taxes:
            return Tax, _("No purchase tax of %g%% found; choose the tax yourself.", percent)
        default = taxes & company.account_purchase_tax_id
        return (default or taxes.sorted('price_include'))[:1], None

    def _ow_ocr_check_totals(self, data):
        """Compare tax and total with the document, also if Odoo computes zero."""
        warnings = []
        total = self._ow_ocr_to_float(data.get('total_amount'))
        tax = self._ow_ocr_to_float(data.get('tax_amount'))
        if total is None:
            warnings.append(_("The total amount could not be read; check the amounts."))
        for name, read, computed in (
            (_("Total"), total, self.amount_total), (_("Tax amount"), tax, self.amount_tax),
        ):
            # abs: a credit note can be printed with negative amounts.
            if read is not None and abs(abs(computed) - abs(read)) > 0.02:
                warnings.append(_(
                    "%(name)s differs: the document says %(ai).2f, Odoo computes "
                    "%(odoo).2f.", name=name, ai=read, odoo=computed))
        return warnings

    def _ow_ocr_post_summary(self, data, warnings):
        rows = [
            (_("Vendor"), data.get('supplier_name')),
            (_("VAT number"), data.get('supplier_vat')),
            (_("IBAN"), data.get('supplier_iban')),
            (_("Bill number"), data.get('invoice_number')),
            (_("Bill date"), data.get('invoice_date')),
            (_("Due date"), data.get('due_date')),
            (_("Currency"), data.get('currency')),
            (_("Subtotal"), data.get('untaxed_amount')),
            (_("Tax"), data.get('tax_amount')),
            (_("Total"), data.get('total_amount')),
        ]
        body = Markup("<p><b>%s</b></p>") % _("AI extraction — check before posting")
        items = Markup("")
        for label, value in rows:
            items += Markup("<li>%s: %s</li>") % (label, '—' if value in (None, False, '') else value)
        body += Markup("<ul>%s</ul>") % items
        if warnings:
            body += Markup("<p><b>%s</b></p>") % _("Points to check")
            warn_items = Markup("")
            for warning in warnings:
                warn_items += Markup("<li>%s</li>") % warning
            body += Markup("<ul>%s</ul>") % warn_items
        self.message_post(body=body)

    def _ow_ocr_match_currency(self, code):
        if not code:
            return self.env['res.currency'].browse()
        code = str(code).strip().upper()[:3]
        return self.env['res.currency'].with_context(active_test=False).search(
            [('name', '=', code)], limit=1)

    @staticmethod
    def _ow_ocr_normalize_vat(vat):
        return (vat or '').replace(' ', '').replace('.', '').replace('-', '').upper()

    def _ow_ocr_parse_date(self, value):
        if not value:
            return False
        try:
            return fields.Date.to_date(str(value).strip()[:10])
        except Exception:
            return False

    @staticmethod
    def _ow_ocr_to_float(value, default=None):
        """Read an amount, also as text with a currency or separators."""
        if isinstance(value, bool) or value is None:
            return default
        if isinstance(value, (int, float)):
            return float(value) if math.isfinite(value) else default
        text = re.sub(r"[\s']", '', str(value)).replace('\u2212', '-')
        number = re.search(r'\d[\d.,]*', text)
        if not number:
            return default
        negative = '-' in text[:number.start()] or '(' in text[:number.start()] \
            or (text.endswith('-') and not text.endswith((',-', '.-')))
        digits = number.group().rstrip('.,')
        comma, dot = digits.rfind(','), digits.rfind('.')
        if comma >= 0 and dot >= 0:
            decimal = ',' if comma > dot else '.'
        elif comma >= 0:
            # '1,234' is a thousand; '12,5' and '12,50' are decimals.
            decimal = None if re.fullmatch(r'\d{1,3}(,\d{3})+', digits) else ','
        else:
            # The model is told to use a dot as decimal separator.
            decimal = None if digits.count('.') > 1 else '.'
        for separator in {',', '.'} - {decimal}:
            digits = digits.replace(separator, '')
        try:
            result = float(digits.replace(decimal, '.') if decimal else digits)
        except ValueError:
            return default
        return -result if negative else result
