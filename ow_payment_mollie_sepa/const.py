# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl-3.0).

SEPA_ODOO_METHOD_CODE = "sepa_direct_debit"

SEPA_MOLLIE_METHOD_ID = "directdebit"

SEPA_FIRST_PAYMENT_METHOD_CODES = [
    "bancontact",
    "belfius",
    "eps",
    "ideal",
    "kbc",
    "mybank",
    "paybybank",
]

# Payment methods whose Mollie mandate is a SEPA mandate. Cards and PayPal have
# "mdt_" mandates too: the mandate id alone does not make a token a SEPA mandate.
SEPA_MANDATE_METHOD_CODES = [SEPA_ODOO_METHOD_CODE, *SEPA_FIRST_PAYMENT_METHOD_CODES]

MOLLIE_SEPA_MIN_AMOUNT = 0.01
# Mollie minimum amounts for a mandate first payment.
SEPA_MANDATE_DEFAULT_AMOUNT = 0.01
SEPA_MANDATE_AMOUNTS = {"bancontact": 0.02}
MOLLIE_SEPA_DEFAULT_MAX_AMOUNT = 1000.00

LINE_STATE_MAPPING = {
    "draft": "draft",
    "pending": "pending",
    "authorized": "pending",
    "done": "done",
    "cancel": "cancel",
    "error": "failed",
}

ACTIVE_LINE_STATES = ("draft", "pending")

# Max page size allowed by Mollie.
MOLLIE_LIST_LIMIT = 250

# HTTP client errors that do not mean Mollie refused the payment: timeout, a request
# with the same idempotency key still being processed, rate limit.
RETRYABLE_HTTP_STATUSES = (408, 409, 429)

# A cron run resumes where the previous one stopped by skipping what was handled
# less than this long ago; keep these below the interval of the crons.
CHARGE_RETRY_MINUTES = 30
POLL_INTERVAL_MINUTES = 50
DAILY_CHECK_INTERVAL_MINUTES = 20 * 60
