from odoo import models


class ResPartner(models.Model):
    _inherit = "res.partner"

    def action_open_contract_lookup(self):
        self.ensure_one()

        vat_value = (self.vat or "").strip()
        if vat_value.upper().startswith("ES"):
            vat_value = vat_value[2:]

        for field, raw_value in (
            ("partner_id", self.som_erp_id),
            ("nif", vat_value),
            ("email", self.email),
            ("phone", self.mobile),
            ("phone", self.phone),
            ("name", self.name),
        ):
            value = str(raw_value or "").strip()
            if value:
                break
        else:
            field, value = "nif", ""

        return {
            "type": "ir.actions.client",
            "tag": "helpdesk_contract_lookup.main",
            "params": {
                "field": field,
                "value": value,
                "auto_search": bool(value),
            },
        }
