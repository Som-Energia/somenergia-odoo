/** @odoo-module */

import { registry } from "@web/core/registry";
import { Component, onWillStart, useState } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";
import { deserializeDateTime, formatDateTime } from "@web/core/l10n/dates";

export class ContractLookupAction extends Component {
    setup() {
        this.notification = useService("notification");
        this.rpc = useService("rpc");
        this.action = useService("action");
        const params = (this.props.action && this.props.action.params) || {};
        const initialField = this.fields.includes(params.field) ? params.field : "phone";
        const initialValue = (params.value || "").toString();
        this.phonecallId = params.phonecall_id ? parseInt(params.phonecall_id, 10) : null;
        this.callInfo = params.call_info || null;
        this.phonecallFormViewId = false;
        this.state = useState({
            field: initialField,
            value: initialValue,
            loading: false,
            error: "",
            result: null,
            detailsByContract: {},
            loadingDetailsByContract: {},
            expandedContracts: {},
            activeTabByContract: {},
            linkedPartnerId: null,
            linkedContractNumber: null,
            phonecallsByPartner: {},
            loadingPhonecallsByPartner: {},
            selectedContractByPartner: {},
            historyTabByPartner: {},
            ticketsByPartner: {},
            preparingTicket: false,
            loadingTicketsByPartner: {},
            ticketErrorsByPartner: {},
            ticketCountsByPartner: {},
            loadingTicketCountsByPartner: {},
            ticketCountErrorsByPartner: {},
        });
        onWillStart(async () => {
            if (!this.selectionMode) {
                const viewRes = await this.rpc("/helpdesk_contract_lookup/phonecall_form_view_id", {});
                this.phonecallFormViewId = viewRes.view_id || false;
            }
            if (this.state.value.trim()) {
                await this.onSearch();
            }
        });
    }

    get fields() {
        return ["phone", "name", "nif", "soci", "email", "contract", "cups", "partner_id", "all"];
    }

    get fieldLabels() {
        return {
            phone: "Phone",
            name: "Name",
            nif: "NIF",
            soci: "Member code",
            email: "Email",
            contract: "Contract",
            cups: "CUPS",
            partner_id: "Partner ID",
            all: "All",
        };
    }

    async onSearch() {
        this.state.loading = true;
        this.state.error = "";
        this.state.result = null;
        this.state.detailsByContract = {};
        this.state.expandedContracts = {};
        this.state.activeTabByContract = {};
        this.state.phonecallsByPartner = {};
        this.state.loadingPhonecallsByPartner = {};
        this.state.selectedContractByPartner = {};
        this.state.historyTabByPartner = {};
        this.state.ticketsByPartner = {};
        this.state.loadingTicketsByPartner = {};
        this.state.ticketErrorsByPartner = {};
        this.state.ticketCountsByPartner = {};
        this.state.loadingTicketCountsByPartner = {};
        this.state.ticketCountErrorsByPartner = {};
        try {
            const result = await this._rpcSearch();
            this.state.result = result;
            // Fetch only counts until the user opens a partner's Tickets tab.
            if (!this.selectionMode && result && result.partners) {
                for (const partner of result.partners) {
                    this.loadPartnerPhonecalls(partner.id);
                }
                this.loadPartnerTicketCounts(result.partners.map((partner) => partner.id));
            }
        } catch (error) {
            this.state.error = error.message || "Unexpected search error.";
            this.notification.add(this.state.error, { type: "danger" });
        } finally {
            this.state.loading = false;
        }
    }

    async onSearchKeydown(ev) {
        if (ev.key !== "Enter") {
            return;
        }
        ev.preventDefault();
        await this.onSearch();
    }

    async _rpcSearch() {
        return this.rpc("/helpdesk_contract_lookup/search", {
            field: this.state.field,
            value: this.state.value,
        });
    }

    async linkPartnerToCall(partnerId, partnerName, partnerVat, contractName, partnerEmail, partnerPhone, contractId = null, partnerLang = null) {
        try {
            const response = await this.rpc("/helpdesk_contract_lookup/link_partner_to_call", {
                phonecall_id: this.phonecallId,
                partner_id: partnerId,
                partner_name: partnerName,
                partner_vat: partnerVat,
                partner_email: partnerEmail,
                partner_phone: partnerPhone,
                partner_lang: partnerLang,
                contract_name: contractName || null,
                ...(contractId !== null ? { contract_id: contractId } : {}),
            });
            this.reloadPartnerTickets(partnerId);
            const linkedPartnerId = response.partner_id || partnerId;
            const linkedPartnerName = response.partner_name || partnerName;
            if (linkedPartnerId !== partnerId) this.reloadPartnerTickets(linkedPartnerId);
            const label = contractName
                ? `Partner "${linkedPartnerName}" / Contract "${contractName}" linked to call.`
                : `Partner "${partnerName}" linked to call.`;
            this.notification.add(label, { type: "success" });
            this.state.linkedPartnerId = linkedPartnerId;
            this.state.linkedContractNumber = contractName || null;
            this._reloadAllPhonecalls();
            return true;
        } catch (error) {
            const message = error.message || "Unexpected error linking partner to call.";
            this.notification.add(message, { type: "danger" });
            return false;
        }
    }

    _reloadAllPhonecalls() {
        const partners = (this.state.result && this.state.result.partners) || [];
        const pending = [];
        for (const partner of partners) {
            const pid = partner.id;
            if (!pid) continue;
            pending.push(this.reloadPartnerPhonecalls(pid));
        }
        return Promise.all(pending);
    }

    async linkPartnerToCallAndOpen(partnerId, partnerName, partnerVat, contractName, partnerEmail, partnerPhone, partnerLang = null) {
        const linked = await this.linkPartnerToCall(
            partnerId, partnerName, partnerVat, contractName, partnerEmail, partnerPhone, null, partnerLang
        );
        if (linked) {
            this.openPhonecall(partnerId);
        }
    }

    async linkContractToCall(partner, contract, open = false) {
        this.selectContract(partner.id, contract);
        const linked = await this.linkPartnerToCall(
            partner.id, partner.name, partner.vat, contract.number,
            partner.email, partner.primary_phone, contract.contract_id
        );
        if (linked && open) this.openPhonecall(partner.id);
        return linked;
    }

    registerContractCall(partner, contract) {
        this.selectContract(partner.id, contract);
        return this.registerIncomingCall(
            partner.id, partner.name, partner.vat,
            (this.callInfo && this.callInfo.phone) || partner.primary_phone,
            partner.email, contract.contract_id
        );
    }

    async createTicket(partner, contract = null) {
        if (this.state.preparingTicket) return;
        this.state.preparingTicket = true;
        try {
            const response = await this.rpc("/helpdesk_contract_lookup/prepare_ticket", {
                partner_id: partner.id,
                ...(contract ? { contract_id: contract.contract_id } : {}),
            });
            await this.action.doAction({
                type: "ir.actions.act_window",
                res_model: "helpdesk.ticket",
                views: [[false, "form"]],
                target: "new",
                context: {
                    default_partner_id: response.odoo_partner_id,
                    default_som_erp_contract_id: response.odoo_contract_id || false,
                    // This is the unrelated local contract.contract relation.
                    default_contract_id: false,
                },
            }, {
                onClose: () => Promise.all(
                    [...new Set([partner.id, response.partner_id].filter(Boolean))]
                        .map((partnerId) => this.reloadPartnerTickets(partnerId))
                ),
            });
        } catch (error) {
            this.notification.add(error.message || "Unexpected error preparing a new ticket.", {
                type: "danger",
            });
        } finally {
            this.state.preparingTicket = false;
        }
    }

    async openPartnerInOdoo(partnerId, partnerName, partnerVat, partnerEmail, partnerPhone, partnerLang = null) {
        try {
            const response = await this.rpc("/helpdesk_contract_lookup/open_partner_in_odoo", {
                partner_id: partnerId,
                partner_name: partnerName,
                partner_vat: partnerVat,
                partner_email: partnerEmail,
                partner_phone: partnerPhone,
                partner_lang: partnerLang,
            });
            this.action.doAction(
                {
                    type: "ir.actions.act_window",
                    res_model: "res.partner",
                    res_id: response.odoo_partner_id,
                    views: [[false, "form"]],
                    target: "new",
                },
                {
                    onClose: () => {
                        this.reloadPartnerPhonecalls(partnerId);
                        this.reloadPartnerTickets(partnerId);
                    },
                }
            );
        } catch (error) {
            const message = error.message || "Unexpected error opening partner in Odoo.";
            this.notification.add(message, { type: "danger" });
        }
    }

    async registerIncomingCall(partnerId, partnerName, partnerVat, partnerPhone, partnerEmail, contractId = null, partnerLang = null) {
        try {
            const response = await this.rpc("/helpdesk_contract_lookup/register_incoming_call", {
                partner_id: partnerId,
                partner_name: partnerName,
                partner_vat: partnerVat,
                partner_phone: partnerPhone,
                partner_email: partnerEmail,
                partner_lang: partnerLang,
                ...(contractId !== null ? { contract_id: contractId } : {}),
            });
            this.reloadPartnerTickets(partnerId);
            if (response.partner_id && response.partner_id !== partnerId) {
                this.reloadPartnerTickets(response.partner_id);
            }
            this.action.doAction(
                {
                    type: "ir.actions.act_window",
                    res_model: "crm.phonecall",
                    res_id: response.phonecall_id,
                    views: [[this.phonecallFormViewId || false, "form"]],
                    target: "new",
                },
                {
                    onClose: () => this._reloadAllPhonecalls(),
                }
            );
        } catch (error) {
            const message = error.message || "Unexpected error registering incoming call.";
            this.notification.add(message, { type: "danger" });
        }
    }

    openPhonecall(partnerId = null) {
        return this.action.doAction(
            {
                type: "ir.actions.act_window",
                res_model: "crm.phonecall",
                res_id: this.phonecallId,
                views: [[this.phonecallFormViewId || false, "form"]],
                target: "new",
            },
            partnerId ? {
                onClose: () => this._reloadAllPhonecalls(),
            } : {}
        );
    }

    atrStateBadge(state) {
        if (state === 'open') return 'badge bg-warning text-dark';
        if (state === 'done') return 'badge bg-success';
        if (state === 'cancel') return 'badge bg-danger';
        return 'badge bg-secondary';
    }

    getActiveTab(contractNumber) {
        return this.state.activeTabByContract[contractNumber] || "invoices";
    }

    setActiveTab(contractNumber, tab) {
        this.state.activeTabByContract[contractNumber] = tab;
    }

    invoiceStateBadge(state) {
        if (state === 'open') return 'badge bg-warning text-dark';
        if (state === 'paid') return 'badge bg-success';
        if (state === 'cancel') return 'badge bg-danger';
        return 'badge bg-secondary';
    }

    invoiceStateIcon(state) {
        if (state === 'open') return 'fa fa-clock-o';
        if (state === 'paid') return 'fa fa-check';
        if (state === 'cancel') return 'fa fa-times';
        return 'fa fa-question';
    }

    invoiceStateLabel(state) {
        if (state === 'open') return 'Open';
        if (state === 'paid') return 'Paid';
        if (state === 'cancel') return 'Cancelled';
        return state || '—';
    }

    async setHistoryTab(partnerId, tab) {
        this.state.historyTabByPartner[partnerId] = tab;
        if (tab === "tickets") {
            await this.loadPartnerTickets(partnerId);
        }
    }

    async loadPartnerTicketCounts(partnerIds, contract = null) {
        const counts = this.state.ticketCountsByPartner;
        const loading = this.state.loadingTicketCountsByPartner;
        const errors = this.state.ticketCountErrorsByPartner;
        const ids = [...new Set(partnerIds)].filter((id) => counts[id] === undefined && !loading[id]);
        if (!ids.length) return;
        const requestId = Symbol();
        for (const id of ids) {
            loading[id] = requestId;
            delete errors[id];
        }
        try {
            const response = await this.rpc("/helpdesk_contract_lookup/partner_ticket_counts", {
                partner_ids: ids,
                ...(contract ? { contract_id: contract.contract_id } : {}),
            });
            for (const id of ids) {
                if (loading[id] === requestId) counts[id] = response.counts[id];
            }
        } catch (error) {
            for (const id of ids) {
                if (loading[id] === requestId) {
                    errors[id] = error.message || "Unexpected error loading ticket counts.";
                }
            }
        } finally {
            for (const id of ids) {
                if (loading[id] === requestId) loading[id] = false;
            }
        }
    }

    async loadPartnerTickets(partnerId) {
        const results = this.state.ticketsByPartner;
        const loading = this.state.loadingTicketsByPartner;
        const errors = this.state.ticketErrorsByPartner;
        const counts = this.state.ticketCountsByPartner;
        const countLoading = this.state.loadingTicketCountsByPartner;
        const countErrors = this.state.ticketCountErrorsByPartner;
        if (results[partnerId] !== undefined || loading[partnerId]) return;
        // A superseded response must not restore stale results or clear a newer loader.
        const requestId = Symbol();
        loading[partnerId] = requestId;
        delete errors[partnerId];
        try {
            const contract = this.state.selectedContractByPartner[partnerId];
            const response = await this.rpc("/helpdesk_contract_lookup/partner_tickets", {
                partner_id: partnerId,
                ...(contract ? { contract_id: contract.contract_id } : {}),
            });
            if (loading[partnerId] === requestId) {
                results[partnerId] = response;
                counts[partnerId] = { total: response.total, odoo_partner_found: response.odoo_partner_found };
                countLoading[partnerId] = false;
                delete countErrors[partnerId];
            }
        } catch (error) {
            if (loading[partnerId] === requestId) {
                errors[partnerId] = error.message || "Unexpected error loading tickets.";
            }
        } finally {
            if (loading[partnerId] === requestId) {
                loading[partnerId] = false;
            }
        }
    }

    reloadPartnerTickets(partnerId) {
        delete this.state.ticketsByPartner[partnerId];
        delete this.state.loadingTicketsByPartner[partnerId];
        delete this.state.ticketErrorsByPartner[partnerId];
        delete this.state.ticketCountsByPartner[partnerId];
        delete this.state.loadingTicketCountsByPartner[partnerId];
        delete this.state.ticketCountErrorsByPartner[partnerId];
        return this.state.historyTabByPartner[partnerId] === "tickets"
            ? this.loadPartnerTickets(partnerId)
            : this.loadPartnerTicketCounts([partnerId], this.state.selectedContractByPartner[partnerId]);
    }

    formatTicketDate(value) {
        return value ? formatDateTime(deserializeDateTime(value)) : "";
    }

    openTicket(ticketId, partnerId) {
        return this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "helpdesk.ticket",
            res_id: ticketId,
            views: [[false, "form"]],
            target: "new",
        }, { onClose: () => this.reloadPartnerTickets(partnerId) });
    }

    selectContract(partnerId, contract) {
        if (this.selectionMode) return;
        const selected = this.state.selectedContractByPartner[partnerId];
        if ((selected && selected.contract_id) === (contract && contract.contract_id)) return;
        if (contract) {
            this.state.selectedContractByPartner[partnerId] = contract;
        } else {
            delete this.state.selectedContractByPartner[partnerId];
        }
        return Promise.all([this.reloadPartnerPhonecalls(partnerId), this.reloadPartnerTickets(partnerId)]);
    }

    reloadPartnerPhonecalls(partnerId) {
        delete this.state.phonecallsByPartner[partnerId];
        delete this.state.loadingPhonecallsByPartner[partnerId];
        return this.loadPartnerPhonecalls(partnerId);
    }

    async loadPartnerPhonecalls(partnerId) {
        if (!partnerId || typeof partnerId !== "number") return;
        const results = this.state.phonecallsByPartner;
        const loading = this.state.loadingPhonecallsByPartner;
        const contract = this.state.selectedContractByPartner[partnerId];
        // Skip if already loaded or currently loading
        if (
            results[partnerId] !== undefined || loading[partnerId]
        ) {
            return;
        }
        const requestId = Symbol();
        loading[partnerId] = requestId;
        try {
            const response = await this.rpc("/helpdesk_contract_lookup/partner_phonecalls", {
                partner_id: partnerId,
                ...(contract ? { contract_id: contract.contract_id } : {}),
            });
            if (loading[partnerId] === requestId) {
                results[partnerId] = {
                    phonecalls: response.phonecalls || [],
                    odoo_partner_found: response.odoo_partner_found,
                };
            }
        } catch (error) {
            if (loading[partnerId] === requestId && loading === this.state.loadingPhonecallsByPartner) {
                const message = error.message || "Unexpected error loading phone calls.";
                this.notification.add(message, { type: "danger" });
            }
        } finally {
            if (loading[partnerId] === requestId) loading[partnerId] = false;
        }
    }

    openCall(callId, partnerId) {
        this.action.doAction(
            {
                type: "ir.actions.act_window",
                res_model: "crm.phonecall",
                res_id: callId,
                views: [[this.phonecallFormViewId || false, "form"]],
                target: "new",
            },
            {
                onClose: () => this._reloadAllPhonecalls(),
            }
        );
    }

    contrastColor(hex) {
        const r = parseInt(hex.slice(1, 3), 16);
        const g = parseInt(hex.slice(3, 5), 16);
        const b = parseInt(hex.slice(5, 7), 16);
        const luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255;
        return luminance > 0.5 ? "#000" : "#fff";
    }

    callStateBadge(state) {
        if (state === "open") return "badge bg-warning text-dark";
        if (state === "done") return "badge bg-success";
        if (state === "cancel") return "badge bg-danger";
        if (state === "pending") return "badge bg-info text-dark";
        return "badge bg-secondary";
    }

    callStateLabel(state) {
        if (state === "open") return "Confirmed";
        if (state === "done") return "Held";
        if (state === "cancel") return "Cancelled";
        if (state === "pending") return "Pending";
        return state || "—";
    }

    callDirectionIcon(direction) {
        if (direction === "in") return "fa fa-arrow-down text-primary";
        if (direction === "out") return "fa fa-arrow-up text-success";
        return "fa fa-phone";
    }

    async loadContractDetails(contractNumber) {
        if (!contractNumber) {
            return;
        }
        // If already loaded, just toggle visibility
        if (this.state.detailsByContract[contractNumber]) {
            this.state.expandedContracts[contractNumber] = !this.state.expandedContracts[contractNumber];
            return;
        }
        this.state.loadingDetailsByContract[contractNumber] = true;
        try {
            const response = await this.rpc("/helpdesk_contract_lookup/contract_details", {
                contract_numbers: [contractNumber],
            });
            this.state.detailsByContract[contractNumber] = response.contracts[contractNumber] || {
                invoices: [],
                atr_cases: [],
                meter_readings: [],
            };
            this.state.expandedContracts[contractNumber] = true;
        } catch (error) {
            const message = error.message || "Unexpected details error.";
            this.notification.add(message, { type: "danger" });
        } finally {
            this.state.loadingDetailsByContract[contractNumber] = false;
        }
    }
}

ContractLookupAction.template = "helpdesk_contract_lookup.ContractLookupAction";

registry.category("actions").add("helpdesk_contract_lookup.main", ContractLookupAction);
