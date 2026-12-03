# Helpdesk Contract Lookup

Contacte 360 provides ERP contact and contract lookup for Helpdesk users.
New tickets received through Odoo's mail gateway also resolve unknown senders
against the ERP automatically.

## Incoming ticket contact assignment

1. Keep the contact identified by Odoo or explicitly supplied by the mail route.
2. Otherwise, find candidates through an exact, case-insensitive search on ERP
   `res.partner.address.email`, including inactive addresses (`active_test=False`).
   Deduplicate their partners, then read and compare each computed `www_email`
   with the normalized sender email. `www_email` cannot be searched directly.
3. If exactly one partner's `www_email` matches, reuse its Odoo contact
   through `som_erp_id`, including archived contacts, or create a contact with its
   ERP name, VAT, email and phone (falling back to mobile).

Existing contacts are never updated or reactivated. The ticket retains the
original sender email even when an existing Odoo contact uses a different email.
No contract is selected automatically.

An address match alone is insufficient: `www_email` returns the first nonempty
address email selected by the ERP. A sender matching only a different address
does not qualify. Uniqueness is checked after filtering by `www_email`.

No match, multiple ERP partners, or an import failure leaves the ticket without
an automatically imported contact. Import failures are isolated so the email
and ticket can still be created; a warning is logged without sender details.

This behavior uses the existing ERP connection settings and applies only during
`helpdesk.ticket.message_new()`. Replies routed to existing tickets do not query
the ERP or change the ticket contact, including tickets initially left unlinked.
Standard Odoo routing through `References` and `In-Reply-To` is unchanged.

## Verification

Run the module tests using `--test-tags=/helpdesk_contract_lookup`. The
`TestLookupMail` suite exercises the native incoming-mail pipeline with a mocked
ERP, including replies, ambiguous partner matches and failed imports.
