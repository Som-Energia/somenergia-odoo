import logging

from odoo import _, api, fields, models, tools
from odoo.exceptions import ValidationError


_logger = logging.getLogger(__name__)


class HelpdeskTicket(models.Model):
    _inherit = "helpdesk.ticket"

    som_erp_contract_id = fields.Many2one(
        "som.erp.contract", string="ERP Contract", index=True, ondelete="restrict",
    )

    @api.onchange("som_erp_contract_id")
    def _onchange_erp_contract(self):
        if self.som_erp_contract_id:
            self.partner_id = self.som_erp_contract_id.partner_id

    @api.onchange("partner_id")
    def _onchange_contract_holder(self):
        if self.som_erp_contract_id and self.partner_id != self.som_erp_contract_id.partner_id:
            self.som_erp_contract_id = False

    def _contract_partner_values(self, values):
        values = dict(values)
        if values.get("som_erp_contract_id"):
            contract = self.env["som.erp.contract"].browse(values["som_erp_contract_id"]).exists()
            contract.check_access_rights("read")
            contract.check_access_rule("read")
            if not contract or not contract.partner_id:
                raise ValidationError(_("The ERP contract must have a resolved holder."))
            if values.get("partner_id") and values["partner_id"] != contract.partner_id.id:
                raise ValidationError(_("The ticket contact must match the ERP contract holder."))
            values["partner_id"] = contract.partner_id.id
        return values

    @api.model_create_multi
    def create(self, vals_list):
        # Account for defaults supplied by the normal web form or other callers.
        default_contract = self.default_get(["som_erp_contract_id"]).get("som_erp_contract_id")
        prepared = []
        for values in vals_list:
            values = dict(values)
            values.setdefault("som_erp_contract_id", default_contract)
            prepared.append(self._contract_partner_values(values))
        return super().create(prepared)

    def write(self, values):
        if not {"som_erp_contract_id", "partner_id"}.intersection(values):
            return super().write(values)
        updates = []
        for ticket in self:
            contract_id = values.get("som_erp_contract_id", ticket.som_erp_contract_id.id)
            changed_contract = contract_id != ticket.som_erp_contract_id.id
            changed_partner = "partner_id" in values and values["partner_id"] != ticket.partner_id.id
            prepared = values
            if contract_id and (changed_contract or changed_partner):
                prepared = self._contract_partner_values(dict(values, som_erp_contract_id=contract_id))
            updates.append((ticket, prepared))
        # A caller may resend an unchanged contract/contact on an old ticket.
        # Only a genuinely changed assignment should use the current holder.
        for ticket, prepared in updates:
            super(HelpdeskTicket, ticket).write(prepared)
        return True

    @api.model
    def message_new(self, msg, custom_values=None):
        # Never change an existing author or an explicitly assigned ticket contact.
        if not msg.get("author_id") and not (custom_values or {}).get("partner_id"):
            senders = tools.email_split(msg.get("from") or "")
            if len(senders) == 1 and tools.email_normalize(senders[0]):
                partner = self.env["res.partner"]
                try:
                    # A failed import must not roll back or poison ticket creation.
                    with self.env.cr.savepoint():
                        partner = self.env["helpdesk.contract.lookup.service"]._partner_from_sender_email(
                            senders[0]
                        )
                except Exception:
                    partner = self.env["res.partner"]
                    # Deliberately omit sender, credentials and ERP exception payloads.
                    _logger.warning("ERP sender resolution failed; continuing Helpdesk ticket creation")
                if partner:
                    custom_values = dict(custom_values or {}, partner_id=partner.id)
                    # The gateway posts the original email after message_new returns.
                    msg["author_id"] = partner.id
        return super().message_new(msg, custom_values=custom_values)
