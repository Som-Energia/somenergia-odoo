# -*- coding: utf-8 -*-

import requests
from urllib.parse import urlparse, urlunparse
from odoo import api, fields, models, _, _lt
from odoo.tools import config
from odoo.exceptions import UserError


class CrmPhonecall(models.Model):
    _name = 'crm.phonecall'
    _inherit = ['crm.phonecall', 'som.callinfo.endpoint']


    @api.depends('direction')
    def _compute_direction_icon(self):
        for record in self:
            if record.direction == 'out':
                record.som_direction_icon = '<i class="fa fa-arrow-up text-success"></i>'
            elif record.direction == 'in':
                record.som_direction_icon = '<i class="fa fa-arrow-down text-primary"></i>'
            else:
                record.som_direction_icon = ''

    direction = fields.Selection(default="in")

    som_direction_icon = fields.Html(
        string="Direction icon",
        compute="_compute_direction_icon",
    )

    som_operator = fields.Char(
        string="Operator",
    )

    som_pbx_call_id = fields.Char(
        string="Pbx call id",
    )

    som_phone = fields.Char(
        string="Phone number",
    )

    som_caller_erp_id = fields.Integer(
        string="Caller ERP Id",
    )
    som_caller_name = fields.Char(
        string="Caller name",
    )
    som_caller_vat = fields.Char(
        string="Caller VAT",
    )

    som_contract_erp_id = fields.Integer(
        string="Contract ERP Id",
        index=True,
    )
    som_erp_contract_id = fields.Many2one(
        "som.erp.contract", string="ERP Contract", index=True, ondelete="restrict",
    )
    som_contract_name = fields.Char(
        string="Contract name",
        index=True,
    )
    som_contract_address = fields.Char(
        string="Contract address",
    )

    @api.model
    def _backfill_erp_contracts(self):
        """Link ID-based legacy records without guessing holders or number-only matches."""
        calls = self.sudo().with_context(active_test=False).search([
            ("som_contract_erp_id", ">", 0), ("som_erp_contract_id", "=", False),
        ], order="date desc, id desc")
        contracts = self.env["som.erp.contract"]
        by_erp_id = {}
        for call in calls:
            erp_id = call.som_contract_erp_id
            if erp_id not in by_erp_id:
                by_erp_id[erp_id] = contracts._get_or_create_reference(
                    erp_id, call.som_contract_name or str(erp_id), call.som_contract_address,
                )
            # Do not rewrite snapshot fields, phone numbers or historical partners.
            call.write({"som_erp_contract_id": by_erp_id[erp_id].id})

    som_category_ids = fields.Many2many(
        comodel_name="product.category",
        relation="som_call_category_rel",
        column1="call_id",
        column2="category_id",
        string="Categories",
        store=True,
    )

    def do_action(self):
        # self.check_pydantic_model()
        # self.check_category_models()
        # self.check_call_models()
        res = self.get_phonecall_categories()
        pass

    def action_download_recording(self):
        self.ensure_one()
        if not self.som_pbx_call_id:
            raise UserError(_("This call has no PBX call ID."))

        base_url = config.get('irontec_base_url')
        api_user = config.get('irontec_api_user')
        api_pwd = config.get('irontec_api_pwd')

        if not all([base_url, api_user, api_pwd]):
            raise UserError(_("Irontec credentials are not configured properly."))

        try:
            # Login
            login_resp = requests.post(
                f"{base_url}/ApiRest/index.php/api/login",
                json={"username": api_user, "password": api_pwd},
                timeout=10,
            )
            login_resp.raise_for_status()
        except requests.exceptions.RequestException as e:
            raise UserError(_("Irontec login failed: %s") % str(e))

        token = login_resp.json().get("token")
        if not token:
            raise UserError(_("Could not obtain Irontec API token."))

        try:
            # Get recording info
            info_resp = requests.get(
                f"{base_url}/ApiRest/index.php/api/custom/getRecords/{self.som_pbx_call_id}",
                headers={"Authorization": f"Bearer {token}"},
                timeout=10,
            )
            info_resp.raise_for_status()
        except requests.exceptions.RequestException as e:
            raise UserError(_("Could not retrieve recording info: %s") % str(e))

        info = info_resp.json()

        # Replace whatever host the API returned with the configured public base_url
        raw_url = info.get("url", "")
        parsed = urlparse(raw_url)
        public = urlparse(base_url)
        download_url = urlunparse(parsed._replace(scheme=public.scheme, netloc=public.netloc))

        return {
            'type': 'ir.actions.act_url',
            'url': download_url,
            'target': 'new',
        }

    @api.model
    def _get_calls_by_operator(self, operator, limit=None, date_from=None, date_to=None):
        domain = [
            ('som_operator', '=', operator)
        ]
        if date_from:
            domain.append(('date', '>=', fields.Date.to_string(date_from)))
        if date_to:
            domain.append(('date', '<=', fields.Date.to_string(date_to)))

        call_ids = self.search(domain, order='date desc', limit=limit)
        return call_ids
