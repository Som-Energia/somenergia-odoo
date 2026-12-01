# -*- coding: utf-8 -*-
import ast
from datetime import timedelta
import json
from unittest.mock import patch

import requests
from lxml import etree

from odoo import fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests.common import TransactionCase, tagged

from .test_partner_lead_api import CollaboratorIntakeFixture


@tagged('som_crm_partner_callback')
class TestCollaboratorLeadCallback(CollaboratorIntakeFixture, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.integration.write({
            'callback_enabled': True,
            'callback_url': 'https://collaborator.example.com/lead-result',
            'callback_token': 'outbound-test-token',
        })
        cls.won_stage = cls.env['crm.stage'].create({'name': 'Callback won', 'is_won': True})
        cls.loss_reason = cls.env['crm.lost.reason'].create({'name': 'Offer declined'})
        cls.Callback = cls.env['som.crm.lead.callback']
        cls.manager = cls.env['res.users'].create({
            'name': 'Callback manager', 'login': 'callback_manager',
            'groups_id': [(6, 0, [cls.env.ref('sales_team.group_sale_manager').id])],
        })

    def _events(self, lead):
        return self.Callback.search([('lead_id', '=', lead.id)], order='id')

    def _win(self):
        lead, _ = self._receive()
        lead.write({'stage_id': self.won_stage.id})
        return lead, self._events(lead)

    def _session(self, mock_session, status=200, body=b'', content_type='application/json'):
        session = mock_session.return_value.__enter__.return_value
        response = requests.Response()
        response.status_code = status
        response._content = body
        response._content_consumed = True
        response.encoding = 'utf-8'
        response.headers['Content-Type'] = content_type
        session.post.return_value.__enter__.return_value = response
        return session

    def _due(self, event):
        event.write({'next_attempt': fields.Datetime.now() - timedelta(seconds=1)})

    def test_won_payload_is_snapshot_and_trigger_never_calls_http(self):
        lead, _ = self._receive()
        lead.lost_reason_id = self.loss_reason
        with patch('odoo.addons.som_crm.models.crm_lead_callback.requests.Session') as http:
            lead.write({'stage_id': self.won_stage.id})
            http.assert_not_called()
        event = self._events(lead)
        self.assertEqual(len(event), 1)
        self.assertEqual(event._payload(), {
            'zoho_deal_id': lead.id_external_lead, 'stage': 'won',
            'closing_date': fields.Date.to_string(lead.date_closed.date()), 'closing_reason': 'Guanyat',
        })
        lead.write({'name': 'Edited later', 'date_closed': '2020-01-01 12:00:00'})
        self.assertNotEqual(event.closing_date, lead.date_closed.date())

    def test_lost_wizard_captures_reason_after_core_archive(self):
        lead, _ = self._receive()
        wizard = self.env['crm.lead.lost'].with_context(active_ids=lead.ids).create({
            'lost_reason_id': self.loss_reason.id,
        })
        wizard.action_lost_reason_apply()
        event = self._events(lead)
        self.assertEqual(len(event), 1)
        self.assertEqual(event.stage, 'lost')
        self.assertEqual(event._payload()['closing_reason'], self.loss_reason.name)
        self.loss_reason.name = 'Renamed later'
        self.assertEqual(event.closing_reason, 'Offer declined')

    def test_archive_without_reason_and_unchanged_writes(self):
        lead, _ = self._receive()
        lead.write({'active': False})
        lead.write({'active': False})
        lead.write({'name': 'Still lost'})
        self.assertEqual(len(self._events(lead)), 1)
        self.assertEqual(self._events(lead)._payload()['closing_reason'], '')

    def test_won_then_archived_is_lost_even_in_won_stage(self):
        lead, _ = self._win()
        lead.action_archive()
        events = self._events(lead)
        self.assertEqual(events.mapped('stage'), ['won', 'lost'])
        self.assertEqual([event._payload()['closing_reason'] for event in events], ['Guanyat', ''])
        self.assertTrue(lead.stage_id.is_won)
        lead.write({'stage_id': self.won_stage.id})
        self.assertEqual(self._events(lead), events)

    def test_reopening_is_silent_and_next_closure_creates_new_event(self):
        lead, _ = self._win()
        other_won = self.env['crm.stage'].create({'name': 'Another won', 'is_won': True})
        lead.write({'stage_id': other_won.id})
        self.assertEqual(len(self._events(lead)), 1)
        lead.write({'stage_id': self.integration.stage_id.id})
        self.assertEqual(len(self._events(lead)), 1)
        lead.write({'stage_id': self.won_stage.id})
        self.assertEqual(self._events(lead).mapped('stage'), ['won', 'won'])
        self.assertEqual(len(set(self._events(lead).mapped('event_key'))), 2)

    def test_lost_then_won_via_standard_action(self):
        lead, _ = self._receive()
        lead.action_set_lost(lost_reason_id=self.loss_reason.id)
        lead.action_set_won()
        self.assertEqual(self._events(lead).mapped('stage'), ['lost', 'won'])
        self.assertEqual(self._events(lead)[1]._payload()['closing_reason'], 'Guanyat')

    def test_existing_callback_reason_is_not_changed_at_delivery(self):
        _, event = self._win()
        # Simulate a callback snapshot created under the previous contract.
        event.closing_reason = False
        with patch('odoo.addons.som_crm.models.crm_lead_callback.requests.Session') as http:
            session = self._session(http)
            self.Callback._cron_send_callbacks()
        self.assertEqual(session.post.call_args.kwargs['json']['closing_reason'], '')
        self.assertEqual(json.loads(event.request_payload)['closing_reason'], '')
        self.assertFalse(event.closing_reason)
        self.assertEqual(event.state, 'sent')

    def test_multi_record_transition_and_salesperson_can_trigger(self):
        first, _ = self._receive()
        second, _ = self._receive(id_external_lead='second')
        (first | second).with_user(self.salesperson).write({'stage_id': self.won_stage.id})
        self.assertEqual(len(self._events(first) | self._events(second)), 2)
        with self.assertRaises(AccessError):
            self.Callback.with_user(self.salesperson).search([])

    def test_only_origin_leads_with_callback_enabled_are_queued(self):
        self.integration.callback_enabled = False
        lead, _ = self._win()
        self.assertFalse(self._events(lead))
        manual = self.env['crm.lead'].create({'name': 'Manual lead'})
        manual.write({'stage_id': self.won_stage.id})
        manual.action_archive()
        self.assertFalse(self._events(manual))
        self.integration.callback_enabled = True
        lead.write({'name': 'No retroactive notification'})
        self.assertFalse(self._events(lead))

    def test_intake_switches_do_not_block_existing_lead_results(self):
        lead, _ = self._receive()
        self.integration.enabled = False
        self.env['ir.config_parameter'].sudo().set_param('som_crm.collaborator_intake_enabled', False)
        lead.write({'stage_id': self.won_stage.id})
        self.assertEqual(len(self._events(lead)), 1)

    def test_rollback_removes_event_and_lead_change(self):
        lead, _ = self._receive()
        with self.assertRaisesRegex(ValueError, 'Rollback'), self.env.cr.savepoint():
            lead.write({'stage_id': self.won_stage.id})
            self.assertEqual(len(self._events(lead)), 1)
            raise ValueError('Rollback')
        self.assertFalse(self._events(lead))
        self.assertFalse(lead.stage_id.is_won)

    def test_public_context_cannot_suppress_notification(self):
        lead, _ = self._receive()
        lead.with_context(som_defer_result_callback=True).write({'active': False})
        self.assertEqual(len(self._events(lead)), 1)

    def test_callback_configuration_requires_trusted_https_and_safe_token(self):
        for values in (
            {'callback_url': 'http://collaborator.example.com/result'},
            {'callback_url': 'https:///missing-host'},
            {'callback_url': 'https://user:password@example.com/result'},
            {'callback_url': 'https://example.com/result#fragment'},
            {'callback_url': 'https://example.com:bad/result'},
            {'callback_url': 'https://example.com/with space'},
            {'callback_url': False},
            {'callback_token': False},
            {'callback_token': 'secret\r\nInjected: true'},
            {'callback_token': 'secret\x00'},
        ):
            with self.subTest(values=values), self.assertRaises(ValidationError), self.env.cr.savepoint():
                self.integration.write(values)
        duplicate = self.integration.copy({'name': 'Copy', 'code': 'callback_copy'})
        self.assertFalse(duplicate.callback_enabled)
        self.assertFalse(duplicate.callback_token)

    def test_credentials_configuration_and_outbox_cannot_be_forged(self):
        for user in (self.salesperson, self.manager):
            integration = self.integration.with_user(user)
            with self.assertRaises(AccessError):
                integration.read(['callback_token'])
            with self.assertRaises(AccessError):
                integration.write({'callback_url': 'https://attacker.example.com/result'})
        lead, event = self._win()
        values = {
            'lead_id': lead.id, 'integration_id': self.integration.id,
            'id_external_lead': 'forged', 'stage': 'won', 'closing_date': fields.Date.today(),
        }
        with self.assertRaises(AccessError):
            self.Callback.with_user(self.manager).create(values)
        with self.assertRaises(AccessError):
            event.with_user(self.manager).write({'stage': 'lost'})
        with self.assertRaises(AccessError):
            event.with_user(self.salesperson).action_retry()

    def test_manager_can_still_create_an_intake_integration_without_callbacks(self):
        integration = self.env['som.crm.lead.integration'].with_user(self.manager).create({
            'name': 'Manager integration', 'code': 'manager_callback_disabled',
            'team_id': self.team.id, 'stage_id': self.integration.stage_id.id,
        })
        self.assertFalse(integration.sudo().callback_enabled)

    def test_prepared_http_request_contains_json_bearer_and_verifies_tls(self):
        _, event = self._win()
        response = requests.Response()
        response.status_code = 200
        response._content = b''
        response._content_consumed = True
        with patch('requests.sessions.get_netrc_auth') as netrc, patch(
                'requests.Session.send', return_value=response) as send:
            self.Callback._cron_send_callbacks()
        netrc.assert_not_called()
        prepared = send.call_args.args[0]
        self.assertEqual(prepared.method, 'POST')
        self.assertEqual(prepared.url, self.integration.callback_url)
        self.assertEqual(prepared.headers['Authorization'], 'Bearer outbound-test-token')
        self.assertEqual(prepared.headers['Content-Type'], 'application/json')
        self.assertEqual(prepared.headers['Idempotency-Key'], event.event_key)
        self.assertEqual(json.loads(prepared.body), event._payload())
        self.assertTrue(send.call_args.kwargs['verify'])
        self.assertFalse(send.call_args.kwargs['allow_redirects'])
        self.assertEqual(event.state, 'sent')

    def test_delivery_uses_bearer_json_timeout_and_stable_idempotency_key(self):
        _, event = self._win()
        with patch('odoo.addons.som_crm.models.crm_lead_callback.requests.Session') as http:
            session = self._session(http, status=201)
            self.Callback._cron_send_callbacks()
        self.assertFalse(session.trust_env)
        session.post.assert_called_once_with(
            self.integration.callback_url, json=event._payload(),
            headers={
                'Authorization': 'Bearer outbound-test-token', 'Idempotency-Key': event.event_key,
            },
            timeout=(3.05, 10), allow_redirects=False, stream=True,
        )
        self.assertEqual(event.state, 'sent')
        self.assertEqual(event.attempts, 1)
        self.assertEqual(event.http_status, 201)
        self.assertTrue(event.sent_at)
        with patch('odoo.addons.som_crm.models.crm_lead_callback.requests.Session') as http:
            self.Callback._cron_send_callbacks()
            http.assert_not_called()

    def test_transient_error_retry_preserves_payload_key_and_closing_date(self):
        _, event = self._win()
        payload, key = event._payload(), event.event_key
        with patch('odoo.addons.som_crm.models.crm_lead_callback.requests.Session') as http:
            session = self._session(http)
            session.post.side_effect = requests.Timeout('private-token-and-payload')
            self.Callback._cron_send_callbacks()
        self.assertEqual(event.state, 'pending')
        self.assertEqual(event.last_error, 'timeout')
        self.assertEqual(event.attempts, 1)
        self.assertGreater(event.next_attempt, fields.Datetime.now())
        self._due(event)
        self.integration.callback_token = 'rotated-token'
        with patch('odoo.addons.som_crm.models.crm_lead_callback.requests.Session') as http:
            session = self._session(http, status=204)
            self.Callback._cron_send_callbacks()
            self.assertEqual(session.post.call_args.kwargs['json'], payload)
            self.assertEqual(session.post.call_args.kwargs['headers'], {
                'Authorization': 'Bearer rotated-token', 'Idempotency-Key': key,
            })
        self.assertEqual(event.state, 'sent')
        self.assertEqual(event.attempts, 2)
        self.assertFalse(event.last_error)

    def test_failures_block_later_results_until_manual_retry_succeeds(self):
        lead, first = self._win()
        lead.action_archive()
        second = self._events(lead)[1]
        for attempt in range(5):
            self._due(first)
            with patch('odoo.addons.som_crm.models.crm_lead_callback.requests.Session') as http:
                session = self._session(http, status=503)
                self.Callback._cron_send_callbacks()
                session.post.assert_called_once()
            self.assertEqual(first.attempts, attempt + 1)
            self.assertEqual(second.attempts, 0)
        self.assertEqual(first.state, 'failed')
        with patch('odoo.addons.som_crm.models.crm_lead_callback.requests.Session') as http:
            self.Callback._cron_send_callbacks()
            http.assert_not_called()
        key = first.event_key
        first.with_user(self.manager).action_retry()
        self.assertEqual(first.event_key, key)
        self.assertEqual(first.attempts, 0)
        with patch('odoo.addons.som_crm.models.crm_lead_callback.requests.Session') as http:
            session = self._session(http)
            self.Callback._cron_send_callbacks()
            self.assertEqual(first.state, 'sent')
            self.assertEqual(second.state, 'pending')
            self.Callback._cron_send_callbacks()
            self.assertEqual(second.state, 'sent')
            self.assertEqual(
                [call.kwargs['json']['stage'] for call in session.post.call_args_list], ['won', 'lost'],
            )

    def test_http_errors_and_redirects_are_not_success(self):
        _, event = self._win()
        for status in (301, 401, 429, 500):
            self._due(event)
            with patch('odoo.addons.som_crm.models.crm_lead_callback.requests.Session') as http:
                self._session(http, status=status)
                self.Callback._cron_send_callbacks()
            self.assertEqual(event.state, 'pending')
            self.assertEqual(event.http_status, status)
            self.assertEqual(event.last_error, 'http_error')

    def test_network_failure_does_not_store_exception_details(self):
        _, event = self._win()
        with patch('odoo.addons.som_crm.models.crm_lead_callback.requests.Session') as http:
            session = self._session(http)
            session.post.side_effect = requests.ConnectionError('secret-token')
            self.Callback._cron_send_callbacks()
        self.assertEqual(event.last_error, 'request_error')
        self.assertEqual(event.http_status, 0)

    def test_disabled_or_archived_integration_pauses_delivery(self):
        _, event = self._win()
        for values in ({'callback_enabled': False}, {'callback_enabled': True, 'active': False}):
            self.integration.write(values)
            with patch('odoo.addons.som_crm.models.crm_lead_callback.requests.Session') as http:
                self.Callback._cron_send_callbacks()
                http.assert_not_called()
        self.assertEqual(event.attempts, 0)
        self.integration.active = True
        with patch('odoo.addons.som_crm.models.crm_lead_callback.requests.Session') as http:
            self._session(http)
            self.Callback._cron_send_callbacks()
        self.assertEqual(event.state, 'sent')

    def test_backoff_does_not_block_another_lead(self):
        _, first = self._win()
        second, _ = self._receive(id_external_lead='another-lead')
        second.write({'active': False})
        first.write({'next_attempt': fields.Datetime.now() + timedelta(hours=1)})
        with patch('odoo.addons.som_crm.models.crm_lead_callback.requests.Session') as http:
            session = self._session(http)
            self.Callback._cron_send_callbacks()
            session.post.assert_called_once()
        self.assertEqual(first.state, 'pending')
        self.assertEqual(self._events(second).state, 'sent')

    def test_same_external_id_in_another_integration_is_not_blocked(self):
        _, first = self._win()
        other = self.integration.copy({
            'name': 'Other callback', 'code': 'other_callback',
            'callback_enabled': True, 'callback_url': 'https://other.example.com/result',
            'callback_token': 'other-token',
        })
        second, _ = other._receive_lead(self._payload())
        second.write({'active': False})
        first.write({'next_attempt': fields.Datetime.now() + timedelta(hours=1)})
        with patch('odoo.addons.som_crm.models.crm_lead_callback.requests.Session') as http:
            session = self._session(http)
            self.Callback._cron_send_callbacks()
            self.assertEqual(session.post.call_args.args[0], other.callback_url)
            self.assertEqual(
                session.post.call_args.kwargs['headers']['Authorization'], 'Bearer other-token',
            )
        self.assertEqual(first.state, 'pending')
        self.assertEqual(self._events(second).state, 'sent')

    def test_batch_is_bounded_and_remaining_events_are_sent_next_run(self):
        leads = self.env['crm.lead']
        for index in range(6):
            lead, _ = self._receive(id_external_lead='batch-%s' % index)
            leads |= lead
        leads.write({'stage_id': self.won_stage.id})
        events = self.Callback.search([('lead_id', 'in', leads.ids)])
        with patch('odoo.addons.som_crm.models.crm_lead_callback.requests.Session') as http:
            session = self._session(http)
            self.Callback._cron_send_callbacks()
            self.assertEqual(session.post.call_count, 5)
            self.assertEqual(len(events.filtered(lambda event: event.state == 'pending')), 1)
            self.Callback._cron_send_callbacks()
            self.assertEqual(session.post.call_count, 6)
        self.assertEqual(set(events.mapped('state')), {'sent'})

    def test_last_request_and_response_are_snapshots_for_manual_debugging(self):
        _, event = self._win()
        self.assertFalse(event.request_date)
        with patch('odoo.addons.som_crm.models.crm_lead_callback.monotonic', side_effect=[10, 12.25]), patch(
                'odoo.addons.som_crm.models.crm_lead_callback.requests.Session') as http:
            self._session(http, status=422, body=b'{"error": "Unknown deal"}')
            self.Callback._cron_send_callbacks()
        self.assertEqual(event.request_url, self.integration.callback_url)
        self.assertEqual(event.request_method, 'POST')
        self.assertEqual(json.loads(event.request_payload), event._payload())
        self.assertTrue(event.request_date)
        self.assertEqual(event.request_duration, 2.25)
        self.assertEqual(event.http_status, 422)
        self.assertEqual(event.response_body, '{"error": "Unknown deal"}')
        self.assertEqual(event.response_content_type, 'application/json')
        self.assertFalse(event.response_truncated)
        self.integration.callback_url = 'https://other.example.com/result'
        self.assertNotEqual(event.request_url, self.integration.callback_url)

    def test_retry_keeps_last_call_until_replaced_by_next_attempt(self):
        _, event = self._win()
        with patch('odoo.addons.som_crm.models.crm_lead_callback.requests.Session') as http:
            self._session(http, status=500, body=b'Previous failure')
            self.Callback._cron_send_callbacks()
        previous_url = event.request_url
        event.write({'state': 'failed'})
        event.with_user(self.manager).action_retry()
        self.assertEqual(event.http_status, 500)
        self.assertEqual(event.last_error, 'http_error')
        self.assertEqual(event.response_body, 'Previous failure')
        self.integration.callback_url = 'https://new.example.com/result'
        with patch('odoo.addons.som_crm.models.crm_lead_callback.requests.Session') as http:
            self._session(http, body=b'{"accepted": true}')
            self.Callback._cron_send_callbacks()
        self.assertNotEqual(event.request_url, previous_url)
        self.assertEqual(event.request_url, self.integration.callback_url)
        self.assertEqual(event.response_body, '{"accepted": true}')
        self.assertEqual(event.state, 'sent')
        self.assertFalse(event.last_error)

    def test_timeout_clears_previous_response_but_records_latest_request(self):
        _, event = self._win()
        with patch('odoo.addons.som_crm.models.crm_lead_callback.requests.Session') as http:
            self._session(http, status=503, body=b'Previous response')
            self.Callback._cron_send_callbacks()
        self._due(event)
        with patch('odoo.addons.som_crm.models.crm_lead_callback.requests.Session') as http:
            session = self._session(http)
            session.post.side_effect = requests.Timeout('sensitive exception details')
            self.Callback._cron_send_callbacks()
        self.assertEqual(event.request_url, self.integration.callback_url)
        self.assertEqual(json.loads(event.request_payload), event._payload())
        self.assertEqual(event.last_error, 'timeout')
        self.assertEqual(event.http_status, 0)
        self.assertFalse(event.response_body)
        self.assertFalse(event.response_content_type)
        self.assertFalse(event.response_read_error)

    def test_response_body_read_failure_does_not_retry_acknowledged_delivery(self):
        _, event = self._win()
        with patch('odoo.addons.som_crm.models.crm_lead_callback.requests.Session') as http:
            session = self._session(http)
            response = session.post.return_value.__enter__.return_value
            with patch.object(response, 'iter_content', side_effect=requests.ConnectionError('secret')):
                self.Callback._cron_send_callbacks()
        self.assertEqual(event.state, 'sent')
        self.assertEqual(event.http_status, 200)
        self.assertFalse(event.last_error)
        self.assertEqual(event.response_read_error, 'incomplete_response')
        self.assertFalse(event.response_body)

    def test_response_is_bounded_and_truncation_is_visible(self):
        from ..models.crm_lead_callback import MAX_RESPONSE_BYTES
        _, event = self._win()
        with patch('odoo.addons.som_crm.models.crm_lead_callback.requests.Session') as http:
            session = self._session(http, body=b'x' * (MAX_RESPONSE_BYTES * 2))
            response = session.post.return_value.__enter__.return_value
            with patch.object(response, 'iter_content', wraps=response.iter_content) as chunks:
                self.Callback._cron_send_callbacks()
            chunks.assert_called_once_with(chunk_size=4096)
        self.assertEqual(len(event.response_body), MAX_RESPONSE_BYTES)
        self.assertTrue(event.response_truncated)
        self.assertEqual(event.state, 'sent')

    def test_diagnostics_redact_outbound_token_and_reject_nul_bytes(self):
        from urllib.parse import quote
        _, event = self._win()
        token = 'token"with/slash'
        self.integration.write({
            'callback_token': token,
            'callback_url': 'https://example.com/result?token=%s' % quote(token, safe=''),
        })
        body = json.dumps({'echo': token}).encode() + b'\x00' + token.encode()
        with patch('odoo.addons.som_crm.models.crm_lead_callback.requests.Session') as http:
            self._session(http, body=body)
            self.Callback._cron_send_callbacks()
        self.assertNotIn(token, event.response_body)
        self.assertNotIn(json.dumps(token)[1:-1], event.response_body)
        self.assertNotIn(quote(token, safe=''), event.request_url)
        self.assertNotIn('\x00', event.response_body)
        self.assertIn('[REDACTED]', event.response_body)
        self.assertIn('[REDACTED]', event.request_url)
        self.assertEqual(event.state, 'sent')

    def test_truncated_body_does_not_expose_partial_token(self):
        from ..models.crm_lead_callback import MAX_RESPONSE_BYTES
        _, event = self._win()
        token = self.integration.callback_token
        prefix = b'x' * (MAX_RESPONSE_BYTES - 5)
        with patch('odoo.addons.som_crm.models.crm_lead_callback.requests.Session') as http:
            self._session(http, body=prefix + token.encode())
            self.Callback._cron_send_callbacks()
        self.assertTrue(event.response_truncated)
        self.assertEqual(event.response_body, prefix.decode() + '[REDACTED]')

    def test_response_encoding_and_empty_body_are_supported(self):
        _, event = self._win()
        text = 'Informació de depuració'
        with patch('odoo.addons.som_crm.models.crm_lead_callback.requests.Session') as http:
            session = self._session(http, status=503, body=text.encode('latin-1'))
            response = session.post.return_value.__enter__.return_value
            response.encoding = 'iso-8859-1'
            self.Callback._cron_send_callbacks()
        self.assertEqual(event.response_body, text)
        self._due(event)
        with patch('odoo.addons.som_crm.models.crm_lead_callback.requests.Session') as http:
            self._session(http, status=204)
            self.Callback._cron_send_callbacks()
        self.assertFalse(event.response_body)
        self.assertEqual(event.http_status, 204)
        self.assertFalse(event.response_read_error)

    def test_response_pretty_json_preserves_stored_response(self):
        _, event = self._win()
        for value in (
            {'result': {'accepted': True, 'message': 'Informació', 'items': [1, 2]}},
            [{'id': '0001'}, {'id': '0002'}], None, False, 0,
        ):
            with self.subTest(value=value):
                raw = json.dumps(value, ensure_ascii=False, separators=(',', ':'))
                event.response_body = raw
                self.assertEqual(
                    event.with_user(self.manager).response_body_pretty,
                    json.dumps(value, ensure_ascii=False, indent=2),
                )
                self.assertEqual(event.response_body, raw)

    def test_response_pretty_falls_back_to_original_text(self):
        _, event = self._win()
        for raw in (False, 'Service unavailable', '<html>Error</html>', '{"incomplete":',
                    '[' * 1100 + '0' + ']' * 1100):
            with self.subTest(raw=raw):
                event.response_body = raw
                self.assertEqual(event.response_body_pretty, raw)
                self.assertEqual(event.response_body, raw)

    def test_views_include_lead_column_and_pretty_response(self):
        tree = etree.fromstring(self.env.ref('som_crm.som_crm_lead_callback_view_tree').arch_db)
        form = etree.fromstring(self.env.ref('som_crm.som_crm_lead_callback_view_form').arch_db)
        self.assertTrue(tree.xpath('//tree/field[@name="lead_id"]'))
        pretty = form.xpath('//field[@name="response_body_pretty"]')
        self.assertTrue(pretty)
        self.assertIn('white-space: pre-wrap', pretty[0].getparent().get('style', ''))
        self.assertFalse(form.xpath('//field[@name="response_body"]'))

    def test_integration_button_counts_and_opens_only_related_callbacks(self):
        first, _ = self._receive()
        second, _ = self._receive(id_external_lead='other-opportunity')
        self.assertEqual(first.som_lead_callback_count, 0)
        (first | second).write({'stage_id': self.won_stage.id})
        first.action_archive()
        leads = (first | second).with_user(self.manager)
        self.assertEqual(leads.mapped('som_lead_callback_count'), [2, 1])
        action = leads[0].action_open_som_lead_callbacks()
        self.assertEqual(action['res_model'], 'som.crm.lead.callback')
        self.assertEqual(action['domain'], [('lead_id', '=', first.id)])
        self.assertEqual(self.Callback.search(action['domain']), self._events(first).sorted('id', reverse=True))
        self.assertNotIn(self._events(second), self.Callback.search(action['domain']))
        self._events(first)[:1].unlink()
        self.assertEqual(leads[0].som_lead_callback_count, 1)

    def test_integration_button_handles_zero_callbacks_and_unsaved_leads(self):
        lead, _ = self._receive()
        self.assertEqual(lead.som_lead_callback_count, 0)
        action = lead.action_open_som_lead_callbacks()
        self.assertFalse(self.Callback.search(action['domain']))
        draft = self.env['crm.lead'].new({'name': 'Unsaved opportunity'})
        self.assertEqual(draft.som_lead_callback_count, 0)

    def test_integration_button_label_and_visibility(self):
        form = etree.fromstring(self.env.ref('som_crm.som_crm_lead_view_form').arch_db)
        button = form.xpath('//button[@name="action_open_som_lead_callbacks"]')[0]
        self.assertEqual(ast.literal_eval(button.get('attrs')), {
            'invisible': [('som_lead_integration_id', '=', False)],
        })
        counter = button.xpath('field[@name="som_lead_callback_count"]')[0]
        self.assertEqual(counter.get('widget'), 'statinfo')
        self.assertEqual(counter.get('string'), 'Integracions')
