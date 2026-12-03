import logging

from odoo import api, models, tools


_logger = logging.getLogger(__name__)


class HelpdeskTicket(models.Model):
    _inherit = "helpdesk.ticket"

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
