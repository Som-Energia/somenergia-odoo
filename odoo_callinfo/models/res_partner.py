# -*- coding: utf-8 -*-
from odoo import fields, models


class ResPartner(models.Model):
    _inherit = "res.partner"

    som_erp_id = fields.Integer(
        string="ERP Partner ID",
        help="Partner ID in the external ERP (OpenERP 5).",
    )

    som_erp_contract_ids = fields.One2many(
        "som.erp.contract", "partner_id", string="ERP Contracts",
    )

    def action_view_erp_contracts(self):
        self.ensure_one()
        self.check_access_rights("read")
        self.check_access_rule("read")
        self.env["som.erp.contract"].check_access_rights("read")
        return {
            "type": "ir.actions.act_window",
            "name": "ERP Contracts",
            "res_model": "som.erp.contract",
            "view_mode": "tree,form",
            "domain": [("partner_id", "=", self.id)],
            "context": {"create": False},
        }
