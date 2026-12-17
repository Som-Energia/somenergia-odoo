from unittest.mock import MagicMock, patch

from odoo.exceptions import ValidationError
from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestLookupMail(TransactionCase):
    def setUp(self):
        super().setUp()
        self.service = self.env["helpdesk.contract.lookup.service"]
        self.addresses = MagicMock()
        self.addresses.search.return_value = [101]
        self.addresses.read.return_value = [{
            "id": 101, "email": "lookup-mail@example.com", "partner_id": [987654600, "ERP sender"],
        }]
        self.erp_partners = MagicMock()
        self.erp_partners.search.side_effect = AssertionError("Computed www_email cannot be searched")
        self.erp_partners.read.return_value = [{
            "id": 987654600, "name": "ERP sender", "vat": False,
            "www_email": "lookup-mail@example.com", "www_phone": False, "www_mobile": "600000001",
        }]
        self.client = MagicMock()
        self.client.model.side_effect = {
            "res.partner": self.erp_partners, "res.partner.address": self.addresses,
        }.__getitem__
        self.get_client = patch.object(type(self.service), "_get_erp_client", return_value=self.client)
        self.get_client_mock = self.get_client.start()
        self.addCleanup(self.get_client.stop)
        self.mail_index = 0

    def receive(
        self, sender="ERP sender <lookup-mail@example.com>", references="",
        custom_values=None, in_reply_to="",
    ):
        self.mail_index += 1
        message = (
            "From: %s\nTo: lookup-helpdesk@example.com\n"
            "Subject: Lookup inbound mail\nMessage-ID: <lookup-mail-%s@example.com>\n"
            "References: %s\nIn-Reply-To: %s\n"
            "MIME-Version: 1.0\nContent-Type: text/plain; charset=utf-8\n\n"
            "Incoming help request."
        ) % (sender, self.mail_index, references, in_reply_to)
        ticket_id = self.env["mail.thread"].message_process(
            "helpdesk.ticket", message, custom_values=custom_values,
        )
        return self.env["helpdesk.ticket"].browse(ticket_id)

    def test_new_email_imports_partner_and_sets_message_author(self):
        language = self.env["res.lang"].search([("active", "=", True)], limit=1)
        self.erp_partners.read.return_value[0]["lang"] = language.code
        ticket = self.receive(sender="ERP sender <LOOKUP-MAIL@example.com>")
        partner = ticket.partner_id
        self.assertEqual(partner.som_erp_id, 987654600)
        self.assertEqual(partner.name, "ERP sender")
        self.assertEqual(partner.email, "lookup-mail@example.com")
        self.assertEqual(partner.phone, "600000001")
        self.assertEqual(partner.lang, language.code)
        message = ticket.message_ids.filtered(lambda m: m.message_id == "<lookup-mail-1@example.com>")
        self.assertEqual(message.author_id, partner)
        self.addresses.search.assert_called_once_with(
            [("email", "=ilike", "lookup-mail@example.com")], context={"active_test": False},
        )
        self.addresses.read.assert_called_once_with(
            [101], fields=["email", "partner_id"], context={"active_test": False},
        )
        self.erp_partners.read.assert_called_once_with(
            [987654600], fields=["name", "vat", "www_email", "www_phone", "www_mobile", "lang"],
            context={"active_test": False},
        )
        self.erp_partners.search.assert_not_called()

    def test_existing_odoo_sender_never_queries_erp(self):
        partner = self.env["res.partner"].create({
            "name": "Local sender", "email": "lookup-mail@example.com",
        })
        ticket = self.receive()
        self.assertEqual(ticket.partner_id, partner)
        self.get_client_mock.assert_not_called()
        self.assertFalse(partner.som_erp_id)

    def test_new_messages_reuse_contact_and_prefer_phone(self):
        self.erp_partners.read.return_value[0]["www_phone"] = "900000001"
        ticket = self.receive()
        second = self.receive()
        self.assertEqual(second.partner_id, ticket.partner_id)
        self.assertEqual(ticket.partner_id.email, "lookup-mail@example.com")
        self.assertEqual(ticket.partner_id.phone, "900000001")
        self.assertIn("lookup-mail@example.com", ticket.partner_email)
        self.assertEqual(self.env["res.partner"].search_count([
            ("som_erp_id", "=", 987654600),
        ]), 1)

    def test_explicit_contact_is_preserved(self):
        partner = self.env["res.partner"].create({"name": "Explicit ticket contact"})
        ticket = self.receive(custom_values={"partner_id": partner.id})
        self.assertEqual(ticket.partner_id, partner)
        self.get_client_mock.assert_not_called()

    def test_existing_erp_contact_is_reused_without_updates(self):
        partner = self.env["res.partner"].create({
            "name": "Local ERP contact", "som_erp_id": 987654600,
            "email": "different@example.com", "phone": "900000002",
        })
        ticket = self.receive()
        self.assertEqual(ticket.partner_id, partner)
        self.assertEqual(partner.name, "Local ERP contact")
        self.assertEqual(partner.email, "different@example.com")
        self.assertEqual(partner.phone, "900000002")

    def test_archived_erp_contact_is_not_duplicated(self):
        partner = self.env["res.partner"].create({
            "name": "Archived ERP contact", "som_erp_id": 987654600, "active": False,
        })
        self.assertEqual(self.receive().partner_id, partner)
        self.assertFalse(partner.active)

    def test_no_erp_match_leaves_ticket_unlinked(self):
        self.addresses.search.return_value = []
        self.assertFalse(self.receive().partner_id)
        self.client.model.assert_called_once_with("res.partner.address")
        self.addresses.read.assert_not_called()
        self.erp_partners.read.assert_not_called()

    def test_multiple_erp_partners_are_not_assigned(self):
        self.addresses.read.return_value.append({
            "id": 102, "email": "lookup-mail@example.com", "partner_id": [987654601, "Other"],
        })
        self.erp_partners.read.return_value.append({
            "id": 987654601, "name": "Other", "www_email": "lookup-mail@example.com",
        })
        self.assertFalse(self.receive().partner_id)
        self.assertEqual(self.erp_partners.read.call_args.args[0], [987654600, 987654601])
        self.assertFalse(self.env["res.partner"].search([("som_erp_id", "=", 987654600)]))

    def test_only_one_candidate_www_email_matches(self):
        self.addresses.read.return_value.append({
            "id": 102, "email": "lookup-mail@example.com", "partner_id": [987654601, "Other"],
        })
        self.erp_partners.read.return_value.append({
            "id": 987654601, "name": "Other", "www_email": "different-primary@example.com",
        })
        self.assertEqual(self.receive().partner_id.som_erp_id, 987654600)
        self.assertEqual(self.erp_partners.read.call_args.args[0], [987654600, 987654601])

    def test_duplicate_address_partners_are_read_once(self):
        self.addresses.read.return_value.append(dict(self.addresses.read.return_value[0], id=102))
        self.assertEqual(self.receive().partner_id.som_erp_id, 987654600)
        self.assertEqual(self.erp_partners.read.call_args.args[0], [987654600])

    def test_secondary_address_only_is_not_assigned(self):
        self.erp_partners.read.return_value[0]["www_email"] = "primary@example.com"
        self.assertFalse(self.receive().partner_id)
        self.assertFalse(self.env["res.partner"].search([("som_erp_id", "=", 987654600)]))

    def test_www_email_comparison_is_case_insensitive(self):
        self.erp_partners.read.return_value[0]["www_email"] = "LOOKUP-MAIL@example.com"
        self.assertEqual(self.receive().partner_id.som_erp_id, 987654600)

    def test_address_without_partner_is_ignored(self):
        self.addresses.read.return_value[0]["partner_id"] = False
        self.assertFalse(self.receive().partner_id)
        self.erp_partners.read.assert_not_called()

    def test_partial_address_match_is_not_a_candidate(self):
        self.addresses.read.return_value[0]["email"] = "other-lookup-mail@example.com"
        self.assertFalse(self.receive().partner_id)
        self.erp_partners.read.assert_not_called()

    def test_missing_erp_www_email_is_not_assigned(self):
        self.erp_partners.read.return_value[0]["www_email"] = False
        self.assertFalse(self.receive().partner_id)

    def test_partial_email_matches_are_rejected(self):
        self.erp_partners.read.return_value[0]["www_email"] = "other-lookup-mail@example.com"
        self.assertFalse(self.receive().partner_id)
        self.erp_partners.read.assert_called_once()

    def test_email_pattern_characters_are_escaped(self):
        self.addresses.search.return_value = []
        self.service._partner_from_sender_email("lookup_mail%test@example.com")
        self.addresses.search.assert_called_once_with(
            [("email", "=ilike", "lookup\\_mail\\%test@example.com")], context={"active_test": False},
        )

    def test_invalid_sender_does_not_query_erp(self):
        self.assertFalse(self.service._partner_from_sender_email("not-an-email"))
        ticket = self.env["helpdesk.ticket"].message_new({
            "subject": "Missing sender", "body": "<p>Body</p>", "from": "",
        })
        self.assertFalse(ticket.partner_id)
        self.get_client_mock.assert_not_called()

    def test_erp_failure_does_not_block_ticket_creation(self):
        self.get_client_mock.side_effect = OSError("ERP unavailable")
        with self.assertLogs(
            "odoo.addons.helpdesk_contract_lookup.models.helpdesk_ticket", level="WARNING"
        ):
            ticket = self.receive()
        self.assertTrue(ticket.exists())
        self.assertFalse(ticket.partner_id)
        self.assertTrue(ticket.message_ids.filtered(
            lambda m: m.message_id == "<lookup-mail-1@example.com>"
        ))

    def test_failed_contact_import_is_rolled_back(self):
        original = type(self.service)._get_or_create_odoo_partner

        def failing_import(service, *args, **kwargs):
            original(service, *args, **kwargs)
            raise ValidationError("Import failed after creating contact")

        with patch.object(type(self.service), "_get_or_create_odoo_partner", failing_import):
            with self.assertLogs(
                "odoo.addons.helpdesk_contract_lookup.models.helpdesk_ticket", level="WARNING"
            ):
                ticket = self.receive()
        self.assertTrue(ticket.exists())
        self.assertFalse(ticket.partner_id)
        self.assertFalse(self.env["res.partner"].search([("som_erp_id", "=", 987654600)]))

    def test_reply_from_other_sender_keeps_thread_and_contact_without_erp(self):
        ticket = self.receive()
        partner = ticket.partner_id
        self.get_client_mock.reset_mock()
        count = self.env["helpdesk.ticket"].search_count([])
        for header in ("references", "in_reply_to"):
            with self.subTest(header=header):
                reply = self.receive(
                    sender="Other sender <other-lookup-mail@example.com>",
                    **{header: "<lookup-mail-1@example.com>"},
                )
                self.assertEqual(reply, ticket)
                self.assertEqual(reply.partner_id, partner)
                self.assertTrue(ticket.message_ids.filtered(
                    lambda m: m.message_id == "<lookup-mail-%s@example.com>" % self.mail_index
                ))
        self.assertEqual(self.env["helpdesk.ticket"].search_count([]), count)
        self.get_client_mock.assert_not_called()

    def test_reply_does_not_assign_a_previously_unlinked_ticket(self):
        self.addresses.search.return_value = []
        ticket = self.receive()
        self.assertFalse(ticket.partner_id)
        self.addresses.search.return_value = [101]
        self.get_client_mock.reset_mock()
        reply = self.receive(references="<lookup-mail-1@example.com>")
        self.assertEqual(reply, ticket)
        self.assertFalse(reply.partner_id)
        self.get_client_mock.assert_not_called()
