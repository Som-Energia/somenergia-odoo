/** @odoo-module **/

import "@helpdesk_contract_lookup/js/contract_lookup_action.esm";
import { registry } from "@web/core/registry";
import { makeDeferred } from "@web/../tests/helpers/utils";
import { startServer } from "@bus/../tests/helpers/mock_python_environment";

QUnit.module("Contract Lookup Linking", (hooks) => {
    let lookup;
    let actions;
    let notifications;
    let reloads;

    hooks.beforeEach(async () => {
        await startServer();
        const LookupAction = registry.category("actions").get("helpdesk_contract_lookup.main");
        lookup = Object.create(LookupAction.prototype);
        actions = [];
        notifications = [];
        reloads = 0;
        Object.assign(lookup, {
            phonecallId: 123,
            phonecallFormViewId: 456,
            state: {
                linkedPartnerId: 7, linkedContractNumber: "Previous contract",
                historyTabByPartner: {}, ticketsByPartner: {},
                loadingTicketsByPartner: {}, ticketErrorsByPartner: {},
                ticketCountsByPartner: {}, loadingTicketCountsByPartner: {}, ticketCountErrorsByPartner: {},
                selectedContractByPartner: {}, phonecallsByPartner: {}, loadingPhonecallsByPartner: {},
            },
            rpc: async (route) => {
                if (route === "/helpdesk_contract_lookup/partner_ticket_counts") {
                    return { counts: { 42: { total: 0, odoo_partner_found: true } } };
                }
                return route === "/helpdesk_contract_lookup/partner_tickets"
                    ? { tickets: [], total: 0, odoo_partner_found: true } : { status: "ok" };
            },
            action: { doAction: (action) => actions.push(action) },
            notification: { add: (message, options) => notifications.push({ message, options }) },
            _reloadAllPhonecalls: () => reloads++,
        });
    });

    QUnit.test("search leaves the limit to the backend configuration", async (assert) => {
        assert.expect(3);
        lookup.state.field = "name";
        lookup.state.value = "Example";
        const result = { status: "no_info", partners: [], limit: 7 };
        lookup.rpc = async (route, params) => {
            assert.strictEqual(route, "/helpdesk_contract_lookup/search");
            assert.deepEqual(params, { field: "name", value: "Example" });
            return result;
        };

        assert.strictEqual(await lookup._rpcSearch(), result);
    });

    QUnit.test("search loads ticket counts in the background without selecting Tickets", async (assert) => {
        lookup.state.field = "name";
        lookup.state.value = "Example";
        const deferred = makeDeferred();
        const countRequests = [];
        let rowRequests = 0;
        let pendingCounts;
        const loadCounts = lookup.loadPartnerTicketCounts.bind(lookup);
        lookup.loadPartnerTicketCounts = (ids) => {
            pendingCounts = loadCounts(ids);
            return pendingCounts;
        };
        lookup.rpc = async (route, params) => {
            if (route === "/helpdesk_contract_lookup/search") {
                return { partners: [{ id: 42 }, { id: 43 }] };
            }
            if (route === "/helpdesk_contract_lookup/partner_ticket_counts") {
                countRequests.push(params.partner_ids);
                await deferred;
                return { counts: {
                    42: { total: 3, odoo_partner_found: true },
                    43: { total: 0, odoo_partner_found: true },
                } };
            }
            if (route === "/helpdesk_contract_lookup/partner_tickets") {
                rowRequests++;
                return { tickets: [{ id: 1 }], total: 1, odoo_partner_found: true };
            }
            return { phonecalls: [], odoo_partner_found: true };
        };

        await lookup.onSearch();
        assert.deepEqual(countRequests, [[42, 43]], "Counts use a single batch request");
        assert.strictEqual(rowRequests, 0);
        assert.strictEqual(lookup.state.loading, false, "Search results do not wait for ticket counts");
        assert.strictEqual(lookup.state.historyTabByPartner[42], undefined, "Phone calls stays selected");
        assert.strictEqual(Boolean(lookup.state.loadingTicketCountsByPartner[42]), true);
        assert.strictEqual(lookup.state.ticketCountsByPartner[42], undefined, "Unknown count is not shown as zero");
        deferred.resolve();
        await pendingCounts;
        assert.strictEqual(lookup.state.ticketCountsByPartner[42].total, 3);
        assert.strictEqual(lookup.state.ticketCountsByPartner[43].total, 0);
        assert.deepEqual(lookup.state.ticketsByPartner, {}, "Counts do not cache ticket rows");
        await lookup.setHistoryTab(42, "tickets");
        await lookup.setHistoryTab(42, "tickets");
        assert.strictEqual(rowRequests, 1, "Rows load only on selection and remain cached");
    });

    QUnit.test("contract selection filters calls, ticket counts and ticket rows", async (assert) => {
        const requests = [];
        const contract = { contract_id: 5, number: "C005" };
        const tickets = { tickets: [{ id: 8 }], total: 1 };
        lookup.state.ticketsByPartner[42] = tickets;
        lookup.rpc = async (route, params) => {
            if (route === "/helpdesk_contract_lookup/partner_ticket_counts") {
                assert.deepEqual(params, { partner_ids: [42], contract_id: 5 });
                return { counts: { 42: { total: 2 } } };
            }
            if (route === "/helpdesk_contract_lookup/partner_tickets") {
                if (!params.contract_id) return tickets;
                assert.deepEqual(params, { partner_id: 42, contract_id: 5 });
                return { tickets: [{ id: 9 }, { id: 10 }], total: 2 };
            }
            assert.strictEqual(route, "/helpdesk_contract_lookup/partner_phonecalls");
            requests.push(params);
            return { phonecalls: [{ id: params.contract_id || 1 }], odoo_partner_found: true };
        };
        await lookup.selectContract(42, contract);
        assert.strictEqual(lookup.state.selectedContractByPartner[42], contract);
        assert.deepEqual(lookup.state.phonecallsByPartner[42].phonecalls, [{ id: 5 }]);
        await lookup.selectContract(42, contract);
        assert.strictEqual(requests.length, 1, "Focus and click on the same contract do not reload");
        assert.strictEqual(lookup.state.ticketCountsByPartner[42].total, 2);
        assert.strictEqual(lookup.state.ticketsByPartner[42], undefined);
        await lookup.setHistoryTab(42, "tickets");
        assert.deepEqual(lookup.state.ticketsByPartner[42].tickets, [{ id: 9 }, { id: 10 }]);
        await lookup.selectContract(42, null);
        assert.strictEqual(lookup.state.selectedContractByPartner[42], undefined);
        assert.deepEqual(requests, [
            { partner_id: 42, contract_id: 5 }, { partner_id: 42 },
        ]);
        assert.strictEqual(lookup.state.ticketsByPartner[42], tickets);
        assert.strictEqual(lookup.state.ticketCountsByPartner[42].total, 1);
    });

    for (const fails of [false, true]) {
        QUnit.test(`previous contract ${fails ? "error" : "result"} cannot replace focused history`, async (assert) => {
            const stale = makeDeferred();
            lookup.rpc = (route, params) => params.contract_id === 5 ? stale
                : Promise.resolve({ phonecalls: [{ id: 6 }], counts: { 42: { total: 2 } }, odoo_partner_found: true });
            const previous = lookup.selectContract(42, { contract_id: 5, number: "C005" });
            await lookup.selectContract(42, { contract_id: 6, number: "C006" });
            if (fails) stale.reject(new Error("Obsolete history"));
            else stale.resolve({ phonecalls: [{ id: 5 }], odoo_partner_found: true });
            await previous;
            assert.deepEqual(lookup.state.phonecallsByPartner[42].phonecalls, [{ id: 6 }]);
            assert.strictEqual(lookup.state.ticketCountsByPartner[42].total, 2);
            assert.strictEqual(lookup.state.loadingPhonecallsByPartner[42], false);
            assert.deepEqual(notifications, []);
        });
    }

    QUnit.test("phonecall response from a previous search cannot populate new history", async (assert) => {
        const deferred = makeDeferred();
        lookup.rpc = () => deferred;
        const pending = lookup.loadPartnerPhonecalls(42);
        lookup.state.phonecallsByPartner = {};
        lookup.state.loadingPhonecallsByPartner = {};
        lookup.state.selectedContractByPartner = {};
        deferred.resolve({ phonecalls: [{ id: 5 }], odoo_partner_found: true });
        await pending;
        assert.deepEqual(lookup.state.phonecallsByPartner, {});
        assert.deepEqual(lookup.state.loadingPhonecallsByPartner, {});
    });

    QUnit.test("contract linking uses canonical holder response and dedicated call form", async (assert) => {
        const refreshed = [];
        lookup.reloadPartnerTickets = (id) => refreshed.push(id);
        lookup.rpc = async (route, params) => {
            if (route === "/helpdesk_contract_lookup/partner_phonecalls") {
                return { phonecalls: [], odoo_partner_found: true };
            }
            assert.strictEqual(route, "/helpdesk_contract_lookup/link_partner_to_call");
            assert.strictEqual(params.contract_id, 5);
            assert.strictEqual(params.phonecall_id, 123);
            return { status: "ok", partner_id: 43, partner_name: "Holder" };
        };
        await lookup.linkContractToCall(
            { id: 42, name: "Payer" }, { contract_id: 5, number: "C005" }, true
        );
        assert.strictEqual(lookup.state.linkedPartnerId, 43);
        assert.strictEqual(lookup.state.linkedContractNumber, "C005");
        assert.deepEqual(refreshed, [42, 42, 43], "Selection refreshes the card, linking refreshes both contacts");
        assert.deepEqual(actions[0].views, [[456, "form"]]);
        assert.strictEqual(actions[0].res_id, 123);
        assert.strictEqual(notifications[0].message, 'Partner "Holder" / Contract "C005" linked to call.');
    });

    QUnit.test("contract registration opens dedicated form and preserves calling phone", async (assert) => {
        lookup.callInfo = { phone: "900000009" };
        lookup.reloadPartnerTickets = () => {};
        lookup.rpc = async (route, params) => {
            if (route === "/helpdesk_contract_lookup/partner_phonecalls") {
                return { phonecalls: [], odoo_partner_found: true };
            }
            assert.strictEqual(route, "/helpdesk_contract_lookup/register_incoming_call");
            assert.strictEqual(params.contract_id, 5);
            assert.strictEqual(params.partner_phone, "900000009");
            return { phonecall_id: 85, partner_id: 43 };
        };
        await lookup.registerContractCall(
            { id: 42, name: "Payer", primary_phone: "600000001" },
            { contract_id: 5, number: "C005" }
        );
        assert.strictEqual(actions[0].res_id, 85);
        assert.deepEqual(actions[0].views, [[456, "form"]]);
    });

    QUnit.test("closing a call refreshes all cards using each selected contract", async (assert) => {
        const LookupAction = registry.category("actions").get("helpdesk_contract_lookup.main");
        lookup._reloadAllPhonecalls = LookupAction.prototype._reloadAllPhonecalls.bind(lookup);
        lookup.state.result = { partners: [{ id: 42 }, { id: 43 }] };
        lookup.state.selectedContractByPartner[42] = { contract_id: 5, number: "C005" };
        const requests = [];
        lookup.rpc = async (route, params) => {
            requests.push(params);
            return { phonecalls: [], odoo_partner_found: true };
        };
        lookup.action.doAction = (action, options) => options.onClose();
        await lookup.openPhonecall(42);
        assert.deepEqual(requests, [
            { partner_id: 42, contract_id: 5 }, { partner_id: 43 },
        ]);
    });

    QUnit.test("count errors can be retried without caching a false zero", async (assert) => {
        lookup.rpc = async () => { throw new Error("Count unavailable"); };
        await lookup.loadPartnerTicketCounts([42]);
        assert.strictEqual(lookup.state.ticketCountsByPartner[42], undefined);
        assert.strictEqual(lookup.state.ticketCountErrorsByPartner[42], "Count unavailable");
        lookup.rpc = async () => ({ counts: { 42: { total: 0, odoo_partner_found: true } } });
        await lookup.loadPartnerTicketCounts([42]);
        assert.strictEqual(lookup.state.ticketCountsByPartner[42].total, 0);
        assert.strictEqual(lookup.state.ticketCountErrorsByPartner[42], undefined);
    });

    QUnit.test("count requests are deduplicated and isolated from a new search", async (assert) => {
        const deferred = makeDeferred();
        let requests = 0;
        lookup.rpc = (route, params) => {
            requests++;
            assert.deepEqual(params, { partner_ids: [42, 43] });
            return deferred;
        };
        const pending = lookup.loadPartnerTicketCounts([42, 42, 43]);
        await lookup.loadPartnerTicketCounts([42]);
        assert.strictEqual(requests, 1);
        lookup.state.ticketCountsByPartner = {};
        lookup.state.loadingTicketCountsByPartner = {};
        deferred.resolve({ counts: { 42: { total: 1 }, 43: { total: 0 } } });
        await pending;
        assert.deepEqual(lookup.state.ticketCountsByPartner, {});
        assert.deepEqual(lookup.state.loadingTicketCountsByPartner, {});
    });

    for (const tab of ["calls", "tickets"]) {
        for (const staleFails of [false, true]) {
            QUnit.test(`stale batch count cannot overwrite refreshed ${tab} (${staleFails ? "error" : "success"})`, async (assert) => {
                const deferred = makeDeferred();
                lookup.rpc = async (route, params) => {
                    if (route === "/helpdesk_contract_lookup/partner_tickets") {
                        return { tickets: [{ id: 5 }], total: 2, odoo_partner_found: true };
                    }
                    return params.partner_ids.length === 2 ? deferred
                        : { counts: { 42: { total: 2, odoo_partner_found: true } } };
                };
                const oldRequest = lookup.loadPartnerTicketCounts([42, 43]);
                lookup.state.historyTabByPartner[42] = tab;
                await lookup.reloadPartnerTickets(42);
                if (staleFails) {
                    deferred.reject(new Error("Obsolete count"));
                } else {
                    deferred.resolve({ counts: { 42: { total: 0 }, 43: { total: 7 } } });
                }
                await oldRequest;
                assert.strictEqual(lookup.state.ticketCountsByPartner[42].total, 2);
                assert.strictEqual(lookup.state.ticketCountErrorsByPartner[42], undefined);
                assert.strictEqual(lookup.state.loadingTicketCountsByPartner[42], false);
                if (staleFails) {
                    assert.strictEqual(lookup.state.ticketCountErrorsByPartner[43], "Obsolete count");
                } else {
                    assert.strictEqual(lookup.state.ticketCountsByPartner[43].total, 7);
                }
            });
        }
    }

    QUnit.test("failed linking does not open the call or change the linked partner", async (assert) => {
        const cached = { tickets: [], odoo_partner_found: false };
        lookup.state.ticketsByPartner[42] = cached;
        lookup.rpc = async () => {
            throw new Error("Link rejected");
        };

        await lookup.linkPartnerToCallAndOpen(42, "Example", false, "C005");

        assert.strictEqual(actions.length, 0);
        assert.strictEqual(lookup.state.linkedPartnerId, 7);
        assert.strictEqual(lookup.state.linkedContractNumber, "Previous contract");
        assert.strictEqual(reloads, 0);
        assert.strictEqual(lookup.state.ticketsByPartner[42], cached);
        assert.deepEqual(notifications, [{ message: "Link rejected", options: { type: "danger" } }]);
    });

    QUnit.test("successful linking opens the call only after the RPC completes", async (assert) => {
        const deferred = makeDeferred();
        lookup.rpc = (route, params) => {
            if (route === "/helpdesk_contract_lookup/partner_ticket_counts") {
                return Promise.resolve({ counts: { 42: { total: 0, odoo_partner_found: true } } });
            }
            assert.strictEqual(route, "/helpdesk_contract_lookup/link_partner_to_call");
            assert.deepEqual(params, {
                phonecall_id: 123,
                partner_id: 42,
                partner_name: "Example",
                partner_vat: false,
                partner_email: "lookup@example.com",
                partner_phone: "900000001",
                contract_name: "C005",
                partner_lang: "ca_ES",
            });
            return deferred;
        };

        const linking = lookup.linkPartnerToCallAndOpen(
            42, "Example", false, "C005", "lookup@example.com", "900000001", "ca_ES"
        );
        assert.strictEqual(actions.length, 0, "The call stays closed while linking is pending");
        deferred.resolve({ status: "ok" });
        await linking;

        assert.strictEqual(actions.length, 1);
        assert.deepEqual(actions[0], {
            type: "ir.actions.act_window",
            res_model: "crm.phonecall",
            res_id: 123,
            views: [[456, "form"]],
            target: "new",
        });
        assert.strictEqual(lookup.state.linkedPartnerId, 42);
        assert.strictEqual(lookup.state.linkedContractNumber, "C005");
        assert.strictEqual(reloads, 1);
        assert.strictEqual(notifications[0].options.type, "success");
    });

    QUnit.test("standalone linking returns true without opening the call", async (assert) => {
        lookup.state.ticketsByPartner[42] = { tickets: [], odoo_partner_found: false };
        const linked = await lookup.linkPartnerToCall(42, "Example", false);

        assert.strictEqual(linked, true);
        assert.strictEqual(actions.length, 0);
        assert.strictEqual(lookup.state.linkedContractNumber, null);
        assert.strictEqual(reloads, 1);
        assert.strictEqual(lookup.state.ticketsByPartner[42], undefined);
        assert.strictEqual(lookup.state.ticketCountsByPartner[42].odoo_partner_found, true);
    });

    QUnit.test("opening a partner sends email and phone", async (assert) => {
        lookup.rpc = async (route, params) => {
            assert.strictEqual(route, "/helpdesk_contract_lookup/open_partner_in_odoo");
            assert.deepEqual(params, {
                partner_id: 42, partner_name: "Example", partner_vat: false,
                partner_email: "lookup@example.com", partner_phone: "900000001",
                partner_lang: "es_ES",
            });
            return { odoo_partner_id: 84 };
        };
        await lookup.openPartnerInOdoo(
            42, "Example", false, "lookup@example.com", "900000001", "es_ES"
        );
        assert.strictEqual(actions[0].res_id, 84);
    });

    QUnit.test("registering an incoming call sends email and phone", async (assert) => {
        lookup.state.ticketsByPartner[42] = { tickets: [], odoo_partner_found: false };
        lookup.rpc = async (route, params) => {
            if (route === "/helpdesk_contract_lookup/partner_ticket_counts") {
                return { counts: { 42: { total: 0, odoo_partner_found: true } } };
            }
            assert.strictEqual(route, "/helpdesk_contract_lookup/register_incoming_call");
            assert.deepEqual(params, {
                partner_id: 42, partner_name: "Example", partner_vat: false,
                partner_email: "lookup@example.com", partner_phone: "900000001",
                partner_lang: "ca_ES",
            });
            return { phonecall_id: 85 };
        };
        await lookup.registerIncomingCall(
            42, "Example", false, "900000001", "lookup@example.com", null, "ca_ES"
        );
        assert.strictEqual(actions[0].res_id, 85);
        assert.deepEqual(actions[0].views, [[456, "form"]], "Registration uses the dedicated lookup form");
        assert.strictEqual(lookup.state.ticketsByPartner[42], undefined);
        assert.strictEqual(lookup.state.ticketCountsByPartner[42].odoo_partner_found, true);
    });

    for (const method of ["linkPartnerToCall", "registerIncomingCall"]) {
        QUnit.test(`${method} refreshes ticket counts while Phone calls is selected`, async (assert) => {
            lookup.state.historyTabByPartner[42] = "calls";
            lookup.state.ticketsByPartner[42] = { tickets: [], odoo_partner_found: false };
            lookup.state.ticketCountsByPartner[42] = { total: 0, odoo_partner_found: false };
            const refreshed = { tickets: [], total: 0, odoo_partner_found: true };
            let ticketRequests = 0;
            let countRequests = 0;
            lookup.rpc = async (route) => {
                if (route === "/helpdesk_contract_lookup/partner_ticket_counts") {
                    countRequests++;
                    return { counts: { 42: { total: 0, odoo_partner_found: true } } };
                }
                if (route === "/helpdesk_contract_lookup/partner_tickets") {
                    ticketRequests++;
                    return refreshed;
                }
                return { status: "ok", phonecall_id: 85 };
            };
            await lookup[method](42, "Example", false);
            assert.strictEqual(lookup.state.ticketsByPartner[42], undefined);
            assert.strictEqual(lookup.state.ticketCountsByPartner[42].odoo_partner_found, true);
            assert.strictEqual(countRequests, 1);
            assert.strictEqual(ticketRequests, 0);
            await lookup.setHistoryTab(42, "tickets");
            assert.strictEqual(ticketRequests, 1);
            assert.strictEqual(lookup.state.ticketsByPartner[42], refreshed);
        });

        QUnit.test(`${method} refreshes the active Tickets tab after success`, async (assert) => {
            lookup.state.historyTabByPartner[42] = "tickets";
            lookup.state.ticketsByPartner[42] = { tickets: [], odoo_partner_found: false };
            const refreshed = { tickets: [], total: 0, odoo_partner_found: true };
            let ticketRequests = 0;
            lookup.rpc = async (route) => {
                if (route === "/helpdesk_contract_lookup/partner_tickets") {
                    ticketRequests++;
                    return refreshed;
                }
                return { status: "ok", phonecall_id: 85 };
            };
            await lookup[method](42, "Example", false);
            assert.strictEqual(ticketRequests, 1);
            assert.strictEqual(lookup.state.ticketsByPartner[42], refreshed);
        });

        QUnit.test(`${method} preserves the ticket cache while pending or rejected`, async (assert) => {
            const cached = { tickets: [], odoo_partner_found: false };
            const count = { total: 0, odoo_partner_found: false };
            lookup.state.historyTabByPartner[42] = "tickets";
            lookup.state.ticketsByPartner[42] = cached;
            lookup.state.ticketCountsByPartner[42] = count;
            const deferred = makeDeferred();
            lookup.rpc = () => deferred;
            const pending = lookup[method](42, "Example", false);
            assert.strictEqual(lookup.state.ticketsByPartner[42], cached);
            assert.strictEqual(lookup.state.ticketCountsByPartner[42], count);
            deferred.reject(new Error("Call action rejected"));
            await pending;
            assert.strictEqual(lookup.state.ticketsByPartner[42], cached);
            assert.strictEqual(lookup.state.ticketCountsByPartner[42], count);
            assert.strictEqual(actions.length, 0);
        });
    }

    for (const staleFails of [false, true]) {
        for (const staleFirst of [false, true]) {
            QUnit.test(`invalidated ticket request cannot restore stale ${staleFails ? "errors" : "results"} (${staleFirst ? "first" : "last"})`, async (assert) => {
                const stale = makeDeferred();
                const fresh = makeDeferred();
                const refreshed = { tickets: [], total: 0, odoo_partner_found: true };
                let requests = 0;
                lookup.rpc = () => ++requests === 1 ? stale : fresh;
                lookup.state.historyTabByPartner[42] = "tickets";
                const oldRequest = lookup.loadPartnerTickets(42);
                const newRequest = lookup.reloadPartnerTickets(42);
                assert.strictEqual(requests, 2);
                if (!staleFirst) {
                    fresh.resolve(refreshed);
                    await newRequest;
                }
                if (staleFails) {
                    stale.reject(new Error("Obsolete request"));
                } else {
                    stale.resolve({ tickets: [], odoo_partner_found: false });
                }
                await oldRequest;
                assert.strictEqual(lookup.state.ticketErrorsByPartner[42], undefined);
                if (staleFirst) {
                    assert.strictEqual(lookup.state.ticketsByPartner[42], undefined);
                    assert.strictEqual(Boolean(lookup.state.loadingTicketsByPartner[42]), true);
                    fresh.resolve(refreshed);
                    await newRequest;
                }
                assert.strictEqual(lookup.state.ticketsByPartner[42], refreshed);
                assert.strictEqual(lookup.state.loadingTicketsByPartner[42], false);
            });
        }
    }

    QUnit.test("ticket tab loads once and retains the complete ticket list", async (assert) => {
        let requests = 0;
        const tickets = Array.from({ length: 22 }, (_, id) => ({ id: id + 1 }));
        lookup.rpc = async (route, params) => {
            requests++;
            assert.strictEqual(route, "/helpdesk_contract_lookup/partner_tickets");
            assert.deepEqual(params, { partner_id: 42 });
            return { tickets, total: tickets.length, odoo_partner_found: true };
        };
        await lookup.setHistoryTab(42, "tickets");
        await lookup.setHistoryTab(42, "calls");
        await lookup.setHistoryTab(42, "tickets");
        assert.strictEqual(requests, 1);
        assert.strictEqual(lookup.state.historyTabByPartner[42], "tickets");
        assert.deepEqual(lookup.state.ticketsByPartner[42].tickets, tickets);
        assert.strictEqual(lookup.state.ticketsByPartner[42].total, tickets.length);
        assert.strictEqual(actions.length, 0);
    });

    QUnit.test("ticket failures can be retried without caching an empty result", async (assert) => {
        lookup.rpc = async () => { throw new Error("Access denied"); };
        await lookup.setHistoryTab(42, "tickets");
        assert.strictEqual(lookup.state.ticketErrorsByPartner[42], "Access denied");
        assert.strictEqual(lookup.state.ticketsByPartner[42], undefined);
        assert.strictEqual(lookup.state.loadingTicketsByPartner[42], false);
        lookup.rpc = async () => ({ tickets: [], total: 0, odoo_partner_found: true });
        await lookup.loadPartnerTickets(42);
        assert.strictEqual(lookup.state.ticketErrorsByPartner[42], undefined);
        assert.deepEqual(lookup.state.ticketsByPartner[42].tickets, []);
    });

    QUnit.test("ticket dialog refreshes the preview on close", async (assert) => {
        lookup.state.historyTabByPartner[42] = "tickets";
        lookup.state.ticketsByPartner[42] = { tickets: [{ id: 5 }] };
        lookup.rpc = async () => ({ tickets: [{ id: 6 }], total: 1 });
        lookup.action.doAction = async (action, options) => {
            assert.strictEqual(action.res_model, "helpdesk.ticket");
            assert.strictEqual(action.res_id, 5);
            assert.strictEqual(action.target, "new");
            await options.onClose();
        };
        await lookup.openTicket(5, 42);
        assert.deepEqual(lookup.state.ticketsByPartner[42].tickets, [{ id: 6 }]);
    });

    QUnit.test("ticket requests are deduplicated and isolated from a new search", async (assert) => {
        const deferred = makeDeferred();
        let requests = 0;
        lookup.rpc = () => { requests++; return deferred; };
        const pending = lookup.loadPartnerTickets(42);
        await lookup.loadPartnerTickets(42);
        assert.strictEqual(requests, 1);
        lookup.state.ticketsByPartner = {};
        lookup.state.loadingTicketsByPartner = {};
        lookup.state.ticketErrorsByPartner = {};
        lookup.state.ticketCountsByPartner = {};
        lookup.state.loadingTicketCountsByPartner = {};
        lookup.state.ticketCountErrorsByPartner = {};
        deferred.resolve({ tickets: [{ id: 5 }], total: 1 });
        await pending;
        assert.deepEqual(lookup.state.ticketsByPartner, {});
        assert.deepEqual(lookup.state.loadingTicketsByPartner, {});
        assert.deepEqual(lookup.state.ticketCountsByPartner, {});
    });

    QUnit.test("person ticket preparation opens an unsaved form without a contract", async (assert) => {
        lookup.state.selectedContractByPartner[42] = { contract_id: 5 };
        lookup.rpc = async (route, params) => {
            assert.strictEqual(route, "/helpdesk_contract_lookup/prepare_ticket");
            assert.deepEqual(params, { partner_id: 42 });
            return { odoo_partner_id: 142, partner_id: 42, odoo_contract_id: false };
        };
        await lookup.createTicket({ id: 42 });
        assert.strictEqual(actions.length, 1);
        assert.strictEqual(actions[0].res_model, "helpdesk.ticket");
        assert.strictEqual(actions[0].res_id, undefined, "Preparation does not create a ticket");
        assert.strictEqual(actions[0].target, "new");
        assert.deepEqual(actions[0].context, {
            default_partner_id: 142, default_som_erp_contract_id: false, default_contract_id: false,
        });
        assert.strictEqual(lookup.state.preparingTicket, false);
    });

    QUnit.test("contract ticket uses server holder and refreshes card and holder histories on close", async (assert) => {
        lookup.rpc = async (route, params) => {
            assert.strictEqual(route, "/helpdesk_contract_lookup/prepare_ticket");
            assert.deepEqual(params, { partner_id: 42, contract_id: 5 });
            return { odoo_partner_id: 143, partner_id: 43, odoo_contract_id: 205 };
        };
        const refreshed = [];
        lookup.reloadPartnerTickets = (partnerId) => refreshed.push(partnerId);
        lookup.action.doAction = async (action, options) => {
            assert.deepEqual(action.context, {
                default_partner_id: 143, default_som_erp_contract_id: 205, default_contract_id: false,
            });
            assert.deepEqual(refreshed, [], "Wait for save or cancellation");
            await options.onClose();
        };
        await lookup.createTicket({ id: 42 }, { contract_id: 5 });
        assert.deepEqual(refreshed, [42, 43]);
    });

    QUnit.test("ticket preparation blocks duplicate clicks while resolving ERP", async (assert) => {
        const deferred = makeDeferred();
        let requests = 0;
        lookup.rpc = () => { requests++; return deferred; };
        const pending = lookup.createTicket({ id: 42 });
        await lookup.createTicket({ id: 42 });
        assert.strictEqual(requests, 1);
        assert.strictEqual(lookup.state.preparingTicket, true);
        deferred.resolve({ odoo_partner_id: 142, partner_id: 42 });
        await pending;
        assert.strictEqual(actions.length, 1);
        assert.strictEqual(lookup.state.preparingTicket, false);
    });

    QUnit.test("ticket preparation failure opens no form and allows retry", async (assert) => {
        lookup.rpc = async () => { throw new Error("ERP unavailable"); };
        await lookup.createTicket({ id: 42 }, { contract_id: 5 });
        assert.strictEqual(actions.length, 0);
        assert.strictEqual(lookup.state.preparingTicket, false);
        assert.deepEqual(notifications, [{
            message: "ERP unavailable", options: { type: "danger" },
        }]);
        lookup.rpc = async () => ({ odoo_partner_id: 142, partner_id: 42 });
        await lookup.createTicket({ id: 42 });
        assert.strictEqual(actions.length, 1);
    });

    QUnit.test("standalone linking returns false without an unhandled rejection", async (assert) => {
        lookup.rpc = async () => {
            throw new Error();
        };

        const linked = await lookup.linkPartnerToCall(42, "Example", false);

        assert.strictEqual(linked, false);
        assert.strictEqual(actions.length, 0);
        assert.strictEqual(reloads, 0);
        assert.deepEqual(notifications, [{
            message: "Unexpected error linking partner to call.",
            options: { type: "danger" },
        }]);
    });
});
