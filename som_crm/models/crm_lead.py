# -*- coding: utf-8 -*-
import logging
from odoo import fields, models, api, _
from erppeek import Client
from odoo.tools import config
from odoo.exceptions import ValidationError
from urllib.parse import urlparse, parse_qs
from datetime import datetime, date, timedelta

_logger = logging.getLogger(__name__)


class Lead(models.Model):
    _inherit = 'crm.lead'

    @api.model
    def _default_medium(self):
        medium_id = self.env.ref('utm.utm_medium_direct', raise_if_not_found=False) or False
        return medium_id

    def _get_last_activity_done_by_type(self, mail_activity_type_xmlid):
        self.ensure_one()
        mail_activity_type_id = (
            self.env.ref(mail_activity_type_xmlid, raise_if_not_found=False)
            or False)
        if not mail_activity_type_id:
            return False

        activity_id = self.message_ids.filtered(
            lambda a: a.mail_activity_type_id == mail_activity_type_id
        ).sorted(key=lambda x: x.date, reverse=True)

        if activity_id:
            return activity_id[0].date
        return False

    @api.depends('som_current_cost', 'som_simulated_cost')
    def _compute_comparison_cost(self):
        for record in self:
            if record.som_current_cost and record.som_simulated_cost:
                record.som_comparison_cost = record.som_current_cost - record.som_simulated_cost
                record.som_comparison_result = (
                    'favourable' if record.som_comparison_cost > 0 else 'disfavourable')
            else:
                record.som_comparison_cost = 0.0
                record.som_comparison_result = False

    @api.depends('message_ids', 'message_ids.subtype_id', 'message_ids.mail_activity_type_id')
    def _compute_activities_counters(self):
        activity_subtype_id = self.env.ref('mail.mt_activities', raise_if_not_found=False) or False
        activity_type_xml_ids = {
            'som_mail_activity_count': 'mail.mail_activity_data_email',
            'som_task_activity_count': 'mail.mail_activity_data_todo',
            'som_call_activity_count': 'mail.mail_activity_data_call',
            'som_upcomming_activity_count': 'som_crm.som_upcoming_activity',
            'som_meeting_activity_count': 'mail.mail_activity_data_meeting',
        }
        for record in self:
            for field_name, activity_type_xml_id in activity_type_xml_ids.items():
                activity_type_id = (
                    self.env.ref(activity_type_xml_id, raise_if_not_found=False) or False
                )
                if not activity_type_id or not activity_subtype_id:
                    record[field_name] = 0
                    continue

                activities = record.message_ids.filtered(
                    lambda x: x.subtype_id == activity_subtype_id
                        and x.mail_activity_type_id == activity_type_id
                )
                record[field_name] = len(activities)

    @api.depends('message_ids', 'message_ids.date')
    def _compute_last_activity_mail_done_date(self):
        activity_type_xml_id = 'mail.mail_activity_data_email'
        for record in self:
            last_activity_mail_date = record._get_last_activity_done_by_type(activity_type_xml_id)
            if last_activity_mail_date:
                record.som_last_act_done_mail_date = last_activity_mail_date
                record.som_last_act_done_mail_date_only = last_activity_mail_date.date()
            else:
                record.som_last_act_done_mail_date = False
                record.som_last_act_done_mail_date_only = False

    @api.depends('phonecall_ids', 'phonecall_ids.date', 'phonecall_ids.som_phone_call_result_id')
    def _compute_last_call_date(self):
        for record in self:
            if record.phonecall_ids:
                last_call = record.phonecall_ids.filtered(
                    lambda x: not x.som_phone_call_result_id.not_contacted
                ).sorted(key=lambda x: x.date, reverse=True)
                if last_call:
                    record.som_last_call_date = last_call[0].date
                    record.som_last_call_date_only = last_call[0].date.date()
                else:
                    record.som_last_call_date = False
                    record.som_last_call_date_only = False
            else:
                record.som_last_call_date = False
                record.som_last_call_date_only = False

    som_cups = fields.Char(
        string='CUPS',
        required=False,
    )

    som_preferred_contact_time_ids = fields.Many2many(
        'contact.time.slot',
        'lead_contact_time_rel',
        'lead_id',
        'time_slot_id',
        string='Preferred contact time',
    )

    som_self_consumption = fields.Selection(
        selection=[
            ("yes", _("Yes")),
            ("no", _("No")),
        ],
        string="Self consumption",
        required=False,
    )

    som_pricelist = fields.Selection(
        selection=[
            ("indexed", _("Indexed")),
            ("periods", _("Periods")),
        ],
        string="Pricelist",
        required=False,
    )

    medium_id = fields.Many2one(
        'utm.medium',
        required=False,
        ondelete='restrict',
        # default=lambda self: self._default_medium(),
    )

    som_erp_lead_id = fields.Integer(
        string='ERP Lead ID',
        required=False,
        help="ID of the lead in the ERP system",
        copy=False,
    )

    som_last_call_date = fields.Datetime(
        string='Last Call Date',
        required=False,
        compute='_compute_last_call_date',
        help="Date of the last phone call made to this lead",
        store=True,
        copy=False,
    )

    som_last_call_date_only = fields.Date(
        string='Last Call Date Only',
        required=False,
        compute='_compute_last_call_date',
        help="Date of the last phone call made to this lead",
        store=True,
        copy=False,
    )

    som_current_cost = fields.Float(
        string='Current Cost',
        required=False,
        help="Current cost of the lead, used for comparison with our offer",
        copy=False,
    )

    som_simulated_cost = fields.Float(
        string='Simulated Cost',
        required=False,
        help="Simulated cost of the lead with our offer, used for comparison with current cost",
        copy=False,
    )

    som_comparison_cost = fields.Float(
        string='Savings',
        required=False,
        compute='_compute_comparison_cost',
        store=True,
        readonly=False,
        help="Comparison between current cost and simulated cost, "
        "used to evaluate the potential saving for the lead",
    )

    som_comparison_result = fields.Selection(
        selection=[
            ("favourable", _("favourable")),
            ("disfavourable", _("disfavourable")),
        ],
        string="Comparison Result",
        compute='_compute_comparison_cost',
        readonly=False,
        store=True,
        required=False,
    )

    som_channel = fields.Many2one(
        'utm.medium',
        string='Channel',
        required=False,
        help="Channel through which the lead was acquired",
        default=lambda self: self._default_medium(),
    )

    som_last_act_done_mail_date = fields.Datetime(
        string='Last Mail Activity Done Date',
        required=False,
        compute='_compute_last_activity_mail_done_date',
        help="Date of the last mail activity done in this lead",
        store=True,
    )

    som_last_act_done_mail_date_only = fields.Date(
        string='Last Mail Activity Done Date Only',
        required=False,
        compute='_compute_last_activity_mail_done_date',
        help="Date of the last mail activity done in this lead",
        store=True,
    )

    som_url_origin = fields.Char(
        'URL Origin',
        help="URL from which the lead originated",
    )

    # Activity counters
    som_mail_activity_count = fields.Integer(
        string='Mail Activities Count',
        compute='_compute_activities_counters',
        store=True,
    )

    som_task_activity_count = fields.Integer(
        string='Task Activities Count',
        compute='_compute_activities_counters',
        store=True,
    )

    som_call_activity_count = fields.Integer(
        string='Call Activities Count',
        compute='_compute_activities_counters',
        store=True,
    )

    som_upcomming_activity_count = fields.Integer(
        string='Upcoming Activities Count',
        compute='_compute_activities_counters',
        store=True,
        copy=False,
    )

    som_meeting_activity_count = fields.Integer(
        string='Meeting Activities Count',
        compute='_compute_activities_counters',
        store=True,
        copy=False,
    )

    som_next_renovation_date = fields.Date(
        string='Next Renovation Date',
        help="Date of the next renovation",
        copy=False,
    )

    som_id_meta = fields.Char(
        string='ID Meta',
        index=True,
        help="ID from the Meta system, used for integration with Meta platforms",
        copy=False,
    )

    def auto_assign_user(self):
        team_id = self.env.ref(
            'sales_team.team_sales_department', raise_if_not_found=False
        ) or False
        if not team_id:
            return
        user_id = team_id.get_random_member(exclude_team_leader=True)
        for record in self.filtered(lambda x: not x.user_id):
            record.user_id = user_id

    def do_opportunity_from_fetchmail(self):
        self.auto_assign_user()
        medium_form_id = self.env.ref(
            'som_crm.som_medium_webform', raise_if_not_found=False
        ) or False
        if medium_form_id:
            for record in self.filtered(lambda x: x.som_channel != medium_form_id):
                record.som_channel = medium_form_id

    @api.model
    def create(self, vals):
        lead_id = super(Lead, self).create(vals)
        if (self.env.context.get('fetchmail_cron_running', False) and
                self.env.context.get('default_fetchmail_server_id', False)):
            lead_id.do_opportunity_from_fetchmail()
        if (not (self.env.context.get('from_phonecall', False))
                and not lead_id.som_lead_integration_id
                and self.env.company.som_ff_auto_upcomming_activity):
            lead_id.create_upcomming_activity(force_today=True)
        return lead_id

    def assign_to_me(self):
        self.write({"user_id": self.env.user.id})

    def assign_partner(self):
        for record in self.filtered(lambda x: not x.partner_id):
            partner = record._find_matching_partner_custom()
            if partner:
                record.partner_id = partner.id
            else:
                if not (record.contact_name) or not (record.email_from or record.phone):
                    raise ValidationError(
                        _("Cannot create partner without name and email or phone.")
                    )
                record._handle_partner_assignment(create_missing=True)

    @api.model
    def _assign_partner_cron(self):
        lead_without_partner_ids = self.env['crm.lead'].search([
            ('partner_id', '=', False),
        ])
        for record in lead_without_partner_ids:
            try:
                record.assign_partner()
            except ValidationError as e:
                _logger.warning(f"Couldn't assign partner to Opportunity ID {record.id}: {e}")

    @api.model
    def get_won_stage(self):
        stage_domain = [
            ('is_won', '=', True),
        ]
        crm_stage_id = self.env['crm.stage'].search(stage_domain, limit=1)
        return crm_stage_id

    @api.model
    def get_leads_to_check(self, won_stage_id=None, include_inactive=False):
        if not won_stage_id:
            won_stage_id = self.get_won_stage()
            if not won_stage_id:
                _logger.warning("No 'won' stage found, cannot continue")
                return  False
        domain = [
            ("stage_id", "!=", won_stage_id.id),
            ("type", "=", 'opportunity'),
        ]
        if not include_inactive:
            lead_ids = self.env['crm.lead'].search(domain)
        else:
            lead_ids = self.env['crm.lead'].with_context(active_test=False).search(domain)
        return lead_ids

    def _erp_search_by_cups(self, erp_lead_obj, domain, cups_value):
        erp_field = 'cups'
        cups_truncated = cups_value[:20]
        domain += [(erp_field, '=ilike', f'{cups_truncated}%')]
        return erp_lead_obj.search(domain, limit=1)

    def _erp_search_by_vat(self, erp_lead_obj, domain, vat_value):
        erp_field = 'titular_vat'
        normalized_vat = vat_value if vat_value.startswith('ES') else f'ES{vat_value}'
        domain += [(erp_field, '=', normalized_vat)]
        return erp_lead_obj.search(domain, limit=1)

    def _erp_search_by_email(self, erp_lead_obj, domain, email_value):
        erp_field = 'titular_email'
        email_value_upper = email_value.upper()
        domain += ["|",(erp_field, '=', email_value), (erp_field, '=', email_value_upper)]
        return erp_lead_obj.search(domain, limit=1)

    def _erp_search_by_phone(self, erp_lead_obj, domain, phone_value):
        erp_field = 'titular_phone'
        casted_phone = phone_value
        if len(phone_value) > 9:
            casted_phone = phone_value.replace(' ','')[3:]
        domain += [(erp_field, '=', casted_phone)]
        return erp_lead_obj.search(domain, limit=1)

    def _get_erp_contract_domain(self, crm_lead_operator):
        """
        Build the base ERP domain for valid contractations.

        Args:
            crm_lead_operator (str): '=' for unlinked leads (normal sync),
                                     '!=' for linked leads (inconsistency check).

        Returns:
            list: Odoo-style domain with crm_lead_id, state and polissa_id conditions.
        """
        return [
            ('crm_lead_id', crm_lead_operator, 0),
            ('state', '=', 'done'),
            ('polissa_id', '!=', False),
        ]

    def _get_erp_contract_date_domain(self):
        self.ensure_one()
        margin_days = max(0, int(self.env['ir.config_parameter'].sudo().get_param(
            'som_crm_erp_contract_match_days', 10
        )))
        current_date = fields.Date.today()
        return [
            ('create_date', '>=', fields.Datetime.to_string(
                fields.Datetime.to_datetime(
                    current_date - timedelta(days=margin_days)
                )
            )),
            ('create_date', '<', fields.Datetime.to_string(
                fields.Datetime.to_datetime(
                    current_date + timedelta(days=margin_days + 1)
                )
            )),
        ]

    def get_contract_in_erp(self, erp_lead_obj):
        self.ensure_one()
        if self.som_cups:
            domain = self._get_erp_contract_domain('=') + self._get_erp_contract_date_domain()
            erp_lead_id = self._erp_search_by_cups(
                erp_lead_obj, domain, self.som_cups
            )
            return erp_lead_id[0] if erp_lead_id else False

        search_strategies = {
            'vat': self._erp_search_by_vat,
            'email_from': self._erp_search_by_email,
            'phone': self._erp_search_by_phone,
        }

        for lead_field in ['vat', 'email_from', 'phone']:
            if lead_field not in search_strategies:
                _logger.warning(f"No search strategy for field {lead_field}")
                continue

            value_to_search = getattr(self, lead_field, None)
            if not value_to_search:
                continue
            domain = self._get_erp_contract_domain('=') + self._get_erp_contract_date_domain()
            erp_lead_id = search_strategies[lead_field](erp_lead_obj, domain, value_to_search)
            if erp_lead_id:
                return erp_lead_id[0]

        return False

    def _get_erp_lead_model(self):
        _logger.info("Connecting to ERP")
        try:
            erppeek = dict(
                server=f"{config.get('erp_uri')}:{config.get('erp_port')}",
                db=config.get('erp_dbname'),
                user=config.get('erp_user'),
                password=config.get('erp_pwd'),
            )
            return Client(**erppeek).model("giscedata.crm.lead")
        except Exception as e:
            _logger.error("Error connecting to ERP: %s", e)
            return False

    def _sync_erp_contract_data(self, erp_lead_obj):
        _logger.info("Starting ERP contract data synchronization")
        leads_to_update = self.filtered(
            lambda lead: lead.som_erp_lead_id and not lead.som_cups
        )
        _logger.info("CRM leads to enrich from ERP: %s", leads_to_update.ids)
        if not leads_to_update:
            _logger.info("ERP contract data synchronization completed: no leads updated")
            return []

        try:
            erp_contracts = erp_lead_obj.read(
                leads_to_update.mapped('som_erp_lead_id'), ['id', 'cups']
            )
        except Exception as e:
            _logger.warning("Could not read ERP contract data: %s", e)
            _logger.info("ERP contract data synchronization completed: no leads updated")
            return []

        cups_by_erp_id = {
            contract['id']: contract.get('cups')
            for contract in erp_contracts
            if contract.get('cups')
        }
        updated_ids = []
        for lead in leads_to_update:
            cups = cups_by_erp_id.get(lead.som_erp_lead_id)
            if cups:
                lead.write({'som_cups': cups})
                try:
                    lead.message_post(
                        body=_(
                            "CUPS updated from ERP contract synchronization: %s"
                        ) % cups,
                        message_type='comment',
                        subtype_xmlid='mail.mt_note',
                    )
                except Exception as e:
                    _logger.warning(
                        "Lead %s CUPS updated but failed to post chatter message: %s",
                        lead.id, e,
                    )
                updated_ids.append(lead.id)

        _logger.info(
            "ERP contract data synchronization completed; updated CRM leads: %s",
            updated_ids,
        )
        return updated_ids

    def sync_erp_contract_data(self):
        erp_lead_obj = self._get_erp_lead_model()
        if not erp_lead_obj:
            return []
        return self._sync_erp_contract_data(erp_lead_obj)

    @api.model
    def _erp_sync(self, include_inactive=False):
        won_stage_id = self.get_won_stage()
        if not won_stage_id:
            _logger.warning("No 'won' stage found, cannot proceed with ERP sync")
            return

        lead_ids = self.get_leads_to_check(won_stage_id, include_inactive=include_inactive)
        if not lead_ids:
            _logger.info(f"No leads to check in ERP")
            return
        _logger.info(f"Leads to check in ERP: {len(lead_ids)}")

        erp_lead_obj = self._get_erp_lead_model()
        if not erp_lead_obj:
            return

        found_ids = []
        for lead_id in lead_ids:
            try:
                erp_lead_id = lead_id.get_contract_in_erp(erp_lead_obj)
                if erp_lead_id:
                    # Write to Odoo first so the lead is marked as won even if
                    # the ERP write fails. This prevents to have the id in ERP but not in Odoo,
                    # which would make it impossible to sync in the future.
                    lead_id.write({
                        'som_erp_lead_id': erp_lead_id,
                        'stage_id': won_stage_id.id,
                        'active': True
                    })
                    found_ids.append(lead_id.id)
                    try:
                        erp_lead_obj.write(erp_lead_id, {'crm_lead_id': lead_id.id})
                    except Exception as e:
                        _logger.warning(
                            "Lead %s updated in Odoo but failed to write crm_lead_id in ERP: %s",
                            lead_id.id, e
                        )

            except Exception as e:
                _logger.error("Error syncing lead %s to ERP: %s", lead_id.id, e)

        if not found_ids:
            _logger.info("No leads with contract in ERP found")
            return

        _logger.info(f"Leads moved to 'Won' stage: {found_ids}")
        self.browse(found_ids)._sync_erp_contract_data(erp_lead_obj)

    @api.model
    def _erp_sync_check_inconsistencies(self, date_from=None):
        """
        Detect leads that are linked in the ERP (crm_lead_id != 0) but whose
        corresponding Odoo lead has not been properly processed (missing
        som_erp_lead_id or not in a won stage).

        Args:
            date_from (str, optional): Filter ERP leads created on or after
                this date. Format: 'YYYY-MM-DD'. If None, all linked ERP
                leads are checked.

        Returns:
            list[dict]: Each dict describes one inconsistency with keys:
                - odoo_lead_id
                - erp_lead_id
                - odoo_lead_name
                - issue: 'lead_not_found' | 'erp_id_missing' |
                         'stage_not_won' | 'erp_id_missing_and_stage_not_won'
        """
        _logger.info("Starting ERP sync inconsistency check")

        erp_lead_obj = self._get_erp_lead_model()
        if not erp_lead_obj:
            return []

        erp_domain = self._get_erp_contract_domain('!=')
        if date_from:
            erp_domain.append(('create_date', '>=', date_from))

        _logger.info("Fetching ERP leads with domain: %s", erp_domain)
        try:
            erp_lead_ids = erp_lead_obj.search(erp_domain)
            if not erp_lead_ids:
                _logger.info("No linked ERP leads found")
                return []
            erp_records = erp_lead_obj.read(erp_lead_ids, ['id', 'crm_lead_id'])
        except Exception as e:
            _logger.error("Error fetching ERP leads: %s", e)
            return []

        _logger.info("ERP leads to check: %d", len(erp_records))

        # Build (odoo_lead_id, erp_lead_id) pairs preserving duplicates — a dict
        # would silently drop ERP leads sharing the same crm_lead_id.
        # erppeek returns many2one fields as (id, name) tuples — normalize to int.
        odoo_erp_pairs = []
        for r in erp_records:
            crm_lead_id = r['crm_lead_id']
            if isinstance(crm_lead_id, (list, tuple)):
                crm_lead_id = crm_lead_id[0]
            odoo_erp_pairs.append((crm_lead_id, r['id']))

        # Unique Odoo IDs for a single efficient browse
        odoo_ids = list({pair[0] for pair in odoo_erp_pairs})

        # Single browse to fetch all Odoo leads at once
        odoo_leads = self.env['crm.lead'].with_context(active_test=False).browse(odoo_ids)
        odoo_leads_map = {lead.id: lead for lead in odoo_leads}

        inconsistencies = []
        for odoo_id, erp_id in odoo_erp_pairs:
            lead = odoo_leads_map.get(odoo_id)

            if not lead or not lead.exists():
                issue = 'lead_not_found'
                name = '(not found)'
            else:
                erp_id_missing = not lead.som_erp_lead_id
                stage_not_won = not lead.stage_id.is_won
                if erp_id_missing and stage_not_won:
                    issue = 'erp_id_missing_and_stage_not_won'
                elif erp_id_missing:
                    issue = 'erp_id_missing'
                elif stage_not_won:
                    issue = 'stage_not_won'
                else:
                    continue  # No inconsistency
                name = lead.name

            inconsistencies.append({
                'odoo_lead_id': odoo_id,
                'erp_lead_id': erp_id,
                'odoo_lead_name': name,
                'issue': issue,
            })
            _logger.warning(
                "Inconsistency found — odoo_lead_id: %s, erp_lead_id: %s, name: %s, issue: %s",
                odoo_id, erp_id, name, issue,
            )

        _logger.info(
            "Inconsistency check done — %d inconsistencies found out of %d ERP leads checked",
            len(inconsistencies), len(erp_records),
        )
        return inconsistencies

    @api.model
    def _erp_sync_fix_inconsistencies(self, inconsistencies=None):
        """
        Fix leads that are linked in the ERP but not properly processed in Odoo.
        Handles all inconsistency types except 'lead_not_found'.

        Args:
            inconsistencies (list[dict], optional): Output from
                _erp_sync_check_inconsistencies(). If None, the check is run
                automatically with no date filter.

        Returns:
            list[int]: Odoo lead IDs that were successfully fixed.
        """
        if inconsistencies is None:
            _logger.info("No inconsistencies provided, running check first")
            inconsistencies = self._erp_sync_check_inconsistencies()

        fixable = [i for i in inconsistencies if i['issue'] != 'lead_not_found']
        if not fixable:
            _logger.info("No fixable inconsistencies found")
            return []

        won_stage_id = self.get_won_stage()
        if not won_stage_id:
            _logger.warning("No 'won' stage found, cannot fix inconsistencies")
            return []

        _logger.info("Fixing %d inconsistencies", len(fixable))

        fixed_ids = []
        for item in fixable:
            odoo_id = item['odoo_lead_id']
            erp_id = item['erp_lead_id']
            issue = item['issue']

            try:
                lead = self.env['crm.lead'].with_context(active_test=False).browse(odoo_id)
                if not lead.exists():
                    _logger.warning("Lead %s no longer exists, skipping", odoo_id)
                    continue

                vals = {'stage_id': won_stage_id.id, 'active': True}
                if issue in ('erp_id_missing', 'erp_id_missing_and_stage_not_won'):
                    vals['som_erp_lead_id'] = erp_id

                lead.write(vals)
                fixed_ids.append(odoo_id)
                _logger.info(
                    "Fixed lead %s (erp_lead_id: %s, issue: %s)",
                    odoo_id, erp_id, issue,
                )
            except Exception as e:
                _logger.error("Error fixing lead %s: %s", odoo_id, e)

        _logger.info("Fixed %d leads out of %d fixable inconsistencies", len(fixed_ids), len(fixable))
        return fixed_ids

    def _debug_erp_sync(self):
        """
        Debug _erp_sync matching strategies for this lead using production
        model methods directly. Intended for interactive use in the Odoo shell.

        Usage (Odoo shell):
            env['crm.lead'].browse(LEAD_ID)._debug_erp_sync()
        """
        self.ensure_one()

        print("=" * 60)
        print(f"ERP SYNC DEBUG — lead {self.id}: {self.name}")
        print("=" * 60)
        print(f"  som_cups   : {self.som_cups!r}")
        print(f"  vat        : {self.vat!r}")
        print(f"  email_from : {self.email_from!r}")
        print(f"  phone      : {self.phone!r}")
        print()

        print("Connecting to ERP...")
        try:
            c = Client(
                server=f"{config.get('erp_uri')}:{config.get('erp_port')}",
                db=config.get('erp_dbname'),
                user=config.get('erp_user'),
                password=config.get('erp_pwd'),
            )
        except Exception as e:
            print(f"Connection error: {e}")
            return
        print("Connection OK\n")

        erp_lead_obj = c.model('giscedata.crm.lead')

        base_domain = self._get_erp_contract_domain('=') + self._get_erp_contract_date_domain()

        if self.som_cups:
            strategies = [('som_cups', 'CUPS', self._erp_search_by_cups)]
        else:
            strategies = [
                ('vat', 'VAT', self._erp_search_by_vat),
                ('email_from', 'EMAIL', self._erp_search_by_email),
                ('phone', 'PHONE', self._erp_search_by_phone),
            ]

        for lead_field, label, strategy_fn in strategies:
            value = getattr(self, lead_field, None)
            print(f"[{label}]")

            if not value:
                print(f"  value: (empty) — strategy skipped\n")
                continue

            print(f"  value : {value!r}")

            domain = list(base_domain)
            result = strategy_fn(erp_lead_obj, domain, value)

            # domain has been mutated in-place by the strategy
            print(f"  domain: {domain}")

            if result:
                print(f"  result: {result} ✓ MATCH")
                print(f"\n→ First matching strategy: [{label}] — would stop here.")
                print("=" * 60)
                return

            print(f"  result: [] ✗ NO MATCH")

            # Check without base filters to detect false negatives and show why no match
            base_filter_keys = {('crm_lead_id', '=', 0), ('state', '=', 'done'), ('polissa_id', '!=', False)}
            domain_no_filter = [d for d in domain if d not in base_filter_keys]
            result_no_filter = erp_lead_obj.search(domain_no_filter)
            if result_no_filter:
                matching = erp_lead_obj.read(result_no_filter, ['id', 'crm_lead_id', 'state', 'polissa_id'])
                crm_ids = [m.get('crm_lead_id') for m in matching]
                states = [m.get('state') for m in matching]
                polissa_ids = [m.get('polissa_id') for m in matching]
                print(f"  ⚠  Without base filters → found: {result_no_filter}")
                print(f"     crm_lead_id in ERP: {crm_ids}")
                print(f"     state in ERP      : {states}")
                print(f"     polissa_id in ERP : {polissa_ids}")
                print(f"     → Likely cause: ERP lead already has crm_lead_id set")
            print()

        print("→ No strategy matched.")
        print("=" * 60)

    def button_open_phonecall(self):
        self.ensure_one()
        action = self.env["ir.actions.actions"]._for_xml_id(
            "crm_phonecall.crm_case_categ_phone_incoming0"
        )
        action['context'] = {
            "default_opportunity_id": self.id,
            "search_default_opportunity_id": self.id,
            "default_partner_id": self.partner_id.id,
            "default_duration": 1.0,
        }
        return action

    def button_open_activities_by_type(self):
        self.ensure_one()
        activity_subtype_id = self.env.ref('mail.mt_activities', raise_if_not_found=False) or False
        action = self.env["ir.actions.actions"]._for_xml_id(
            "mail.action_view_mail_message"
        )
        xml_id = self.env.context.get('activity_type', False)
        if not xml_id:
            return
        mail_activity_type_id = (
            self.env.ref(xml_id, raise_if_not_found=False) or False)
        action['domain'] = [
            ("res_id", "=", self.id),
            ("model", "=", 'crm.lead'),
            ("subtype_id", "=", activity_subtype_id.id),
            ("mail_activity_type_id", "=", mail_activity_type_id.id),
        ]
        action['context'] = {'create': False, 'edit': False, 'delete': False}
        return action

    def _find_matching_partner_custom(self):
        self.ensure_one()
        partner = self.partner_id

        if not partner and self.email_from:
            partner = self.env['res.partner'].search([('email', '=', self.email_from)], limit=1)

        if not partner and self.phone:
            candidate = self.env['res.partner'].search([('phone', '=', self.phone)], limit=1)
            if candidate and candidate.email and self.email_from \
                    and candidate.email.lower() != self.email_from.lower():
                candidate = self.env['res.partner']
            partner = candidate

        return partner

    @api.model
    def _get_utm_data_from_url(self, url):
        """
        Extrac params from URL.
        Args:
            url (str): URL to parse
            sample:
            https://uneixte.somenergia.coop/ca/landing/captacio-domestic/?mtm_cid=20250924&mtm_campaign=uneixte&mtm_medium=Especial&mtm_content=CA&mtm_source=instagram

        Returns:
            dict: dictionary with UTM and MTM params if found
            {'mtm_source': 'instagram',
             'mtm_medium': 'Especial',
             'mtm_campaign': 'uneixte',
             'mtm_content': 'CA',
             'mtm_cid': '20250924'
             }
        """
        parsed_url = urlparse(url)

        params = parse_qs(parsed_url.query)

        tracking_data = {}

        tracking_params = [
            'utm_source', 'utm_medium', 'utm_campaign', 'utm_term', 'utm_content',
            'mtm_source', 'mtm_medium', 'mtm_campaign', 'mtm_keyword', 'mtm_content',
            'mtm_cid', 'mtm_group'
        ]

        for param in tracking_params:
            if param in params:
                tracking_data[param] = params[param][0]

        return tracking_data

    @api.model
    def _find_or_create_utm_record(self, model_name, name):
        record_id = self.env[model_name].sudo().search([('name', '=', name)], limit=1)
        if not record_id:
            record_id = self.env[model_name].sudo().create({'name': name})
        return record_id

    def process_utm_data(self):
        """
        Processes UTM parameters from a URL, searching or creating the corresponding
        records for campaign, medium, and source.
        """
        # Define the field mappings (Result key: (Model Name, Priority Key 1, Priority Key 2))
        utm_mappings = {
            'campaign_id': ('utm.campaign', 'mtm_campaign', 'utm_campaign'),
            'medium_id': ('utm.medium', 'mtm_medium', 'utm_medium'),
            'source_id': ('utm.source', 'mtm_source', 'utm_source'),
        }

        for record in self.filtered(lambda x: x.som_url_origin):
            dict_update = {}
            # Get the UTM data
            utm_data = self._get_utm_data_from_url(record.som_url_origin)

            # Process each UTM type
            for res_key, (model_name, key1, key2) in utm_mappings.items():
                # Get the UTM name, prioritizing the 'mtm' version
                name = utm_data.get(key1) or utm_data.get(key2)
                if name:
                    # Call the helper function to find or create the record
                    record_id = self._find_or_create_utm_record(model_name, name)
                    dict_update[res_key] = record_id.id
                else:
                    dict_update[res_key] = False

            record.write(dict_update)

    def _get_next_activity_date(self, force_today=False):
        self.ensure_one()
        today = fields.Date.today()
        next_activity_date = False
        if force_today:
            next_activity_date = today
        elif self.stage_id:
            next_activity_date = today + timedelta(days=self.stage_id.som_upcoming_activity_days)
        return next_activity_date

    def create_upcomming_activity(self, activity_type_id=False, force_today=False):
        self.ensure_one()
        if self.som_lead_integration_id and not self.som_lead_integration_id.create_initial_activity:
            return False
        won_stage_id = self.get_won_stage()
        if self.stage_id == won_stage_id:
            _logger.info(
                "Lead ID %s: in 'won' stage, skipping upcoming activity creation", self.id)
            return False
        if not self.user_id:
            _logger.info(
                "Lead ID %s: opportunity without user assigned", self.id)
            return False
        if not activity_type_id:
            activity_type_id = self.env.ref(
                'som_crm.som_upcoming_activity', raise_if_not_found=False
            ) or False
            if not activity_type_id:
                return False
        date_activity = self._get_next_activity_date(
            force_today= force_today)
        # CRM copy defaults refer to crm.team, not mail.activity.team.
        activity_context = {
            key: value for key, value in self.env.context.items()
            if key != 'default_team_id'
        }
        mail_activity_id = self.env['mail.activity'].with_context(
            activity_context
        ).with_user(self.user_id.id).create({
            'res_model_id' : self.env['ir.model']._get('crm.lead').id,
            'res_model' : 'crm.lead',
            'res_id' : self.id,
            'activity_type_id' : activity_type_id.id,
            'date_deadline' : date_activity,
            'user_id' : self.user_id.id,
        })
        return mail_activity_id

    @api.model
    def _create_upcoming_activities(self):
        activity_type_id = self.env.ref(
            'som_crm.som_upcoming_activity', raise_if_not_found=False
        ) or False
        if not activity_type_id:
            return

        won_stage_id = self.get_won_stage()

        ids_lead_with_activity = self.env['mail.activity'].search([
            ('res_model', '=', 'crm.lead'),
        ]).mapped('res_id')

        lead_to_plan_ids =  self.search([
            ('stage_id', '!=', won_stage_id.id),
            ('id', 'not in', ids_lead_with_activity),
            ('user_id', '!=', False),
        ])

        for lead_to_plan_id in lead_to_plan_ids:
            lead_to_plan_id.create_upcomming_activity(
                activity_type_id=activity_type_id, force_today=False)

    def _get_confirmation_template(self, invoice_received=False):
        template_id = self.env.ref(
            'som_crm.som_email_template_lead_confirmation', raise_if_not_found=False) or False
        if invoice_received:
            template_id = self.env.ref(
                'som_crm.som_email_template_lead_confirmation_invoice',
                raise_if_not_found=False) or False
        return template_id

    def action_send_email_confirmation_multiple(self, invoice_received=False):
        for record in self:
            record.action_send_email_confirmation(invoice_received=invoice_received)

    def action_send_email_confirmation(self, invoice_received=False):
        self.ensure_one()

        if self.som_lead_integration_id:
            return False

        if not self.env.company.som_ff_send_lead_confirmation_email:
            _logger.warning(
                "Lead ID %s: company setting to send lead confirmation email is disabled",
                self.id)
            return False

        if not self.partner_id:
            _logger.warning(
                "Lead ID %s: no partner associated, cannot send confirmation email", self.id)
            return False

        if not self.partner_id.email:
            _logger.warning(
                "Lead ID %s: partner has no email, cannot send confirmation email", self.id)
            return False

        if not self.env.company.som_ff_send_lead_confirmation_email_from:
            _logger.warning(
                "Lead ID %s: company setting 'email_from' is not set",
                self.id)
            return False

        template_id = self._get_confirmation_template(invoice_received)
        if not template_id:
            _logger.warning("Lead ID %s: email template not found", self.id)
            return False

        try:
            email_from = self.env.company.som_ff_send_lead_confirmation_email_from
            email_values = {'email_from': email_from}
            team_id = self.env.ref(
                'sales_team.team_sales_department', raise_if_not_found=False
            ) or False
            if team_id and team_id.alias_name and team_id.alias_domain:
                reply_to = f'{team_id.alias_name}@{team_id.alias_domain}'
                email_values['reply_to'] = reply_to
            template_id.send_mail(
                self.id,
                force_send=True,
                email_values=email_values,
            )
        except Exception as e:
            _logger.error("Lead ID %s: error sending confirmation email: %s", self.id, e)
            return False

        try:
            self.message_post(body=_(
                "Mail confirmation sent to partner: %s with mail %s"
            ) % (self.partner_id.name, self.partner_id.email))
        except Exception as e:
            _logger.warning(
                "Lead ID %s: email sent but failed to post message in chatter: %s", self.id, e)

        return True

    def _get_values_from_gsheets_row(self, dict_row, lang_code=None):
        res = {}

        # name and contact_name
        name_value = dict_row.get('first_name', False) or dict_row.get('nombre', False)
        # email
        email_value = dict_row.get('email', False) or dict_row.get('correo_electrónico', False)
        # phone (ex: 'p:+34655844787' 'p:') extracting the number part
        phone_value = (
            dict_row.get('phone_number', False) or dict_row.get('número_de_teléfono', False)
        )

        if not name_value or not email_value or not phone_value:
            _logger.error(
                "Row with Meta ID %s: missing contact information name, email or phone",
                dict_row.get('id', 'N/A'))
            return False

        odoo_phone = False
        if phone_value and phone_value.startswith('p:'):
            odoo_phone = phone_value[2:] if len(phone_value) > 2 else False

        # font
        font_values = {
            'fb': 'facebook',
            'ig': 'instagram',
        }
        font_value = dict_row.get('platform', False)
        odoo_font_name = (
            font_values.get(font_value, font_value) if font_value else False)
        source_id = False
        if odoo_font_name:
            source_ids = self.env['utm.source'].search(
                [('name', '=', odoo_font_name)], limit=1)
            source_id = source_ids[0] if source_ids else False

        # channel
        channel_id = False
        channel_ids = self.env['utm.medium'].sudo().search([('name', '=', 'Import')], limit=1)
        if not channel_ids:
            channel_id = self.env['utm.medium'].sudo().create({'name': 'Import'})
        else:
            channel_id = channel_ids[0]

        # campaign
        # TODO: we're lossing info regarding 'ad_name'
        campaign_id = False
        campaingn_value = dict_row.get('adset_name', False)
        campaign_ids = self.env['utm.campaign'].sudo().search(
            [('name', '=', campaingn_value)], limit=1)
        if not campaign_ids and campaingn_value:
            campaign_id = self.env['utm.campaign'].sudo().create({'name': campaingn_value})
        else:
            campaign_id = campaign_ids[0] if campaign_ids else False

        # lang
        lang_id = False
        lang_ids = self.env['res.lang'].search([('code', '=', lang_code)], limit=1)
        if lang_ids:
            lang_id = lang_ids[0]

        res.update({
            'name': name_value,
            'contact_name': name_value,
            'email_from': email_value if email_value else False,
            'phone': odoo_phone if odoo_phone else False,
            'source_id': source_id.id if source_id else False,
            'som_channel': channel_id.id if channel_id else False,
            'campaign_id': campaign_id.id if campaign_id else False,
            'lang_id': lang_id.id if lang_id else False,
        })
        return res

    def _import_leads_from_gsheets(
            self, connector_id, lang_code,
            send_email_confirmation=False, limit=10, autoassign_user=True, str_from_date=None):
        data = connector_id.get_data_from_google_sheet()
        if not data:
            _logger.warning("No data retrieved from Google Sheet: %s", connector_id.name)
            return False
        try:
            # we get a list without duplicates in original data
            data = list({d['id']: d for d in data}.values())

            # filter by date if param is set
            if str_from_date:
                date_from = datetime.strptime(str_from_date, "%Y-%m-%d").date()
                # created_time format: 2026-04-02T15:21:03+02:00
                data = [
                    d for d in data if 'created_time' in d and datetime.strptime(
                        d['created_time'][:10], "%Y-%m-%d").date() >= date_from]

            count_data = len(data)
            _logger.info(
                "Data retrieved from Google Sheet '%s': %s rows", connector_id.name, count_data)
            _logger.info("Limit leads to import: %s", limit)
            count_created = 0
            count_error = 0
            count_skipped = 0
            count_processed = 0
            existing_meta_ids = self.with_context(active_test=False).search([
                ('som_id_meta', '!=', False)
            ]).mapped('som_id_meta')
            for dict_row in data:
                meta_id = dict_row.get('id', False)
                if meta_id in existing_meta_ids:
                    count_skipped += 1
                    continue
                data_from_row = self._get_values_from_gsheets_row(dict_row, lang_code=lang_code)
                try:
                    if not data_from_row:
                        count_error += 1
                        continue
                    lead_id = self.create({
                        **data_from_row,
                        'som_id_meta': meta_id,
                        'type': 'opportunity',
                        'user_id': False,
                    })
                    lead_id.assign_partner()
                    if autoassign_user:
                        lead_id.auto_assign_user()
                        lead_id.create_upcomming_activity(force_today=True)
                    if send_email_confirmation:
                        lead_id.action_send_email_confirmation(invoice_received=False)
                    count_created += 1
                except Exception as e:
                    _logger.error("Error creating lead from row with Meta ID %s: %s", meta_id, e)
                    count_error += 1
                finally:
                    count_processed += 1
                    if count_processed >= limit:
                        _logger.info(
                            "Import limit reached (%s leads), stopping import for '%s'",
                            limit, connector_id.name)
                        break
            _logger.info(
                "Import finished for '%s': \n"
                "%s leads created \n"
                "%s errors \n"
                "%s skipped \n"
                "%s rows processed",
                connector_id.name, count_created, count_error, count_skipped, count_processed)

        except Exception as e:
            _logger.error("Error processing data from Google Sheet: %s", e)

        return True

    @api.model
    def _import_leads_from_gsheets_cron(
            self,
            send_email_confirmation=False, limit=10, autoassign_user=True, str_from_date=None):
        dict_gsheets_connectors = {
            'ca_ES': 'som_crm.som_gsheets_connector_notoriety_campaign_meta_ca',
            'es_ES': 'som_crm.som_gsheets_connector_notoriety_campaign_meta_es',
        }
        for lang_code, xml_id in dict_gsheets_connectors.items():
            connector_id = self.env.ref(xml_id, raise_if_not_found=False) or False
            if not connector_id:
                _logger.warning(f"Google Sheets connector for {xml_id} not found")
                continue
            _logger.info(
                f"Starting import of leads from: {connector_id.name} for language {lang_code}")
            self._import_leads_from_gsheets(
                connector_id, lang_code,
                send_email_confirmation=send_email_confirmation,
                limit=limit,
                autoassign_user=autoassign_user,
                str_from_date=str_from_date)

    def _som_mail_prepare_for_domain_search(self, email, min_email_length=0):
        from odoo.tools import email_normalize
        if not email:
            return False
        email_tocheck = email_normalize(email, strict=False)
        if not email_tocheck:
            email_tocheck = email.casefold()

        if email_tocheck and min_email_length and len(email_tocheck) < min_email_length:
            return False

        parts = email_tocheck.rsplit('@', maxsplit=1)
        if len(parts) == 1:
            return email_tocheck
        lead_email_domain = parts[1]

        blacklisted = self.env['som.crm.mail.domain.blacklist'].get_all_blacklisted_domains()
        if lead_email_domain in blacklisted:
            return email_tocheck
        return '@' + lead_email_domain

    @api.depends('email_from', 'partner_id', 'contact_name', 'partner_name')
    def _compute_potential_lead_duplicates(self):
        MIN_EMAIL_LENGTH = 7
        MIN_NAME_LENGTH = 6
        MIN_PHONE_LENGTH = 8
        SEARCH_RESULT_LIMIT = 21

        def return_if_relevant(model_name, domain):
            # Includes archived records and transcend multi-company record rules
            model = self.env[model_name].sudo().with_context(active_test=False)
            res = model.search(domain, limit=SEARCH_RESULT_LIMIT)
            return res if len(res) < SEARCH_RESULT_LIMIT else model

        for lead in self:
            lead_id = lead._origin.id if isinstance(lead.id, models.NewId) else lead.id
            common_lead_domain = [
                ('id', '!=', lead_id)
            ]

            duplicate_lead_ids = self.env['crm.lead']
            email_search = lead._som_mail_prepare_for_domain_search(lead.email_from, min_email_length=MIN_EMAIL_LENGTH)

            if email_search:
                duplicate_lead_ids |= return_if_relevant('crm.lead', common_lead_domain + [
                    '|', ('email_normalized', 'ilike', email_search), ('email_from', 'ilike', email_search)
                ])
            if lead.partner_name and len(lead.partner_name.strip()) >= MIN_NAME_LENGTH:
                duplicate_lead_ids |= return_if_relevant('crm.lead', common_lead_domain + [
                    ('partner_name', 'ilike', lead.partner_name)
                ])
            if lead.contact_name and len(lead.contact_name.strip()) >= MIN_NAME_LENGTH:
                duplicate_lead_ids |= return_if_relevant('crm.lead', common_lead_domain + [
                    ('contact_name', 'ilike', lead.contact_name)
                ])
            if lead.partner_id and lead.partner_id.commercial_partner_id:
                duplicate_lead_ids |= lead.with_context(active_test=False).search(common_lead_domain + [
                    ("partner_id", "child_of", lead.partner_id.commercial_partner_id.id)
                ])
            if lead.phone and len(lead.phone.strip()) >= MIN_PHONE_LENGTH:
                duplicate_lead_ids |= return_if_relevant('crm.lead', common_lead_domain + [
                    ('phone_mobile_search', 'ilike', lead.phone)
                ])
            if lead.mobile and len(lead.mobile.strip()) >= MIN_PHONE_LENGTH:
                duplicate_lead_ids |= return_if_relevant('crm.lead', common_lead_domain + [
                    ('phone_mobile_search', 'ilike', lead.mobile)
                ])

            lead.duplicate_lead_ids = duplicate_lead_ids + lead
            lead.duplicate_lead_count = len(duplicate_lead_ids)

    @api.model
    def _process_welcome_cron(self, limit=50):
        _logger.info("Starting welcome email cron")
        origin_stage = self.env.ref('crm.stage_lead1', raise_if_not_found=False)
        if not origin_stage:
            _logger.warning("Origin stage crm.stage_lead1 not found, skipping")
            return

        leads = self.search([
            ('stage_id', '=', origin_stage.id),
            ('som_lead_integration_id', '=', False),
            ('partner_id', '!=', False),
            ('email_from', '!=', False),
        ], limit=limit)
        _logger.info(f"Leads found for welcome email: {len(leads)}")
        leads._process_welcome()
        _logger.info("Welcome email cron finished")

    def _process_welcome(self):
        company = self.env.company
        template_ca = company.som_crm_lead_welcome_template_id
        template_es = company.som_crm_lead_welcome_template_es_id
        target_stage = company.som_crm_lead_welcome_stage_id
        origin_stage = self.env.ref('crm.stage_lead1', raise_if_not_found=False)
        lang_es = self.env.ref('base.lang_es', raise_if_not_found=False)

        if not template_ca or not target_stage or not origin_stage:
            _logger.warning(
                "Some configuration missing for welcome email. Skipping welcome email sending.",
            )
            return

        for lead in self.filtered(
            lambda x: not x.som_lead_integration_id and
                x.stage_id == origin_stage and x.partner_id and x.email_from
        ):
            try:
                lang = lead.lang_id.code or ''
                is_spanish = lang_es and lang == lang_es.code
                template = template_es if (is_spanish and template_es) else template_ca
                template.send_mail(lead.id, force_send=True)
                lead.activity_ids.unlink()
                lead.stage_id = target_stage
                _logger.info(f"Welcome email sent and stage updated for lead ID {lead.id}")
            except Exception as e:
                _logger.error(f"Error sending welcome email for lead ID {lead.id}: {e}")
