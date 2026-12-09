from psycopg2 import IntegrityError, errorcodes
from psycopg2.errors import SerializationFailure

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import html_escape


class _ContractCreationRetry(SerializationFailure):
    # A Python-constructed psycopg2 exception has pgcode=None by default.
    # Odoo's transaction retry loop requires the SQLSTATE, not only the class.
    pgcode = errorcodes.SERIALIZATION_FAILURE


class SomErpContract(models.Model):
    _name = "som.erp.contract"
    _description = "ERP Supply Contract"
    _inherit = ["mail.thread"]
    _order = "name, id"
    _mail_post_access = "read"

    erp_id = fields.Integer(string="ERP Contract ID", required=True, index=True, readonly=True)
    name = fields.Char(string="Contract Number", required=True, readonly=True)
    address = fields.Char(string="Supply Address", readonly=True)
    partner_id = fields.Many2one(
        "res.partner", string="Current Holder", readonly=True, index=True, ondelete="restrict",
    )
    erp_partner_id = fields.Integer(
        related="partner_id.som_erp_id", string="ERP Holder ID", readonly=True,
    )
    phonecall_count = fields.Integer(compute="_compute_phonecall_count")
    phonecall_ids = fields.One2many(
        "crm.phonecall", "som_erp_contract_id", string="Phone Calls", readonly=True,
    )

    _sql_constraints = [
        ("erp_id_unique", "unique(erp_id)", "This ERP contract already exists."),
        ("erp_id_positive", "check(erp_id > 0)", "The ERP contract ID must be positive."),
    ]

    @api.depends("phonecall_ids", "phonecall_ids.active")
    @api.depends_context("uid", "allowed_company_ids")
    def _compute_phonecall_count(self):
        # Match the smart-button action's normal active-record scope, regardless
        # of an archived holder's context. This OCB cannot use active_test as a
        # cache dependency on Integer fields (it expects a relational context).
        calls = self.env["crm.phonecall"].with_context(active_test=True)
        allowed = calls.check_access_rights("read", raise_exception=False)
        for contract in self:
            contract.phonecall_count = calls.search_count(
                [("som_erp_contract_id", "=", contract.id)]
            ) if allowed else 0

    def action_view_phonecalls(self):
        self.ensure_one()
        self.check_access_rights("read")
        self.check_access_rule("read")
        self.env["crm.phonecall"].check_access_rights("read")
        return {
            "type": "ir.actions.act_window",
            "name": _("Contract Phone Calls"),
            "res_model": "crm.phonecall",
            "view_mode": "tree,form",
            "domain": [("som_erp_contract_id", "=", self.id)],
            # Do not let a historical contract implicitly assign its current holder.
            "context": {"create": False, "active_test": True},
        }

    @api.model
    def _get_or_create_reference(self, erp_id, name, address=False):
        """Private, server-validated import boundary, also used by the migration."""
        if type(erp_id) is not int or erp_id <= 0 or not isinstance(name, str) or not name.strip():
            raise ValidationError(_("A positive ERP ID and contract number are required."))
        contracts = self.sudo()
        contract = contracts.search([("erp_id", "=", erp_id)], limit=1)
        if not contract:
            try:
                with self.env.cr.savepoint():
                    contract = contracts.create({
                        "erp_id": erp_id, "name": name, "address": address,
                    })
            except IntegrityError as error:
                if error.diag.constraint_name != "som_erp_contract_erp_id_unique":
                    raise
                # Odoo uses repeatable-read: the competing row may not be visible
                # in this transaction. Let the normal request retry start afresh.
                raise _ContractCreationRetry("Concurrent ERP contract creation; retry transaction.") from error
        return contract

    def _refresh_from_erp(self, name, address, partner):
        """Update reference data, never historical call/ticket participants."""
        self.ensure_one()
        # Serialize refreshes so every audit note describes the actual prior data.
        self.env.cr.execute("SELECT id FROM som_erp_contract WHERE id = %s FOR UPDATE", [self.id])
        self.invalidate_recordset(["name", "address", "partner_id"])
        values = {"name": name, "address": address or False, "partner_id": partner.id}
        changes = []
        for field_name, label in (
            ("name", _("Contract Number")),
            ("address", _("Supply Address")),
            ("partner_id", _("Current Holder")),
        ):
            previous = self[field_name]
            old_value = previous.id if field_name == "partner_id" else previous
            if old_value != values[field_name]:
                old_label = previous
                new_label = values[field_name]
                if field_name == "partner_id":
                    old_label = "%s (ERP ID: %s)" % (
                        previous.display_name, previous.som_erp_id,
                    ) if previous else False
                    new_label = "%s (ERP ID: %s)" % (partner.display_name, partner.som_erp_id)
                changes.append("%s: %s → %s" % (label, old_label or "—", new_label or "—"))
        if changes:
            self.write(values)
            self.message_post(
                body=html_escape(_("Updated from ERP:\n%s") % "\n".join(changes)),
                subtype_xmlid="mail.mt_note",
            )
        return self
