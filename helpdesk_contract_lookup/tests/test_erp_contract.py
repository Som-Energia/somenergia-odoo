from unittest.mock import MagicMock, patch

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import Form, TransactionCase, new_test_user


class TestLookupErpContract(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.agent = new_test_user(
            cls.env, login="lookup_contract_agent",
            groups="base.group_user,helpdesk_mgmt.group_helpdesk_user",
        )
        cls.other = new_test_user(cls.env, login="lookup_contract_other", groups="base.group_user")

    def setUp(self):
        super().setUp()
        self.service = self.env["helpdesk.contract.lookup.service"].with_user(self.agent)
        self.client = MagicMock()
        self.erp = {name: MagicMock() for name in (
            "giscedata.polissa", "res.partner", "giscedata.cups.ps",
        )}
        self.client.model.side_effect = self.erp.__getitem__
        self.erp["giscedata.polissa"].read.return_value = [{
            "id": 456700, "name": "C456700", "titular": [456710, "Holder"], "cups": [456720, "ES123"],
        }]
        self.erp["res.partner"].read.return_value = [{
            "id": 456710, "name": "Holder", "vat": False,
            "www_email": "holder@example.com", "www_phone": False, "www_mobile": "600123123",
        }]
        self.erp["giscedata.cups.ps"].read.return_value = [{
            "id": 456720, "direccio": "Old address", "id_municipi": [1, "Girona"],
        }]
        self.patch(type(self.service), "_get_erp_client", lambda service: self.client)

    def test_prepare_contract_reuses_local_identity_and_archived_holder(self):
        holder = self.env["res.partner"].create({
            "name": "Original local name", "som_erp_id": 456710,
            "active": False, "email": "original@example.com",
        })
        partner, contract, data = self.service._prepare_local_contract(456700)
        again_partner, again_contract, _data = self.service._prepare_local_contract(456700)
        self.assertEqual(partner, holder)
        self.assertEqual(again_partner, holder)
        self.assertEqual(again_contract, contract)
        self.assertEqual((contract.erp_id, contract.name, contract.address), (
            456700, "C456700", "Old address, Girona",
        ))
        self.assertEqual(contract.partner_id, holder)
        self.assertEqual(contract.erp_partner_id, 456710)
        self.assertFalse(holder.active)
        self.assertEqual((holder.name, holder.email), ("Original local name", "original@example.com"))

    def test_refresh_holder_preserves_ticket_and_call_history(self):
        holder, contract, data = self.service._prepare_local_contract(456700)
        ticket = self.env["helpdesk.ticket"].with_user(self.agent).create({
            "name": "Historical", "description": "<p>Original holder</p>",
            "som_erp_contract_id": contract.id,
        })
        call = self.env["crm.phonecall"].create({
            "name": "Historical", "partner_id": holder.id, "som_erp_contract_id": contract.id,
            **data["contract_values"],
        })
        self.erp["giscedata.polissa"].read.return_value[0].update({
            "name": "C456700-new", "titular": [456711, "New holder"],
        })
        self.erp["res.partner"].read.return_value[0].update({"id": 456711, "name": "New holder"})
        self.erp["giscedata.cups.ps"].read.return_value[0]["direccio"] = "New address"
        previous_notes = contract.message_ids
        new_holder, refreshed, _data = self.service._prepare_local_contract(456700)
        self.assertEqual(contract, refreshed)
        self.assertEqual(contract.partner_id, new_holder)
        self.assertNotEqual(holder, new_holder)
        self.assertEqual(contract.address, "New address, Girona")
        notes = contract.message_ids - previous_notes
        self.assertEqual(len(notes), 1)
        for value in ("Old address", "New address", "Holder", "New holder"):
            self.assertIn(value, notes.body)
        self.assertEqual(ticket.partner_id, holder)
        ticket.write({"name": "Edited historical ticket"})
        self.assertEqual(ticket.partner_id, holder)
        ticket.write({
            "name": "Resent historical assignment", "som_erp_contract_id": contract.id,
            "partner_id": holder.id,
        })
        self.assertEqual(ticket.partner_id, holder)
        ticket.write({"som_erp_contract_id": contract.id})
        self.assertEqual(ticket.partner_id, holder)
        self.assertEqual(call.partner_id, holder)
        self.assertEqual(call.som_contract_address, "Old address, Girona")

    def test_failed_or_incomplete_erp_read_preserves_contract_and_notes(self):
        holder, contract, _data = self.service._prepare_local_contract(456700)
        original = (contract.name, contract.address, contract.partner_id, contract.message_ids)
        self.erp["giscedata.cups.ps"].read.return_value = []
        with self.assertRaises(ValidationError):
            self.service._prepare_local_contract(456700)
        self.assertEqual(
            (contract.name, contract.address, contract.partner_id, contract.message_ids), original,
        )
        with patch.object(type(self.service), "_get_erp_client", side_effect=UserError("Offline")):
            with self.assertRaises(UserError):
                self.service._prepare_local_contract(456700)
        self.assertEqual(
            (contract.name, contract.address, contract.partner_id, contract.message_ids), original,
        )

    def test_ticket_creation_and_contract_changes_enforce_holder_server_side(self):
        holder, contract, _data = self.service._prepare_local_contract(456700)
        other = self.env["res.partner"].create({"name": "Not the holder"})
        tickets = self.env["helpdesk.ticket"].with_user(self.agent)
        values = {"name": "New ticket", "description": "<p>Test</p>", "som_erp_contract_id": contract.id}
        with self.assertRaises(ValidationError):
            tickets.create(dict(values, partner_id=other.id))
        ticket = tickets.with_context(default_som_erp_contract_id=contract.id).create({
            "name": "Context defaults", "description": "<p>Test</p>",
        })
        self.assertEqual(ticket.partner_id, holder)
        self.assertEqual(ticket.som_erp_contract_id, contract)
        with self.assertRaises(ValidationError):
            ticket.write({"partner_id": other.id})
        unrelated = tickets.create({"name": "Unrelated", "description": "<p>Test</p>", "partner_id": other.id})
        with self.assertRaises(ValidationError):
            unrelated.write({"som_erp_contract_id": contract.id, "partner_id": other.id})
        unrelated.write({"som_erp_contract_id": contract.id})
        self.assertEqual(unrelated.partner_id, holder)

    def test_ticket_form_clears_only_incompatible_contracts(self):
        holder, contract, _data = self.service._prepare_local_contract(456700)
        other = self.env["res.partner"].create({"name": "Other contact"})
        form = Form(self.env["helpdesk.ticket"].with_user(self.agent))
        form.name = "Draft ticket"
        form.description = "<p>Test</p>"
        form.partner_id = other
        form.som_erp_contract_id = contract
        self.assertEqual(form.partner_id, holder)
        form.partner_id = holder
        self.assertEqual(form.som_erp_contract_id, contract)
        ticket = form.save()
        with Form(ticket) as edit:
            edit.partner_id = other
            self.assertFalse(edit.som_erp_contract_id)
        self.assertEqual(ticket.partner_id, other)
        self.assertFalse(ticket.som_erp_contract_id)

    def test_ticket_counts_and_navigation_obey_rules(self):
        holder, contract, _data = self.service._prepare_local_contract(456700)
        tickets = self.env["helpdesk.ticket"].create([
            {"name": name, "description": "<p>Test</p>", "som_erp_contract_id": contract.id}
            for name in ("Visible", "Hidden")
        ])
        self.env["ir.rule"].create({
            "name": "Hide contract ticket", "model_id": self.env["ir.model"]._get_id("helpdesk.ticket"),
            "domain_force": "[('id', '!=', %s)]" % tickets[1].id,
        })
        visible_contract = contract.with_user(self.agent).sudo(False)
        self.assertEqual(contract.ticket_count, 2, "Administrator cache must not leak into agent counts")
        self.assertEqual(visible_contract.ticket_count, 1)
        action = visible_contract.action_view_tickets()
        self.assertEqual(
            self.env["helpdesk.ticket"].with_user(self.agent).search(action["domain"]), tickets[0],
        )
        with self.assertRaises(AccessError):
            contract.with_user(self.other).sudo(False).action_view_tickets()

    def test_person_preparation_reads_authoritative_erp_details(self):
        partner = self.service._prepare_ticket_contact(456710)
        self.assertEqual((partner.name, partner.som_erp_id, partner.phone), ("Holder", 456710, "600123123"))
        self.assertFalse(self.env["som.erp.contract"].search([("erp_id", "=", 456700)]))
        for value in (None, False, True, 0, -1, "456710"):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                self.service._prepare_ticket_contact(value)
        with self.assertRaises(AccessError):
            self.service.with_user(self.other)._prepare_ticket_contact(456710)
        self.erp["res.partner"].read.return_value = []
        with self.assertRaises(ValidationError):
            self.service._prepare_ticket_contact(456710)

    def test_new_contact_language_and_existing_contact_preservation(self):
        language = self.env["res.lang"].search([("active", "=", True)], limit=1)
        self.assertTrue(language)
        self.erp["res.partner"].read.return_value[0]["lang"] = language.code
        partner = self.service._prepare_ticket_contact(456710)
        self.assertEqual(partner.lang, language.code)
        partner.write({"active": False, "lang": False})
        again = self.service._prepare_ticket_contact(456710)
        self.assertEqual(again, partner)
        self.assertFalse(again.lang)
        self.assertFalse(again.active)

    def test_contract_holder_language(self):
        language = self.env["res.lang"].search([("active", "=", True)], limit=1)
        self.erp["res.partner"].read.return_value[0]["lang"] = language.code
        partner, _contract, _data = self.service._prepare_local_contract(456700)
        self.assertEqual(partner.lang, language.code)

    def test_unavailable_or_missing_language_uses_default(self):
        for index, code in enumerate(("invalid_language_code", False)):
            with self.subTest(code=code):
                partner_id = 456800 + index
                expected = self.env["res.partner"].sudo().default_get(["lang"]).get("lang") or False
                partner = self.service._get_or_create_odoo_partner(
                    partner_id, "New contact", False, partner_lang=code,
                )
                self.assertEqual(partner.lang or False, expected)

    def test_native_ticket_form_prepares_defaults_without_creating_until_save(self):
        holder, contract, _data = self.service._prepare_local_contract(456700)
        tickets = self.env["helpdesk.ticket"].with_user(self.agent).with_context(
            default_partner_id=holder.id, default_som_erp_contract_id=contract.id,
            default_contract_id=False,
        )
        before = tickets.search_count([])
        form = Form(tickets, view="helpdesk_mgmt.ticket_view_form")
        self.assertEqual(form.partner_id, holder)
        self.assertEqual(form.som_erp_contract_id, contract)
        self.assertEqual(tickets.search_count([]), before, "Opening or discarding a form creates no ticket")
        form.name = "Saved from lookup"
        form.description = "<p>Form boundary test</p>"
        ticket = form.save()
        self.assertEqual(tickets.search_count([]), before + 1)
        self.assertEqual(ticket.partner_id, holder)
        self.assertEqual(ticket.som_erp_contract_id, contract)

    def test_contract_counts_invalidate_on_related_record_changes(self):
        holder, contract, _data = self.service._prepare_local_contract(456700)
        contract = contract.with_user(self.agent).sudo(False)
        self.assertEqual(contract.ticket_count, 0)
        ticket = self.env["helpdesk.ticket"].create({
            "name": "Count", "description": "<p>Test</p>", "som_erp_contract_id": contract.id,
        })
        self.assertEqual(contract.ticket_count, 1)
        ticket.active = False
        self.assertEqual(contract.ticket_count, 0)
        self.assertEqual(
            contract.with_context(active_test=False).ticket_count, 0,
            "Archived holder contexts must not change the smart-button scope",
        )
