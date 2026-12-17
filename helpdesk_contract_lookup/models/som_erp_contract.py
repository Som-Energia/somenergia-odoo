from odoo import _, api, fields, models


class SomErpContract(models.Model):
    _inherit = "som.erp.contract"

    ticket_count = fields.Integer(compute="_compute_ticket_count")
    ticket_ids = fields.One2many(
        "helpdesk.ticket", "som_erp_contract_id", string="Tickets", readonly=True,
    )

    @api.depends("ticket_ids", "ticket_ids.active")
    @api.depends_context("uid", "allowed_company_ids")
    def _compute_ticket_count(self):
        # Keep the same active-record scope as the navigation action.
        tickets = self.env["helpdesk.ticket"].with_context(active_test=True)
        allowed = tickets.check_access_rights("read", raise_exception=False)
        for contract in self:
            contract.ticket_count = tickets.search_count(
                [("som_erp_contract_id", "=", contract.id)]
            ) if allowed else 0

    def action_view_tickets(self):
        self.ensure_one()
        self.check_access_rights("read")
        self.check_access_rule("read")
        self.env["helpdesk.ticket"].check_access_rights("read")
        return {
            "type": "ir.actions.act_window",
            "name": _("Contract Tickets"),
            "res_model": "helpdesk.ticket",
            "view_mode": "tree,form",
            "domain": [("som_erp_contract_id", "=", self.id)],
            "context": {"create": False, "active_test": True},
        }
