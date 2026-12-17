from unittest.mock import patch

from psycopg2.errors import SerializationFailure

from odoo.exceptions import AccessError, ValidationError
from odoo.tests.common import TransactionCase, new_test_user
from odoo.tools import mute_logger


class TestErpContract(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.reader = new_test_user(
            cls.env, login="erp_contract_reader",
            groups="base.group_user,odoo_callinfo.group_erp_contract_user",
        )
        cls.other = new_test_user(cls.env, login="erp_contract_other", groups="base.group_user")
        cls.holder = cls.env["res.partner"].create({
            "name": "Original holder", "som_erp_id": 456710,
        })

    def reference(self, erp_id=456700):
        return self.env["som.erp.contract"]._get_or_create_reference(erp_id, "C456700", "Old address")

    def test_reference_is_unique_and_reused(self):
        contract = self.reference()
        self.assertEqual(contract, self.reference())
        self.assertEqual(self.env["som.erp.contract"].search_count([("erp_id", "=", 456700)]), 1)
        for erp_id in (0, -1, True, "5", None):
            with self.subTest(erp_id=erp_id), self.assertRaises(ValidationError):
                self.env["som.erp.contract"]._get_or_create_reference(erp_id, "Invalid")

    def test_competing_unique_creation_retries_whole_transaction(self):
        self.reference()
        contracts = self.env["som.erp.contract"]
        # Simulate another request winning after this request's initial lookup.
        with patch.object(type(contracts), "search", return_value=contracts.browse()):
            with mute_logger("odoo.sql_db"), self.assertRaises(SerializationFailure) as caught:
                contracts._get_or_create_reference(456700, "Same ERP identity")
        self.assertEqual(caught.exception.pgcode, "40001", "The request retry loop checks SQLSTATE")

    def test_refresh_posts_only_effective_changes_as_internal_note(self):
        contract = self.reference().with_user(self.reader).sudo()
        before = contract.message_ids
        contract._refresh_from_erp("C456700", "Old address", self.holder)
        note = contract.message_ids - before
        self.assertEqual(len(note), 1)
        self.assertEqual(note.subtype_id, self.env.ref("mail.mt_note"))
        self.assertIn("Updated from ERP", note.body)
        self.assertIn("Original holder", note.body)
        self.assertEqual(note.author_id, self.reader.partner_id)
        self.assertEqual(contract.erp_partner_id, self.holder.som_erp_id)
        before = contract.message_ids
        contract._refresh_from_erp("C456700", "Old address", self.holder)
        self.assertEqual(contract.message_ids, before)

    def test_refresh_escapes_erp_values_and_does_not_change_old_calls(self):
        contract = self.reference()
        contract._refresh_from_erp("C456700", "Old address", self.holder)
        call = self.env["crm.phonecall"].create({
            "name": "Historical", "partner_id": self.holder.id,
            "som_erp_contract_id": contract.id, "som_contract_name": "C456700",
            "som_contract_address": "Old address", "som_phone": "600123123",
        })
        successor = self.env["res.partner"].create({"name": "Successor", "som_erp_id": 456711})
        before = contract.message_ids
        contract._refresh_from_erp("C<script>alert(1)</script>", "<img src=x onerror=alert(1)>", successor)
        note = contract.message_ids - before
        self.assertNotIn("<script>", note.body)
        self.assertNotIn("<img", note.body)
        self.assertEqual(contract.partner_id, successor)
        self.assertEqual(contract.erp_partner_id, 456711)
        self.assertEqual(call.partner_id, self.holder)
        self.assertEqual((call.som_contract_name, call.som_contract_address, call.som_phone), (
            "C456700", "Old address", "600123123",
        ))

    def test_readers_can_read_and_note_but_not_mutate_reference_data(self):
        contract = self.reference().with_user(self.reader)
        self.assertEqual(contract.name, "C456700")
        contract.message_post(body="Internal handling note", subtype_xmlid="mail.mt_note")
        with self.assertRaises(AccessError):
            contract.write({"address": "Forged"})
        with self.assertRaises(AccessError):
            contract.copy({"erp_id": 456701})
        with self.assertRaises(AccessError):
            contract.unlink()
        with self.assertRaises(AccessError):
            contract.with_user(self.other).read(["name"])

    def test_backfill_is_idempotent_and_does_not_guess_legacy_number_or_holder(self):
        calls = self.env["crm.phonecall"]
        known = calls.create({
            "name": "Known ERP ID", "som_contract_erp_id": 456700,
            "som_contract_name": "C456700", "som_contract_address": "Old address",
            "partner_id": self.holder.id,
        })
        number_only = calls.create({"name": "Number only", "som_contract_name": "C456700"})
        archived = calls.create({
            "name": "Archived known ID", "active": False,
            "som_contract_erp_id": 456700, "som_contract_name": "C456700",
        })
        conflicting = calls.create({
            "name": "Other ERP ID", "som_contract_erp_id": 456701, "som_contract_name": "C456700",
        })
        calls._backfill_erp_contracts()
        self.assertEqual(known.som_erp_contract_id.erp_id, 456700)
        self.assertEqual(conflicting.som_erp_contract_id.erp_id, 456701)
        self.assertNotEqual(known.som_erp_contract_id, conflicting.som_erp_contract_id)
        self.assertFalse(number_only.som_erp_contract_id)
        self.assertEqual(archived.som_erp_contract_id, known.som_erp_contract_id)
        self.assertFalse(archived.active)
        self.assertFalse(known.som_erp_contract_id.partner_id, "ERP must resolve the current holder")
        self.assertEqual(known.partner_id, self.holder)
        contract = known.som_erp_contract_id
        calls._backfill_erp_contracts()
        self.assertEqual(known.som_erp_contract_id, contract)

    def test_call_navigation_counts_only_accessible_calls(self):
        contract = self.reference()
        calls = self.env["crm.phonecall"].create([
            {"name": name, "som_erp_contract_id": contract.id}
            for name in ("Visible", "Hidden")
        ])
        self.env["ir.rule"].create({
            "name": "Hide contract call", "model_id": self.env["ir.model"]._get_id("crm.phonecall"),
            "domain_force": "[('id', '!=', %s)]" % calls[1].id,
        })
        visible_contract = contract.with_user(self.reader)
        self.assertEqual(contract.phonecall_count, 2, "Administrator cache must not leak into reader counts")
        self.assertEqual(visible_contract.phonecall_count, 1)
        action = visible_contract.action_view_phonecalls()
        self.assertEqual(
            self.env["crm.phonecall"].with_user(self.reader).search(action["domain"]), calls[0],
        )
        with self.assertRaises(AccessError):
            contract.with_user(self.other).action_view_phonecalls()

    def test_partner_contract_navigation_uses_current_holder(self):
        contract = self.reference()
        contract._refresh_from_erp("C456700", "Old address", self.holder)
        action = self.holder.with_user(self.reader).action_view_erp_contracts()
        found = self.env["som.erp.contract"].with_user(self.reader).search(action["domain"])
        self.assertIn(contract, found)
        self.assertIn(contract, self.holder.som_erp_contract_ids)
