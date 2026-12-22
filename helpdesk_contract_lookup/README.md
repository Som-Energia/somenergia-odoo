# Helpdesk Contract Lookup

Contacte 360 provides ERP contact and contract lookup for Helpdesk users.
New tickets received through Odoo's mail gateway also resolve unknown senders
against the ERP automatically.

## Lookup from a contact

The **Contacte 360** button appears first on the contact form for Helpdesk users.
It runs one search using the first available value: ERP partner ID, VAT number
without the `ES` prefix, email, mobile, phone, then name. Both numbers use the
phone search. If all values are blank, the lookup opens without searching.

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

## Select ERP records on a ticket

On a new or existing ticket, type in **Contact** or **ERP Contract** to search
local records, or click the magnifying glass to search the ERP in Contacte 360.
The contract selector starts with the ticket contact's search criteria described
above. Without a contact it opens empty. You can change the search at any time.

Click **Select** to reuse or import the record. Selecting a contract fills in
its holder, even when the search matched someone else. Changing the contact
clears an incompatible contract. Cancelling leaves the form unchanged.
Neither action saves the ticket. Imported records remain if you discard the draft.

## Create tickets from lookup

**Create Ticket** is available on both the person card and each contract:

| Entry point | Ticket contact | ERP contract |
|---|---|---|
| Person | That person, resolved from the ERP | None, even if a contract row was selected |
| Contract | Its current ERP holder, not the card's payer or representative | The selected contract |

The server prepares the local contact and contract, then opens the ordinary
Helpdesk ticket form in a dialog. A ticket is created only when the agent saves.
Cancelling leaves no empty ticket, but imported contacts and contracts remain
available. Closing the dialog refreshes ticket counts and any open ticket lists
for both the result card and the holder.

Ticket creation and explicit contract changes validate the holder server-side.
Unrelated edits to old tickets do not replace their historical contact.
The existing local `contract_id` relation to `contract.contract` is not repurposed;
the ERP reference uses `som_erp_contract_id`.

## Shared ERP contract references

The `som.erp.contract` model belongs to `odoo_callinfo`, which already owns
`res.partner.som_erp_id` and call contract snapshots. This addon extends it with
Helpdesk navigation, avoiding a dependency from Callinfo back to Helpdesk.

Each local reference stores a unique ERP ID, number, supply address and current
holder. The ERP holder ID is derived from the local contact's `som_erp_id`.
References are imported on demand when preparing tickets or registering/linking
contract calls, never by merely searching the ERP.

Reusing a reference refreshes its number, address and current holder from the ERP.
Changes produce one internal chatter note showing old and new values; unchanged
data produces no update note. Failed ERP reads do not clear existing information.
Existing local contacts are still never updated or reactivated.

The holder's contact has an **ERP Contracts** button. Contract forms show their
current holder, internal chatter, **Phone Calls** and **Tickets** buttons.
Lists and counts respect the current user's record rules. This is a list of
locally imported references, not a complete ERP contract catalogue.
Smart-button counts and their initial lists use normal active-record filtering,
even when reached from an archived holder.
Updating a contract's holder does not reassign existing tickets or phone calls.
Call number/address fields remain historical snapshots rather than related fields.

Helpdesk users can read references and add chatter notes, but cannot create,
edit or delete reference data directly. Imports use a private, server-validated
boundary. References have no manual archive/delete workflow; linked records are
protected against deletion.

### Cutover from Callinfo

Callinfo call input and lookup call handling are not intended to run in parallel.
Switch in this order:

1. Stop Callinfo call input, including updates to existing calls.
2. Update **both** `odoo_callinfo` and `helpdesk_contract_lookup` and complete the
   historical backfill against the final Callinfo data.
3. Start using lookup for call handling.

The Callinfo `16.0.0.2.0` migration links existing calls (including archived calls)
with a positive `som_contract_erp_id` to one local reference per ERP ID. It preserves
their contact, phone and snapshot data and does not guess the current holder from
historical calls. Such references have no holder until the next authoritative
ERP-backed interaction. The migration is idempotent and needs no ERP connection.
If the upgrade ran before the cutover, verify any existing links against the final
Callinfo data and run the missing-reference backfill explicitly; it does not
repair existing links. Updating the same module version does not automatically
rerun its migration.

Until it is disconnected, Callinfo keeps storing the legacy integer
`som_contract_erp_id`; it does not dynamically create local contract references.
No runtime synchronization between this integer and the new relation is added.
Lookup contract histories use **only** `som_erp_contract_id`: calls without that
relation, including number-only legacy records, are excluded until explicitly
linked. They remain available through their assigned contact's call history.

## Contract phone calls

Click a contract row or focus it with the keyboard to filter the right-hand
**Phone calls** and **Tickets** tabs by that contract. Hovering does not change the selection.
The selected row and contract number identify the active filter; **All partner
history** restores the contact's history on both tabs.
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

Contract actions store the local contract reference together with ERP ID, number
and supply-address snapshots. A partner-only link clears the reference and all
three snapshot fields. Contract history follows the local relation independently
of the assigned contact. Legacy integer IDs and number/address snapshots are
not used as fallback identifiers for that history.

**Register In Call** is available at both contact and contract level.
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

With a contract selected, the list and count use `som_erp_contract_id` regardless
of the contact's role or whether the contact exists locally.
Otherwise, ticket scope comes from the native contact's Helpdesk button (`partner_id child_of`
the Odoo contact), including child contacts. Both the list and its count respect
the current user's access rights and record rules. Native active-record filtering
is preserved; closed stages are not excluded.
History queries include archived Odoo contacts but never create, update or
reactivate a contact.

## Verification

Run the module tests using `--test-tags=/odoo_callinfo,/helpdesk_contract_lookup`. The
`TestLookupMail` suite exercises the native incoming-mail pipeline with a mocked
ERP, including replies, ambiguous partner matches and failed imports.
Contract tests cover on-demand identity, refresh auditing, historical ownership,
access rules, concurrent-creation retry and migration idempotency. Client method
tests cover both ticket entry points, default isolation, duplicate clicks,
preparation failure and history refresh after closing the form.
