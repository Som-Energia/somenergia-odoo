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

## Contract phone calls

Click a contract row or focus it with the keyboard to filter the right-hand
**Phone calls** panel by that contract. Hovering does not change the selection.
The selected row and contract number identify the active filter; **All partner
calls** restores the contact's history. The **Tickets** tab remains partner-scoped.
The holder's phone appears beside their name, using ERP `www_phone` or falling
back to `www_mobile`; it is omitted when neither is available. Missing holder
phone data is fetched in one batch rather than once per contract.
The holder's name opens their ERP contact record in a new tab when the ERP
partner URL template is configured; otherwise it remains plain text.

Linking or registering a call from a contract always assigns its current ERP
holder (`titular`), even when the result card belongs to a payer, member or
administrator. The server resolves the holder and contract directly from the
ERP before writing; failure leaves the existing call unchanged.
Existing local contacts, including archived ones, are reused without updating
or reactivating them.

Contract actions store the ERP contract ID, number and supply address together.
A partner-only link clears all three contract fields. Contract history also
includes older calls that stored only the contract number, regardless of which
contact was assigned.

**Register Incoming Call** is available at both contact and contract level.
Both open the dedicated lookup call form. Contract registration preassigns the
holder and contract while keeping the calling phone separate from the holder's
contact phone. Closing a call dialog refreshes the displayed call histories
without clearing their contract selections.

## Partner tickets

The right-hand history panel has **Phone calls** and **Tickets** tabs.
Only ticket counts load in the background, in one batch for the search results.
A spinner appears while counts load; ticket rows are not downloaded until
the **Tickets** tab is opened for a contact.
The scrollable list shows all accessible tickets, ordered by most recently updated,
with their number, title, stage, team, assignee and update time.
Open individual tickets in a dialog directly from the list.
Closing a ticket dialog or successfully registering/linking a call invalidates
the contact's cached list and refreshes the count. The list reloads immediately
only if **Tickets** is selected; otherwise it loads on the next tab selection.
All tickets remain available in the lookup without pagination.

Ticket scope comes from the native contact's Helpdesk button (`partner_id child_of`
the Odoo contact), including child contacts. Both the list and its count respect
the current user's access rights and record rules. Native active-record filtering
is preserved; closed stages are not excluded.
Resolving an ERP contact includes archived Odoo contacts but never creates,
updates or reactivates a contact.

## Verification

Run the module tests using `--test-tags=/helpdesk_contract_lookup`. The
`TestLookupMail` suite exercises the native incoming-mail pipeline with a mocked
ERP, including replies, ambiguous partner matches and failed imports.
