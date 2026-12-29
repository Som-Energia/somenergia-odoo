import json
from unittest.mock import MagicMock, patch

from odoo.exceptions import ValidationError
from odoo.tests.common import HttpCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestLookupHttp(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.agent = new_test_user(
            cls.env, login="lookup_test_agent", password="lookup_test_agent",
            groups="base.group_user,helpdesk_mgmt.group_helpdesk_user", tz="UTC",
        )
        cls.other = new_test_user(
            cls.env, login="lookup_test_other", password="lookup_test_other", groups="base.group_user",
        )
        cls.partner = cls.env["res.partner"].create({"name": "Lookup partner", "som_erp_id": 987654321})
        cls.call = cls.env["crm.phonecall"].create({"name": "Lookup call", "user_id": cls.agent.id})

    def _json_rpc(self, path, params):
        response = self.url_open(
            path,
            data=json.dumps({"jsonrpc": "2.0", "method": "call", "params": params, "id": 1}),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(response.status_code, 200)
        return response.json()

    def rpc(self, endpoint, **params):
        return self._json_rpc("/helpdesk_contract_lookup/" + endpoint, params)

    def model_rpc(self, method, **kwargs):
        model = "helpdesk.contract.lookup.service"
        api = getattr(getattr(type(self.env[model]), method), "_api", None)
        return self._json_rpc("/web/dataset/call_kw", {
            "model": model,
            "method": method,
            "args": [] if api == "model" else [[]],
            "kwargs": kwargs,
        })

    def login_agent(self):
        self.authenticate(self.agent.login, self.agent.login)

    def test_model_rpc_rejects_non_helpdesk_user(self):
        self.authenticate(self.other.login, self.other.login)
        self.assertFalse(self.other.has_group("helpdesk_mgmt.group_helpdesk_user"))
        service = type(self.env["helpdesk.contract.lookup.service"])
        client = MagicMock()
        client.model.return_value.search.return_value = []
        with patch.object(service, "_get_erp_client", return_value=client) as connect:
            for method, params in (
                ("search", {"field": "name", "value": "Example"}),
                ("contract_details", {"contract_numbers": ["C005"]}),
                ("contract_details", {"contract_numbers": []}),
            ):
                with self.subTest(method=method, params=params):
                    result = self.model_rpc(method, **params)
                    self.assertIn("error", result)
                    self.assertEqual(result["error"]["data"]["name"], "odoo.exceptions.AccessError")
            connect.assert_not_called()

    def test_model_rpc_allows_helpdesk_user(self):
        self.login_agent()
        service = type(self.env["helpdesk.contract.lookup.service"])
        client = MagicMock()
        client.model.return_value.search.return_value = []
        with patch.object(service, "_get_erp_client", return_value=client) as connect:
            empty = self.model_rpc("contract_details", contract_numbers=[])
            self.assertEqual(empty["result"], {"status": "ok", "contracts": {}})
            connect.assert_not_called()
            details = self.model_rpc("contract_details", contract_numbers=["C005"])
            self.assertEqual(details["result"], {"status": "no_info", "contracts": {}})
            connect.assert_called_once_with()

    def test_all_routes_reject_non_helpdesk_user(self):
        self.authenticate(self.other.login, self.other.login)
        for endpoint in (
            "search", "contract_details", "phonecall_form_view_id", "link_partner_to_call",
            "open_partner_in_odoo", "register_incoming_call", "partner_phonecalls", "partner_tickets",
            "partner_ticket_counts", "prepare_ticket",
        ):
            with self.subTest(endpoint=endpoint):
                result = self.rpc(endpoint)
                self.assertEqual(result["error"]["data"]["name"], "odoo.exceptions.AccessError")

    def test_search_requires_authentication(self):
        result = self.rpc("search", field="name", value="Example")
        self.assertIn("error", result)
        self.assertNotIn("result", result)

    def test_search_and_contract_details_delegate_to_service(self):
        self.login_agent()
        service = type(self.env["helpdesk.contract.lookup.service"])
        for endpoint, params, expected in (
            ("search", {"field": "name", "value": "Example", "limit": 5}, {"status": "no_info", "partners": []}),
            ("contract_details", {"contract_numbers": ["C005"]}, {"status": "ok", "contracts": {}}),
        ):
            with self.subTest(endpoint=endpoint), patch.object(service, endpoint, return_value=expected) as method:
                self.assertEqual(self.rpc(endpoint, **params)["result"], expected)
                method.assert_called_once_with(**params)
        with patch.object(service, "search", side_effect=ValidationError("Invalid field")):
            result = self.rpc("search", field="unknown", value="x")
            self.assertEqual(result["error"]["data"]["name"], "odoo.exceptions.ValidationError")

    def test_search_uses_configured_limit_unless_explicitly_overridden(self):
        self.login_agent()
        self.env["ir.config_parameter"].sudo().set_param("helpdesk_contract_lookup.search_limit", "7")
        service = type(self.env["helpdesk.contract.lookup.service"])
        client = MagicMock()
        client.model.return_value.search.return_value = []
        with patch.object(service, "_get_erp_client", return_value=client):
            for params, expected in (({}, 7), ({"limit": 3}, 3)):
                with self.subTest(params=params):
                    result = self.rpc("search", field="name", value="Example", **params)["result"]
                    self.assertEqual(result["limit"], expected)
                    client.model.return_value.search.assert_called_with(
                        [("name", "ilike", "Example")], limit=expected,
                    )

    def test_link_call_reuses_partner_and_updates_contract(self):
        self.login_agent()
        result = self.rpc(
            "link_partner_to_call", phonecall_id=self.call.id, partner_id=self.partner.som_erp_id,
            partner_name=self.partner.name, partner_vat=False, contract_name="C005",
        )
        self.assertEqual(result["result"], {"status": "ok"})
        self.call.invalidate_recordset()
        self.assertEqual(self.call.partner_id, self.partner)
        self.assertEqual(self.call.som_caller_erp_id, self.partner.som_erp_id)
        self.assertEqual(self.call.som_contract_name, "C005")
        self.assertEqual(self.call.som_caller_name, self.partner.name)

    def contract_erp_client(self):
        client = MagicMock()
        models = {name: MagicMock() for name in (
            "giscedata.polissa", "res.partner", "giscedata.cups.ps",
        )}
        client.model.side_effect = models.__getitem__
        models["giscedata.polissa"].read.return_value = [{
            "id": 5, "name": "C005", "titular": [987654322, "Contract holder"], "cups": [8, "ES123"],
        }]
        models["res.partner"].read.return_value = [{
            "id": 987654322, "name": "Contract holder", "vat": False,
            "www_email": "holder@example.com", "www_phone": False, "www_mobile": "600000001",
        }]
        models["giscedata.cups.ps"].read.return_value = [{
            "id": 8, "direccio": "Supply Street", "id_municipi": [1, "Girona"],
        }]
        return client

    def test_contract_link_and_registration_use_erp_holder_not_card_partner(self):
        self.login_agent()
        self.call.write({"som_phone": "900000009", "partner_phone": "900000009"})
        service = type(self.env["helpdesk.contract.lookup.service"])
        with patch.object(service, "_get_erp_client", return_value=self.contract_erp_client()):
            linked = self.rpc(
                "link_partner_to_call", phonecall_id=self.call.id, contract_id=5,
                partner_id=self.partner.som_erp_id, partner_name="Incorrect card",
                partner_email="card@example.com", contract_name="Incorrect number",
            )["result"]
            registered = self.rpc(
                "register_incoming_call", contract_id=5, partner_id=self.partner.som_erp_id,
                partner_name="Incorrect card", partner_phone="900000009",
            )["result"]
        self.assertEqual(linked["partner_id"], 987654322)
        self.assertEqual(registered["partner_id"], 987654322)
        holder = self.env["res.partner"].search([("som_erp_id", "=", 987654322)])
        self.assertEqual(len(holder), 1)
        self.assertEqual((holder.name, holder.email, holder.phone), (
            "Contract holder", "holder@example.com", "600000001",
        ))
        self.call.invalidate_recordset()
        for call in self.call | self.env["crm.phonecall"].browse(registered["phonecall_id"]):
            self.assertEqual(call.partner_id, holder)
            self.assertEqual(call.som_caller_erp_id, 987654322)
            self.assertEqual(call.som_caller_name, "Contract holder")
            self.assertEqual((call.som_contract_erp_id, call.som_contract_name, call.som_contract_address), (
                5, "C005", "Supply Street, Girona",
            ))
            self.assertEqual((call.som_phone, call.partner_phone), ("900000009", "900000009"))
            self.assertEqual(call.som_erp_contract_id.erp_id, 5)
            self.assertEqual(call.som_erp_contract_id.partner_id, holder)
        self.assertEqual(self.env["som.erp.contract"].search_count([("erp_id", "=", 5)]), 1)

    def test_contract_link_reuses_archived_holder_without_updating_contact(self):
        holder = self.env["res.partner"].create({
            "name": "Original holder", "som_erp_id": 987654322,
            "email": "original@example.com", "active": False,
        })
        self.login_agent()
        service = type(self.env["helpdesk.contract.lookup.service"])
        with patch.object(service, "_get_erp_client", return_value=self.contract_erp_client()):
            result = self.rpc("link_partner_to_call", phonecall_id=self.call.id, contract_id=5)
        self.assertEqual(result["result"]["status"], "ok")
        self.call.invalidate_recordset()
        self.assertEqual(self.call.partner_id, holder)
        self.assertFalse(holder.active)
        self.assertEqual((holder.name, holder.email), ("Original holder", "original@example.com"))

    def test_partner_only_link_clears_all_previous_contract_fields(self):
        contract = self.env["som.erp.contract"]._get_or_create_reference(5, "C005", "Old supply address")
        self.call.write({
            "som_contract_erp_id": 5, "som_contract_name": "C005",
            "som_contract_address": "Old supply address",
            "som_erp_contract_id": contract.id,
        })
        self.login_agent()
        result = self.rpc(
            "link_partner_to_call", phonecall_id=self.call.id, partner_id=self.partner.som_erp_id,
        )
        self.assertEqual(result["result"]["status"], "ok")
        self.call.invalidate_recordset()
        self.assertFalse(self.call.som_contract_erp_id)
        self.assertFalse(self.call.som_contract_name)
        self.assertFalse(self.call.som_contract_address)
        self.assertFalse(self.call.som_erp_contract_id)

    def test_prepare_contract_ticket_creates_defaults_not_ticket_and_reuses_call_contract(self):
        self.login_agent()
        service = type(self.env["helpdesk.contract.lookup.service"])
        before = self.env["helpdesk.ticket"].search_count([])
        with patch.object(service, "_get_erp_client", return_value=self.contract_erp_client()):
            prepared = self.rpc(
                "prepare_ticket", partner_id=self.partner.som_erp_id, contract_id=5,
            )["result"]
            linked = self.rpc("link_partner_to_call", phonecall_id=self.call.id, contract_id=5)
            self.assertEqual(linked["result"]["status"], "ok")
        self.call.invalidate_recordset()
        self.assertEqual(prepared["odoo_contract_id"], self.call.som_erp_contract_id.id)
        self.assertEqual(prepared["odoo_partner_id"], self.call.partner_id.id)
        self.assertEqual(prepared["partner_id"], 987654322)
        self.assertEqual(self.env["helpdesk.ticket"].search_count([]), before)
        # A normal save, not the preparation route, creates the ticket.
        ticket = self.env["helpdesk.ticket"].with_user(self.agent).create({
            "name": "From lookup", "description": "<p>Saved by agent</p>",
            "partner_id": prepared["odoo_partner_id"], "som_erp_contract_id": prepared["odoo_contract_id"],
        })
        self.assertEqual(ticket.som_erp_contract_id, self.call.som_erp_contract_id)

    def test_prepare_person_ticket_creates_contact_without_contract(self):
        self.login_agent()
        service = type(self.env["helpdesk.contract.lookup.service"])
        before = self.env["helpdesk.ticket"].search_count([])
        with patch.object(service, "_get_erp_client", return_value=self.contract_erp_client()):
            prepared = self.rpc("prepare_ticket", partner_id=987654322)["result"]
        holder = self.env["res.partner"].browse(prepared["odoo_partner_id"])
        self.assertEqual(holder.som_erp_id, 987654322)
        self.assertFalse(prepared["odoo_contract_id"])
        self.assertEqual(self.env["helpdesk.ticket"].search_count([]), before)
        self.assertFalse(self.env["som.erp.contract"].search([("erp_id", "=", 5)]))

    def test_terminated_contract_number_keeps_warning_color(self):
        action = self.env.ref("helpdesk_contract_lookup.action_helpdesk_contract_lookup")
        service = type(self.env["helpdesk.contract.lookup.service"])
        result = {"status": "ok", "count": 1, "partners": [{
            "id": 42, "name": "Example", "phones": [],
            "contracts": [
                {"contract_id": 1, "number": "C001", "state": "activa"},
                {"contract_id": 2, "number": "C002", "state": "baixa"},
                {"contract_id": 3, "number": "C003", "state": "baixa",
                 "contract_url": "https://erp.example.test/contract/3"},
            ],
        }]}
        with patch.object(service, "search", return_value=result), \
                patch.object(service, "contract_details", return_value={"contracts": {}}):
            self.browser_js(
                f"/web#action={action.id}",
                """
                (async () => {
                    const lookup = document.querySelector(".o_helpdesk_contract_lookup");
                    const waitFor = async (selector) => {
                        for (let i = 0; i < 100; i++) {
                            if (lookup.querySelector(selector)) return;
                            await new Promise(resolve => setTimeout(resolve, 50));
                        }
                        throw new Error("Missing " + selector);
                    };
                    const input = lookup.querySelector("input");
                    input.value = "600000001";
                    input.dispatchEvent(new Event("input", { bubbles: true }));
                    lookup.querySelector("button.btn-primary").click();
                    await waitFor("tr[aria-selected]");
                    const [active, plain, linked] = lookup.querySelectorAll("tr[aria-selected]");
                    const checkColors = () => {
                        for (const row of [plain, linked]) {
                            const cell = row.cells[0];
                            const color = getComputedStyle(cell.firstElementChild || cell).color;
                            if (color !== "rgb(161, 25, 37)") {
                                throw new Error(`${cell.textContent.trim()} rendered in ${color}`);
                            }
                        }
                    };
                    checkColors();
                    plain.click();
                    await waitFor("tr[aria-selected='true']");
                    checkColors();
                    // Expanding the first contract moves both numbers to odd rows.
                    active.querySelector(".btn-outline-secondary").click();
                    await waitFor("tr:nth-child(5)[aria-selected]");
                    checkColors();
                    console.log("test successful");
                })().catch(error => console.error(error.message));
                """,
                ready="document.querySelector('.o_helpdesk_contract_lookup input') !== null",
                login=self.agent.login,
                timeout=60,
            )

    def test_select_contact_and_contract_on_unsaved_ticket(self):
        service = type(self.env["helpdesk.contract.lookup.service"])
        action = self.env["ir.actions.act_window"].create({
            "name": "New ticket", "res_model": "helpdesk.ticket", "view_mode": "form",
        })
        before = self.env["helpdesk.ticket"].search_count([])
        result = {"status": "ok", "count": 1, "partners": [{
            "id": 987654322, "name": "Contract holder", "phones": [],
            "contracts": [
                {"contract_id": 4, "number": "C004", "state": "activa"},
                {"contract_id": 5, "number": "C005", "state": "baixa", "end_date": "2026-01-31"},
            ],
        }]}
        with patch.object(service, "_get_erp_client", return_value=self.contract_erp_client()), \
                patch.object(service, "search", return_value=result) as search:
            self.browser_js(
                f"/web#action={action.id}",
                """
                (async () => {
                    const waitFor = async (selector, present = true) => {
                        for (let i = 0; i < 200; i++) {
                            const el = document.querySelector(selector);
                            if (Boolean(el) === present) return el;
                            await new Promise(resolve => setTimeout(resolve, 50));
                        }
                        throw new Error("Unexpected visibility: " + selector);
                    };
                    const type = (input, value) => {
                        input.value = value;
                        input.dispatchEvent(new Event("input", { bubbles: true }));
                        input.dispatchEvent(new Event("change", { bubbles: true }));
                    };
                    const name = await waitFor('.o_field_widget[name="name"] input');
                    type(name, "Unsaved subject");
                    const contact = '[name="partner_id"] .o_lookup_open';
                    const contract = '[name="som_erp_contract_id"] .o_lookup_open';
                    (await waitFor(contract)).click();
                    const input = ".modal .o_helpdesk_contract_lookup input";
                    if ((await waitFor(input)).value) throw new Error("Expected empty search");
                    (await waitFor(".modal-footer .btn-secondary")).click();
                    await waitFor(input, false);
                    (await waitFor(contact)).click();
                    type(await waitFor(input), "600000001");
                    (await waitFor(".modal .o_helpdesk_contract_lookup button.btn-primary")).click();
                    (await waitFor(".modal .card-title .o_lookup_select")).click();
                    await waitFor(input, false);
                    await waitFor('[name="partner_id"] .o_external_button');
                    (await waitFor(contract)).click();
                    const badge = await waitFor(".modal table .o-contract-terminated-badge");
                    const row = badge.closest("tr");
                    if (!row.textContent.includes("C005") || !badge.textContent.includes("BAIXA")
                        || document.querySelectorAll(".modal table .o-contract-terminated-badge").length !== 1) {
                        throw new Error("Incorrect contract status warning");
                    }
                    row.querySelector(".o_lookup_select").click();
                    await waitFor(input, false);
                    await waitFor('[name="som_erp_contract_id"] .o_external_button');
                    if (name.value !== "Unsaved subject") throw new Error("Lost draft");
                    await waitFor(".o_form_dirty");
                    (await waitFor(".o_form_button_cancel")).click();
                    await waitFor(".o_form_dirty", false);
                    console.log("test successful");
                })().catch(error => console.error(error.message));
                """,
                login=self.agent.login,
                timeout=60,
            )
        self.assertEqual([call.kwargs["value"] for call in search.call_args_list], [
            "600000001", "987654322",
        ])
        self.assertEqual(self.env["helpdesk.ticket"].search_count([]), before)

    def test_prepare_ticket_requires_authentication_and_valid_parameters(self):
        self.assertIn("error", self.rpc("prepare_ticket", partner_id=987654322))
        self.login_agent()
        service = type(self.env["helpdesk.contract.lookup.service"])
        with patch.object(service, "_get_erp_client") as connect:
            for params in ({}, {"partner_id": True}, {"partner_id": "5"}, {"contract_id": 0}):
                with self.subTest(params=params):
                    result = self.rpc("prepare_ticket", **params)
                    self.assertEqual(result["error"]["data"]["name"], "odoo.exceptions.ValidationError")
            connect.assert_not_called()

    def test_contract_history_and_linking_respect_call_record_rules(self):
        contract = self.env["som.erp.contract"]._get_or_create_reference(5, "C005")
        hidden = self.env["crm.phonecall"].create({
            "name": "Hidden call", "som_erp_contract_id": contract.id,
        })
        visible = self.env["crm.phonecall"].create({
            "name": "Visible call", "som_erp_contract_id": contract.id,
        })
        self.env["ir.rule"].create({
            "name": "Hide lookup contract call", "model_id": self.env["ir.model"]._get_id("crm.phonecall"),
            "domain_force": "[('id', '!=', %s)]" % hidden.id,
        })
        self.login_agent()
        result = self.rpc(
            "partner_phonecalls", partner_id=self.partner.som_erp_id, contract_id=5,
        )["result"]
        self.assertEqual([call["id"] for call in result["phonecalls"]], [visible.id])
        blocked = self.rpc(
            "link_partner_to_call", phonecall_id=hidden.id, partner_id=self.partner.som_erp_id,
        )
        self.assertEqual(blocked["error"]["data"]["name"], "odoo.exceptions.AccessError")

    def test_contract_history_uses_only_local_relation_independently_of_card_partner(self):
        calls = self.env["crm.phonecall"]
        contracts = self.env["som.erp.contract"]
        first = contracts._get_or_create_reference(5, "C005")
        second = contracts._get_or_create_reference(6, "C006")
        matching = calls.create([
            {"name": "Relation only", "som_erp_contract_id": first.id},
            {"name": "Unrelated legacy snapshots", "partner_id": self.partner.id,
             "som_erp_contract_id": first.id, "som_contract_erp_id": 6, "som_contract_name": "C006"},
        ])
        legacy = calls.create([
            {"name": "Legacy ID only", "partner_id": self.partner.id,
             "som_contract_erp_id": 5, "som_contract_name": "C005"},
            {"name": "Legacy number only", "partner_id": self.partner.id, "som_contract_name": "C005"},
        ])
        other = calls.create({
            "name": "Other relation with matching legacy snapshots", "som_erp_contract_id": second.id,
            "som_contract_erp_id": 5, "som_contract_name": "C005",
        })
        self.login_agent()
        for partner_id in (self.partner.som_erp_id, 987654399):
            result = self.rpc(
                "partner_phonecalls", partner_id=partner_id, contract_id=5,
            )["result"]
            self.assertEqual(result["odoo_partner_found"], partner_id == self.partner.som_erp_id)
            self.assertEqual({call["id"] for call in result["phonecalls"]}, set(matching.ids))
        second_history = self.rpc(
            "partner_phonecalls", partner_id=self.partner.som_erp_id, contract_id=6,
        )["result"]
        self.assertEqual([call["id"] for call in second_history["phonecalls"]], [other.id])
        general = self.rpc("partner_phonecalls", partner_id=self.partner.som_erp_id)["result"]
        self.assertIn(matching[1].id, [call["id"] for call in general["phonecalls"]])
        self.assertNotIn(matching[0].id, [call["id"] for call in general["phonecalls"]])
        self.assertTrue(set(legacy.ids).issubset({call["id"] for call in general["phonecalls"]}))

    def test_contract_history_requires_backfill_and_ignores_retained_snapshots_after_unlink(self):
        calls = self.env["crm.phonecall"]
        call = calls.create({
            "name": "Callinfo historical call", "som_contract_erp_id": 5,
            "som_contract_name": "C005", "som_contract_address": "Original address",
        })
        self.login_agent()
        params = {"partner_id": self.partner.som_erp_id, "contract_id": 5}
        self.assertEqual(self.rpc("partner_phonecalls", **params)["result"]["phonecalls"], [])
        self.assertFalse(self.env["som.erp.contract"].search([("erp_id", "=", 5)]))
        calls._backfill_erp_contracts()
        self.assertEqual(
            [row["id"] for row in self.rpc("partner_phonecalls", **params)["result"]["phonecalls"]],
            [call.id],
        )
        call.write({"som_erp_contract_id": False})
        self.assertEqual(self.rpc("partner_phonecalls", **params)["result"]["phonecalls"], [])
        self.assertEqual((call.som_contract_erp_id, call.som_contract_name, call.som_contract_address), (
            5, "C005", "Original address",
        ))

    def test_invalid_contract_assignment_does_not_change_or_create_calls(self):
        self.login_agent()
        service = type(self.env["helpdesk.contract.lookup.service"])
        count = self.env["crm.phonecall"].search_count([])
        with patch.object(service, "_get_erp_client", return_value=self.contract_erp_client()) as connect:
            for endpoint in ("link_partner_to_call", "register_incoming_call", "partner_phonecalls"):
                for value in (True, False, 0, -1, "5", [5], {}):
                    params = {"partner_id": self.partner.som_erp_id, "contract_id": value}
                    if endpoint == "link_partner_to_call":
                        params["phonecall_id"] = self.call.id
                    result = self.rpc(endpoint, **params)
                    self.assertEqual(result["error"]["data"]["name"], "odoo.exceptions.ValidationError")
            connect.assert_not_called()
        self.assertEqual(self.env["crm.phonecall"].search_count([]), count)
        self.call.invalidate_recordset()
        self.assertFalse(self.call.partner_id)

    def test_missing_erp_contract_does_not_change_or_create_calls(self):
        self.login_agent()
        client = self.contract_erp_client()
        client.model("giscedata.polissa").read.return_value = []
        service = type(self.env["helpdesk.contract.lookup.service"])
        count = self.env["crm.phonecall"].search_count([])
        self.call.write({"som_contract_name": "Original contract", "partner_id": self.partner.id})
        with patch.object(service, "_get_erp_client", return_value=client):
            for endpoint in ("link_partner_to_call", "register_incoming_call"):
                params = {"contract_id": 5}
                if endpoint == "link_partner_to_call":
                    params["phonecall_id"] = self.call.id
                result = self.rpc(endpoint, **params)
                self.assertEqual(result["error"]["data"]["name"], "odoo.exceptions.ValidationError")
        self.call.invalidate_recordset()
        self.assertEqual(self.call.som_contract_name, "Original contract")
        self.assertEqual(self.call.partner_id, self.partner)
        self.assertEqual(self.env["crm.phonecall"].search_count([]), count)
        self.assertFalse(self.env["res.partner"].search([("som_erp_id", "=", 987654322)]))

    def test_open_partner_creates_once_and_registers_incoming_call(self):
        self.login_agent()
        params = {"partner_id": 987654322, "partner_name": "New lookup partner", "partner_vat": False}
        first = self.rpc("open_partner_in_odoo", **params)["result"]["odoo_partner_id"]
        second = self.rpc("open_partner_in_odoo", **params)["result"]["odoo_partner_id"]
        self.assertEqual(first, second)
        result = self.rpc("register_incoming_call", partner_phone="900000000", **params)
        call = self.env["crm.phonecall"].browse(result["result"]["phonecall_id"])
        self.assertEqual(call.partner_id.id, first)
        self.assertEqual(call.user_id, self.agent)
        self.assertEqual((call.state, call.direction, call.som_phone), ("open", "in", "900000000"))

    def test_new_partner_rejects_blank_name(self):
        self.login_agent()
        result = self.rpc(
            "open_partner_in_odoo", partner_id=987654499, partner_name=" \t\n ", partner_vat=False,
        )
        self.assertIn("error", result)
        self.assertEqual(result["error"]["data"]["name"], "odoo.exceptions.ValidationError")
        self.assertEqual(
            result["error"]["data"]["message"],
            "A partner name is required to create a new contact.",
        )
        self.assertFalse(self.env["res.partner"].search([("som_erp_id", "=", 987654499)]))

    def test_all_creation_routes_store_email_and_phone(self):
        self.login_agent()
        for index, endpoint in enumerate(
            ("open_partner_in_odoo", "register_incoming_call", "link_partner_to_call")
        ):
            with self.subTest(endpoint=endpoint):
                partner_id = 987654500 + index
                params = {
                    "partner_id": partner_id, "partner_name": "Contact details test",
                    "partner_vat": False, "partner_email": "lookup@example.com",
                    "partner_phone": "900000001",
                }
                if endpoint == "link_partner_to_call":
                    params["phonecall_id"] = self.call.id
                self.assertEqual(self.rpc(endpoint, **params)["result"]["status"], "ok")
                partner = self.env["res.partner"].search([("som_erp_id", "=", partner_id)])
                self.assertEqual(len(partner), 1)
                self.assertEqual(partner.email, "lookup@example.com")
                self.assertEqual(partner.phone, "900000001")

    def test_all_creation_routes_allow_missing_email_and_phone(self):
        self.login_agent()
        for index, endpoint in enumerate(
            ("open_partner_in_odoo", "register_incoming_call", "link_partner_to_call")
        ):
            with self.subTest(endpoint=endpoint):
                partner_id = 987654510 + index
                params = {"partner_id": partner_id, "partner_name": "No contact details"}
                if endpoint == "link_partner_to_call":
                    params["phonecall_id"] = self.call.id
                self.assertEqual(self.rpc(endpoint, **params)["result"]["status"], "ok")
                partner = self.env["res.partner"].search([("som_erp_id", "=", partner_id)])
                self.assertEqual(len(partner), 1)
                self.assertFalse(partner.email)
                self.assertFalse(partner.phone)

    def test_existing_partner_contact_details_are_not_overwritten(self):
        self.partner.write({"email": "original@example.com", "phone": "900000002"})
        self.login_agent()
        for endpoint in ("open_partner_in_odoo", "register_incoming_call", "link_partner_to_call"):
            with self.subTest(endpoint=endpoint):
                params = {
                    "partner_id": self.partner.som_erp_id,
                    "partner_email": "changed@example.com", "partner_phone": "900000003",
                }
                if endpoint == "link_partner_to_call":
                    params["phonecall_id"] = self.call.id
                self.assertEqual(self.rpc(endpoint, **params)["result"]["status"], "ok")
                self.partner.invalidate_recordset()
                self.assertEqual(self.partner.email, "original@example.com")
                self.assertEqual(self.partner.phone, "900000002")

    def test_new_partner_rejects_missing_or_non_text_names_on_all_creation_routes(self):
        self.login_agent()
        calls_before = self.env["crm.phonecall"].search_count([])
        names = ({}, {"partner_name": None}, {"partner_name": False}, {"partner_name": ""},
                 {"partner_name": 42}, {"partner_name": []}, {"partner_name": {}})
        for index, name_params in enumerate(names):
            partner_id = 987654400 + index
            for endpoint in ("open_partner_in_odoo", "register_incoming_call", "link_partner_to_call"):
                with self.subTest(endpoint=endpoint, name_params=name_params):
                    params = {"partner_id": partner_id, "partner_vat": False, **name_params}
                    if endpoint == "link_partner_to_call":
                        params["phonecall_id"] = self.call.id
                    result = self.rpc(endpoint, **params)
                    self.assertEqual(result["error"]["data"]["name"], "odoo.exceptions.ValidationError")
                    self.assertEqual(
                        result["error"]["data"]["message"],
                        "A partner name is required to create a new contact.",
                    )
                    self.assertFalse(self.env["res.partner"].search([("som_erp_id", "=", partner_id)]))
        self.assertEqual(self.env["crm.phonecall"].search_count([]), calls_before)
        self.call.invalidate_recordset()
        self.assertFalse(self.call.partner_id)

    def test_existing_partner_is_reused_without_supplied_name(self):
        self.login_agent()
        for endpoint in ("open_partner_in_odoo", "register_incoming_call", "link_partner_to_call"):
            with self.subTest(endpoint=endpoint):
                params = {"partner_id": self.partner.som_erp_id, "partner_vat": False}
                if endpoint == "link_partner_to_call":
                    params["phonecall_id"] = self.call.id
                result = self.rpc(endpoint, **params)["result"]
                self.assertEqual(result["status"], "ok")
                if endpoint == "open_partner_in_odoo":
                    self.assertEqual(result["odoo_partner_id"], self.partner.id)
        self.partner.invalidate_recordset()
        self.assertEqual(self.partner.name, "Lookup partner")
        self.assertEqual(
            self.env["res.partner"].search([("som_erp_id", "=", self.partner.som_erp_id)]), self.partner,
        )

    def test_new_partner_name_is_trimmed(self):
        self.login_agent()
        result = self.rpc(
            "open_partner_in_odoo", partner_id=987654499, partner_name="  New lookup partner \t",
            partner_vat=False,
        )["result"]
        partner = self.env["res.partner"].browse(result["odoo_partner_id"])
        self.assertEqual(partner.name, "New lookup partner")
        self.assertEqual(partner.som_erp_id, 987654499)

    def test_required_parameters_and_missing_call(self):
        self.login_agent()
        for endpoint, params in (
            ("link_partner_to_call", {}), ("open_partner_in_odoo", {}),
            ("register_incoming_call", {}), ("partner_phonecalls", {}), ("partner_tickets", {}),
            ("link_partner_to_call", {"phonecall_id": 2147483647, "partner_id": self.partner.som_erp_id}),
        ):
            with self.subTest(endpoint=endpoint, params=params):
                result = self.rpc(endpoint, **params)
                self.assertEqual(result["error"]["data"]["name"], "odoo.exceptions.ValidationError")

    def _create_ticket(self, partner=None, **values):
        return self.env["helpdesk.ticket"].create({
            "name": "Lookup ticket", "description": "<p>Lookup test</p>",
            "partner_id": (partner or self.partner).id, **values,
        })

    def test_contract_tickets_for_non_holder(self):
        holder = self.env["res.partner"].create({"name": "Contract holder"})
        contract = self.env["som.erp.contract"]._get_or_create_reference(5, "C005")
        contract.partner_id = holder
        linked = self._create_ticket(partner=holder, som_erp_contract_id=contract.id)
        self._create_ticket(partner=holder, som_erp_contract_id=contract.id, active=False)
        self._create_ticket(partner=holder)
        personal = self._create_ticket()
        self.login_agent()
        for partner_id in (self.partner.som_erp_id, 987654399):
            rows = self.rpc("partner_tickets", partner_id=partner_id, contract_id=5)["result"]
            counts = self.rpc("partner_ticket_counts", partner_ids=[partner_id], contract_id=5)["result"]
            self.assertEqual([ticket["id"] for ticket in rows["tickets"]], [linked.id])
            self.assertEqual(counts["counts"][str(partner_id)]["total"], 1)
        rows = self.rpc("partner_tickets", partner_id=self.partner.som_erp_id)["result"]
        self.assertEqual([ticket["id"] for ticket in rows["tickets"]], [personal.id])

    def test_ticket_counts_do_not_read_ticket_rows(self):
        child = self.env["res.partner"].create({"name": "Count child", "parent_id": self.partner.id})
        self._create_ticket()
        self._create_ticket(partner=child)
        self._create_ticket(active=False)
        self.login_agent()
        with patch.object(
            type(self.env["helpdesk.ticket"]), "_read",
            side_effect=AssertionError("Counts must not read ticket rows"),
        ):
            result = self.rpc("partner_ticket_counts", partner_ids=[
                self.partner.som_erp_id, 987654399, self.partner.som_erp_id,
            ])["result"]
        self.assertEqual(result, {"counts": {
            str(self.partner.som_erp_id): {"total": 2, "odoo_partner_found": True},
            "987654399": {"total": 0, "odoo_partner_found": False},
        }})
        self.assertFalse(self.env["res.partner"].with_context(active_test=False).search([
            ("som_erp_id", "=", 987654399),
        ]))

    def test_ticket_counts_match_accessible_rows_for_archived_contacts(self):
        visible = self._create_ticket()
        hidden = self._create_ticket(name="Hidden count ticket")
        self.env["ir.rule"].create({
            "name": "Hide count ticket", "model_id": self.env["ir.model"]._get_id("helpdesk.ticket"),
            "domain_force": "[('id', '!=', %s)]" % hidden.id,
        })
        self.login_agent()
        for active in (True, False):
            self.partner.active = active
            result = self.rpc("partner_ticket_counts", partner_ids=[self.partner.som_erp_id])["result"]
            rows = self.rpc("partner_tickets", partner_id=self.partner.som_erp_id)["result"]
            self.assertEqual(result["counts"][str(self.partner.som_erp_id)], {
                "total": rows["total"], "odoo_partner_found": True,
            })
            if active:
                self.assertEqual([ticket["id"] for ticket in rows["tickets"]], [visible.id])

    def test_ticket_counts_validate_parameters(self):
        self.login_agent()
        self.assertEqual(self.rpc("partner_ticket_counts", partner_ids=[])["result"], {"counts": {}})
        for value in (None, False, 42, "42", {}, [True], [0], [-1], ["42"], [[]]):
            with self.subTest(value=value):
                result = self.rpc("partner_ticket_counts", partner_ids=value)
                self.assertEqual(result["error"]["data"]["name"], "odoo.exceptions.ValidationError")

    def test_ticket_counts_require_authentication(self):
        self.assertIn("error", self.rpc("partner_ticket_counts", partner_ids=[self.partner.som_erp_id]))

    def test_tickets_match_native_action_with_child_contacts_and_archived_partner(self):
        child = self.env["res.partner"].create({"name": "Child contact", "parent_id": self.partner.id})
        grandchild = self.env["res.partner"].create({"name": "Grandchild", "parent_id": child.id})
        stage = self.env["helpdesk.ticket.stage"].create({"name": "Closed lookup", "closed": True})
        team = self.env["helpdesk.ticket.team"].create({"name": "Lookup team"})
        direct = self._create_ticket(user_id=self.agent.id, team_id=team.id)
        closed = self._create_ticket(partner=child, stage_id=stage.id)
        descendant = self._create_ticket(partner=grandchild)
        self._create_ticket(active=False)
        self._create_ticket(partner=self.other.partner_id)
        self.login_agent()
        result = self.rpc("partner_tickets", partner_id=self.partner.som_erp_id)["result"]
        native = self.partner.with_user(self.agent).action_view_helpdesk_tickets()
        native_tickets = self.env["helpdesk.ticket"].with_user(self.agent).search(native["domain"])
        self.assertEqual({ticket["id"] for ticket in result["tickets"]}, set(native_tickets.ids))
        self.assertTrue(result["odoo_partner_found"])
        self.assertEqual({ticket["id"] for ticket in result["tickets"]}, {direct.id, closed.id, descendant.id})
        self.assertEqual(result["total"], 3)
        detail = next(ticket for ticket in result["tickets"] if ticket["id"] == direct.id)
        self.assertEqual(detail["number"], direct.number)
        self.assertEqual(detail["name"], direct.name)
        self.assertEqual(detail["stage"], direct.stage_id.name)
        self.assertEqual(detail["team"], team.name)
        self.assertEqual(detail["assigned_user"], self.agent.name)
        self.assertTrue(detail["write_date"])
        self.partner.active = False
        archived = self.rpc("partner_tickets", partner_id=self.partner.som_erp_id)["result"]
        native_tickets = self.env["helpdesk.ticket"].with_user(self.agent).search(native["domain"])
        self.assertTrue(archived["odoo_partner_found"])
        self.assertEqual({ticket["id"] for ticket in archived["tickets"]}, set(native_tickets.ids))
        self.assertEqual(archived["total"], len(native_tickets))
        self.partner.invalidate_recordset(["active"])
        self.assertFalse(self.partner.active)

    def test_tickets_respect_record_rules_in_list_and_count(self):
        visible = self._create_ticket()
        hidden = self._create_ticket(name="Restricted ticket")
        self.env["ir.rule"].create({
            "name": "Hide lookup test ticket",
            "model_id": self.env["ir.model"]._get_id("helpdesk.ticket"),
            "domain_force": "[('id', '!=', %s)]" % hidden.id,
        })
        self.login_agent()
        result = self.rpc("partner_tickets", partner_id=self.partner.som_erp_id)["result"]
        self.assertEqual(result["total"], 1)
        self.assertEqual([ticket["id"] for ticket in result["tickets"]], [visible.id])

    def test_all_tickets_are_returned_in_update_order(self):
        for index in range(22):
            self._create_ticket(name="Preview ticket %s" % index)
        expected = self.env["helpdesk.ticket"].search(
            [("partner_id", "=", self.partner.id)], order="write_date desc, id desc",
        )
        self.login_agent()
        result = self.rpc("partner_tickets", partner_id=self.partner.som_erp_id)["result"]
        self.assertEqual(result["total"], 22)
        self.assertEqual(len(result["tickets"]), 22)
        self.assertEqual([ticket["id"] for ticket in result["tickets"]], expected.ids)

    def test_ticket_lookup_does_not_create_contacts(self):
        self.login_agent()
        result = self.rpc("partner_tickets", partner_id=987654399)["result"]
        self.assertEqual(result, {"tickets": [], "total": 0, "odoo_partner_found": False})
        self.assertFalse(self.env["res.partner"].with_context(active_test=False).search([
            ("som_erp_id", "=", 987654399),
        ]))
        empty = self.rpc("partner_tickets", partner_id=self.partner.som_erp_id)["result"]
        self.assertTrue(empty["odoo_partner_found"])
        self.assertEqual((empty["tickets"], empty["total"]), ([], 0))

    def test_ticket_lookup_rejects_invalid_partner_ids(self):
        self.login_agent()
        for value in (False, True, 0, -1, "987654321", [], {}):
            with self.subTest(value=value):
                result = self.rpc("partner_tickets", partner_id=value)
                self.assertEqual(result["error"]["data"]["name"], "odoo.exceptions.ValidationError")

    def test_ticket_lookup_requires_authentication(self):
        self.assertIn("error", self.rpc("partner_tickets", partner_id=self.partner.som_erp_id))

    def test_archived_partner_call_history_after_registering_and_linking(self):
        self.partner.active = False
        self.login_agent()
        registered = self.rpc(
            "register_incoming_call", partner_id=self.partner.som_erp_id,
        )["result"]
        self.assertEqual(registered["status"], "ok")
        linked = self.rpc(
            "link_partner_to_call", phonecall_id=self.call.id, partner_id=self.partner.som_erp_id,
        )["result"]
        self.assertEqual(linked["status"], "ok")
        history = self.rpc("partner_phonecalls", partner_id=self.partner.som_erp_id)["result"]
        self.assertTrue(history["odoo_partner_found"])
        self.assertEqual(
            {call["id"] for call in history["phonecalls"]},
            {self.call.id, registered["phonecall_id"]},
        )
        self.call.invalidate_recordset(["partner_id"])
        self.assertEqual(self.call.partner_id, self.partner)
        self.assertEqual(
            self.env["crm.phonecall"].browse(registered["phonecall_id"]).partner_id, self.partner,
        )
        partners = self.env["res.partner"].with_context(active_test=False).search([
            ("som_erp_id", "=", self.partner.som_erp_id),
        ])
        self.assertEqual(partners, self.partner)
        self.partner.invalidate_recordset(["active"])
        self.assertFalse(self.partner.active)

    def test_phonecalls_are_filtered_formatted_and_use_lookup_view(self):
        category = self.env["product.category"].create({"name": "Lookup category", "som_color": 2})
        self.call.write({
            "partner_id": self.partner.id, "duration": 1.5,
            "date": "2026-01-01 12:00:00", "som_contract_name": "C005",
            "som_category_ids": [(6, 0, category.ids)],
        })
        self.login_agent()
        result = self.rpc("partner_phonecalls", partner_id=self.partner.som_erp_id)["result"]
        self.assertTrue(result["odoo_partner_found"])
        self.assertEqual([call["id"] for call in result["phonecalls"]], [self.call.id])
        self.assertEqual(result["phonecalls"][0]["duration"], "1:30")
        self.assertEqual(result["phonecalls"][0]["date"], "2026-01-01 12:00")
        self.assertEqual(result["phonecalls"][0]["contract_name"], "C005")
        self.assertEqual(result["phonecalls"][0]["categories"], [{"name": "Lookup category", "color": "#F4A460"}])
        missing = self.rpc("partner_phonecalls", partner_id=987654323)["result"]
        self.assertEqual(missing, {"phonecalls": [], "odoo_partner_found": False})
        view = self.rpc("phonecall_form_view_id")["result"]["view_id"]
        self.assertEqual(view, self.env.ref("helpdesk_contract_lookup.view_crm_phonecall_form_lookup").id)
