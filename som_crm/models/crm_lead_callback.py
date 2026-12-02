# -*- coding: utf-8 -*-
import asyncio
from datetime import timedelta
import json
from time import monotonic
from urllib.parse import quote
import uuid

import aiohttp

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError


# A JSON/RPC-supplied context must not be able to suppress result notifications.
_DEFER_CALLBACK = object()
MAX_RESPONSE_BYTES = 64 * 1024
CALLBACK_TIMEOUT = 10.0


class CRMLeadCallback(models.Model):
    _name = 'som.crm.lead.callback'
    _description = 'Collaborator lead result callback'
    _order = 'id desc'
    _rec_name = 'id_external_lead'

    lead_id = fields.Many2one('crm.lead', ondelete='set null', readonly=True)
    integration_id = fields.Many2one(
        'som.crm.lead.integration', required=True, ondelete='restrict', index=True, readonly=True,
    )
    id_external_lead = fields.Char(required=True, index=True, readonly=True)
    stage = fields.Selection([('won', 'Won'), ('lost', 'Lost')], required=True, readonly=True)
    closing_date = fields.Date(required=True, readonly=True)
    closing_reason = fields.Char(readonly=True)
    event_key = fields.Char(required=True, default=lambda self: uuid.uuid4().hex, readonly=True)
    state = fields.Selection(
        [('pending', 'Pending'), ('sent', 'Sent'), ('failed', 'Failed')],
        required=True, default='pending', index=True, readonly=True,
    )
    attempts = fields.Integer(default=0, readonly=True)
    next_attempt = fields.Datetime(default=fields.Datetime.now, index=True, readonly=True)
    sent_at = fields.Datetime(readonly=True)
    http_status = fields.Integer(readonly=True)
    last_error = fields.Char(readonly=True)
    request_url = fields.Char(string='Last request URL', readonly=True)
    request_method = fields.Char(string='Last request method', readonly=True)
    request_payload = fields.Text(string='Last request payload', readonly=True)
    request_date = fields.Datetime(string='Last attempt at', readonly=True)
    request_duration = fields.Float(string='Duration (seconds)', digits=(16, 3), readonly=True)
    response_body = fields.Text(string='Last response body', readonly=True)
    response_body_pretty = fields.Text(
        string='Last response body', compute='_compute_response_body_pretty',
    )
    response_content_type = fields.Char(string='Response content type', readonly=True)
    response_truncated = fields.Boolean(string='Response truncated', readonly=True)
    response_read_error = fields.Char(string='Response read error', readonly=True)

    _sql_constraints = [
        ('event_key_unique', 'unique(event_key)', 'The callback event key must be unique.'),
    ]

    @api.depends('response_body')
    def _compute_response_body_pretty(self):
        for callback in self:
            body = callback.response_body
            if body:
                try:
                    body = json.dumps(json.loads(body), ensure_ascii=False, indent=2)
                except (ValueError, RecursionError):
                    # Preserve plain text, HTML and incomplete/truncated JSON.
                    pass
            callback.response_body_pretty = body

    def _payload(self):
        self.ensure_one()
        return {
            'zoho_deal_id': self.id_external_lead,
            'stage': self.stage,
            'closing_date': fields.Date.to_string(self.closing_date),
            'closing_reason': self.closing_reason or '',
        }

    def action_retry(self):
        if not (self.env.user.has_group('sales_team.group_sale_manager')
                or self.env.user.has_group('base.group_system')):
            raise AccessError(_('Only CRM managers or administrators can retry callbacks.'))
        self.check_access_rights('read')
        self.check_access_rule('read')
        self.filtered(lambda event: event.state == 'failed').sudo().write({
            'state': 'pending', 'attempts': 0, 'next_attempt': fields.Datetime.now(),
        })

    @staticmethod
    def _sanitize_http_text(text, token, incomplete=False):
        """Never persist the outbound credential, including common escaped forms."""
        secrets = {token, json.dumps(token)[1:-1], quote(token, safe='')} if token else set()
        for secret in sorted(secrets, key=len, reverse=True):
            text = text.replace(secret, '[REDACTED]')
            if incomplete:
                # A cut-off body may end halfway through an echoed credential.
                for size in range(min(len(secret) - 1, len(text)), 0, -1):
                    if text.endswith(secret[:size]):
                        text = text[:-size] + '[REDACTED]'
                        break
        # PostgreSQL text columns cannot contain NUL bytes.
        return text.replace('\x00', '\ufffd')

    async def _response_diagnostics(self, response, token):
        body = bytearray()
        read_error = False
        try:
            async for chunk in response.content.iter_chunked(4096):
                body.extend(chunk[:MAX_RESPONSE_BYTES + 1 - len(body)])
                # Keep storage bounded, but receive the whole response within
                # the same call timeout even after the capture limit is reached.
        except asyncio.TimeoutError:
            read_error = 'timeout'
        except aiohttp.ClientError:
            read_error = 'incomplete_response'
        truncated = len(body) > MAX_RESPONSE_BYTES
        try:
            text = bytes(body[:MAX_RESPONSE_BYTES]).decode(response.charset or 'utf-8', errors='replace')
        except LookupError:
            text = bytes(body[:MAX_RESPONSE_BYTES]).decode('utf-8', errors='replace')
        return {
            'response_body': self._sanitize_http_text(text, token, truncated or bool(read_error)),
            'response_content_type': self._sanitize_http_text(
                response.headers.get('Content-Type', ''), token,
            ),
            'response_truncated': truncated,
            'response_read_error': read_error,
        }

    async def _post_callback(self, url, payload, token, values):
        timeout = aiohttp.ClientTimeout(total=CALLBACK_TIMEOUT, ceil_threshold=float('inf'))
        async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as session:
            async with session.post(
                url, json=payload,
                headers={
                    'Authorization': 'Bearer %s' % token,
                    'Idempotency-Key': self.event_key,
                },
                allow_redirects=False, ssl=True,
            ) as response:
                values['http_status'] = response.status
                values.update(await self._response_diagnostics(response, token))
                if values['response_read_error'] == 'timeout':
                    raise asyncio.TimeoutError()

    def _deliver(self):
        self.ensure_one()
        integration = self.integration_id
        token = integration.callback_token or ''
        url, method, payload = integration.callback_url, integration.callback_method, self._payload()
        started = monotonic()
        values = {
            'request_url': self._sanitize_http_text(url or '', token),
            'request_method': method,
            'request_payload': self._sanitize_http_text(
                json.dumps(payload, ensure_ascii=False, indent=2), token,
            ),
            'request_date': fields.Datetime.now(),
            # Replace, rather than keep, the previous attempt's response.
            'response_body': False, 'response_content_type': False,
            'response_truncated': False, 'response_read_error': False,
        }
        error = False
        try:
            # Recheck at delivery time, including configuration edited since enqueueing.
            integration._check_callback_configuration()
            asyncio.run(self._post_callback(url, payload, token, values))
            if not 200 <= values['http_status'] < 300:
                error = 'http_error'
        except ValidationError:
            error = 'configuration_error'
        except asyncio.TimeoutError:
            error = 'timeout'
            if values.get('http_status'):
                values['response_read_error'] = 'timeout'
        except aiohttp.ClientError:
            # Raw exception messages may contain credentials or personal data.
            error = 'request_error'

        attempts = self.attempts + 1
        values.update(
            attempts=attempts, http_status=values.get('http_status', 0), last_error=error,
            request_duration=monotonic() - started,
        )
        if not error:
            values.update(state='sent', sent_at=fields.Datetime.now(), next_attempt=False)
        elif attempts >= 5:
            values.update(state='failed', next_attempt=False)
        else:
            delay = (1, 5, 15, 60)[attempts - 1]
            values['next_attempt'] = fields.Datetime.now() + timedelta(minutes=delay)
        self.write(values)

    @api.model
    def _cron_send_callbacks(self):
        self = self.sudo()
        self.flush_model()
        self.env['som.crm.lead.integration'].flush_model()
        # ORM domains cannot express the correlated "no older unsent event" check.
        # Locking also prevents concurrent workers from sending the same event.
        self.env.cr.execute("""
            SELECT event.id
              FROM som_crm_lead_callback event
              JOIN som_crm_lead_integration integration ON integration.id = event.integration_id
             WHERE event.state = 'pending' AND event.next_attempt <= %s
               AND integration.active AND integration.callback_enabled
               AND NOT EXISTS (
                   SELECT 1 FROM som_crm_lead_callback earlier
                    WHERE earlier.integration_id = event.integration_id
                      AND earlier.id_external_lead = event.id_external_lead
                      AND earlier.id < event.id AND earlier.state != 'sent'
               )
             ORDER BY event.id
             LIMIT 5
             FOR UPDATE OF event SKIP LOCKED
        """, [fields.Datetime.now()])
        for event in self.browse([row[0] for row in self.env.cr.fetchall()]):
            event._deliver()


class CRMLead(models.Model):
    _inherit = 'crm.lead'

    som_lead_callback_ids = fields.One2many(
        'som.crm.lead.callback', 'lead_id', string='Collaborator callbacks',
        readonly=True, copy=False, groups='sales_team.group_sale_manager,base.group_system',
    )
    som_lead_callback_count = fields.Integer(
        string='Collaborator callback count', compute='_compute_som_lead_callback_count',
        groups='sales_team.group_sale_manager,base.group_system',
    )

    @api.depends('som_lead_callback_ids')
    def _compute_som_lead_callback_count(self):
        lead_ids = self._origin.ids
        grouped = self.env['som.crm.lead.callback'].read_group(
            [('lead_id', 'in', lead_ids)], ['lead_id'], ['lead_id'],
        ) if lead_ids else []
        counts = {group['lead_id'][0]: group['lead_id_count'] for group in grouped}
        for lead in self:
            lead.som_lead_callback_count = counts.get(lead._origin.id, 0)

    def action_open_som_lead_callbacks(self):
        self.ensure_one()
        self.check_access_rights('read')
        self.check_access_rule('read')
        self.env['som.crm.lead.callback'].check_access_rights('read')
        action = self.env['ir.actions.actions']._for_xml_id(
            'som_crm.som_crm_lead_callback_action',
        )
        action['domain'] = [('lead_id', '=', self.id)]
        return action

    def _collaborator_result(self):
        self.ensure_one()
        return 'lost' if not self.active else ('won' if self.stage_id.is_won else False)

    def _enqueue_result_callbacks(self, previous):
        events = []
        for lead in self:
            result = lead._collaborator_result()
            integration = lead.som_lead_integration_id.sudo()
            if (not integration or not lead.id_external_lead or not integration.callback_enabled
                    or not result or previous[lead.id] == result):
                continue
            events.append({
                'lead_id': lead.id, 'integration_id': integration.id,
                'id_external_lead': lead.id_external_lead, 'stage': result,
                # Use the closure date, not the later delivery/retry date (UTC).
                'closing_date': fields.Date.to_date(lead.date_closed or fields.Datetime.now()),
                # The partner requires this exact, untranslated literal for won leads.
                'closing_reason': 'Guanyat' if result == 'won' else (lead.lost_reason_id.name or ''),
            })
        if events:
            # The originating write has already passed CRM access checks. Salespeople
            # may trigger events, but cannot forge or edit outbox records directly.
            self.env['som.crm.lead.callback'].sudo().create(events)

    def write(self, vals):
        track = bool({'active', 'stage_id'}.intersection(vals))
        previous = {lead.id: lead._collaborator_result() for lead in self} if track else {}
        result = super().write(vals)
        if track and self.env.context.get('som_defer_result_callback') is not _DEFER_CALLBACK:
            self._enqueue_result_callbacks(previous)
        return result

    def action_set_lost(self, **additional_values):
        previous = {lead.id: lead._collaborator_result() for lead in self}
        # Core archives first and only then writes lost_reason_id. Capture the
        # complete operation so its immutable event contains the actual reason.
        result = super(CRMLead, self.with_context(
            som_defer_result_callback=_DEFER_CALLBACK,
        )).action_set_lost(
            **additional_values
        )
        self._enqueue_result_callbacks(previous)
        return result
