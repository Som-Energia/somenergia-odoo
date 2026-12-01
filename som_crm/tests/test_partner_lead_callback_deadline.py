# -*- coding: utf-8 -*-
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Event, Thread
from time import monotonic
from unittest.mock import patch

from odoo.tests.common import TransactionCase, tagged

from .test_partner_lead_api import CollaboratorIntakeFixture
from ..models.crm_lead_callback import MAX_RESPONSE_BYTES


@tagged('som_crm_partner_callback', 'som_crm_partner_callback_deadline')
class TestCallbackCallTimeout(CollaboratorIntakeFixture, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.integration.write({
            'callback_enabled': True, 'callback_url': 'https://collaborator.example.com/result',
            'callback_token': 'outbound-test-token',
        })
        cls.Callback = cls.env['som.crm.lead.callback']

    @contextmanager
    def _server(self):
        stop, received = Event(), []

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, *args):
                pass

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                received.append({'payload': payload, 'headers': self.headers, 'path': self.path})
                mode = payload['zoho_deal_id']
                fast = b'{"accepted": true}'
                try:
                    if mode == 'slow_headers' and stop.wait(1):
                        return
                    if mode == 'phased' and stop.wait(0.2):
                        return
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/json')
                    self.send_header('Connection', 'close')
                    if mode == 'chunk_header':
                        self.send_header('Transfer-Encoding', 'chunked')
                    else:
                        self.send_header('Content-Length', str(
                            MAX_RESPONSE_BYTES * 2 if mode in ('slow_body', 'over_limit') else len(fast)
                        ))
                    self.end_headers()
                    if mode == 'phased' and stop.wait(0.2):
                        return
                    if mode not in ('slow_body', 'over_limit', 'chunk_header'):
                        self.wfile.write(fast)
                        return
                    prefix = b'x' * (MAX_RESPONSE_BYTES + 32 if mode == 'over_limit' else 4096)
                    self.wfile.write(
                        b'1000\r\n' + prefix + b'\r\n' if mode == 'chunk_header' else prefix
                    )
                    self.wfile.flush()
                    # Finite fallback ensures broken timeout code cannot hang the suite.
                    for _ in range(50):
                        if stop.wait(0.02):
                            break
                        self.wfile.write(b'1' if mode == 'chunk_header' else b'x')
                        self.wfile.flush()
                except OSError:
                    pass  # Expected when the client times out and disconnects.

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        thread.start()
        try:
            original_post = type(self.Callback)._post_callback
            url = 'http://127.0.0.1:%s/callback' % server.server_port

            async def loopback_post(callback, configured_url, payload, token, values):
                return await original_post(callback, url, payload, token, values)

            # Keep production HTTPS validation intact; redirect only the test transport.
            with patch.object(type(self.Callback), '_post_callback', loopback_post):
                yield received
        finally:
            stop.set()
            server.shutdown()
            server.server_close()
            thread.join(timeout=1)
            self.assertFalse(thread.is_alive())

    def _callback(self, external_id):
        lead, _ = self._receive(id_external_lead=external_id)
        lead.action_archive()
        return self.Callback.search([('lead_id', '=', lead.id)])

    def test_slow_body_times_out_and_next_callback_runs(self):
        first, second = self._callback('slow_body'), self._callback('fast')
        with self._server(), patch(
                'odoo.addons.som_crm.models.crm_lead_callback.CALLBACK_TIMEOUT', 0.15):
            started = monotonic()
            self.Callback._cron_send_callbacks()
            elapsed = monotonic() - started
        self.assertLess(elapsed, 0.75)
        self.assertEqual(first.http_status, 200)
        self.assertEqual(first.response_read_error, 'timeout')
        self.assertEqual(first.last_error, 'timeout')
        self.assertEqual(first.state, 'pending')
        self.assertTrue(first.next_attempt)
        self.assertEqual(first.attempts, 1)
        self.assertEqual(second.state, 'sent')
        self.assertEqual(second.response_body, '{"accepted": true}')

    def test_one_timeout_covers_headers_chunks_and_complete_oversized_response(self):
        for mode in ('slow_headers', 'chunk_header', 'over_limit', 'phased'):
            with self.subTest(mode=mode):
                event = self._callback(mode)
                budget = 0.3 if mode == 'phased' else 0.15
                with self._server(), patch(
                        'odoo.addons.som_crm.models.crm_lead_callback.CALLBACK_TIMEOUT', budget):
                    started = monotonic()
                    self.Callback._cron_send_callbacks()
                    elapsed = monotonic() - started
                self.assertLess(elapsed, budget + 0.6)
                self.assertEqual(event.last_error, 'timeout')
                self.assertEqual(event.state, 'pending')
                self.assertEqual(event.http_status, 0 if mode == 'slow_headers' else 200)
                if mode == 'over_limit':
                    self.assertTrue(event.response_truncated)
                    self.assertEqual(len(event.response_body), MAX_RESPONSE_BYTES)

    def test_fast_response_and_wire_request_are_captured(self):
        event = self._callback('fast')
        with self._server() as received:
            self.Callback._cron_send_callbacks()
        self.assertEqual(event.state, 'sent')
        self.assertEqual(event.response_body, '{"accepted": true}')
        self.assertFalse(event.response_read_error)
        self.assertEqual(len(received), 1)
        request = received[0]
        self.assertEqual(request['path'], '/callback')
        self.assertEqual(request['payload'], event._payload())
        self.assertEqual(request['headers']['Authorization'], 'Bearer outbound-test-token')
        self.assertEqual(request['headers']['Idempotency-Key'], event.event_key)
        self.assertEqual(request['headers']['Content-Type'], 'application/json')
