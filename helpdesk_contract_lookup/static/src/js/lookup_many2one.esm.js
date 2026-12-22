/** @odoo-module **/

import { onWillStart } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { Many2OneField } from "@web/views/fields/many2one/many2one_field";
import { ContractLookupAction } from "./contract_lookup_action.esm";

class LookupDialog extends ContractLookupAction {
    setup() {
        super.setup();
        this.orm = useService("orm");
        this.selectionMode = this.props.relation === "som.erp.contract" ? "contract" : "partner";
    }

    async selectResult(partner, contract = null) {
        if (this.state.preparingTicket) return;
        this.state.preparingTicket = true;
        try {
            const result = await this.rpc("/helpdesk_contract_lookup/prepare_ticket", {
                partner_id: partner.id,
                ...(contract ? { contract_id: contract.contract_id } : {}),
            });
            const id = contract ? result.odoo_contract_id : result.odoo_partner_id;
            const records = await this.orm.read(this.props.relation, [id], ["display_name"]);
            await this.props.onSelect(records);
            this.props.close();
        } catch (error) {
            this.notification.add(error.data?.message || error.message, { type: "danger" });
        } finally {
            this.state.preparingTicket = false;
        }
    }
}
LookupDialog.template = "helpdesk_contract_lookup.LookupDialog";
LookupDialog.components = { Dialog };

class LookupMany2One extends Many2OneField {
    setup() {
        super.setup();
        const user = useService("user");
        onWillStart(async () => {
            this.canLookup = await user.hasGroup("helpdesk_mgmt.group_helpdesk_user");
        });
    }

    async openLookup() {
        const partner = this.props.record.data.partner_id;
        const action = this.relation === "som.erp.contract" && partner?.[0]
            ? await this.orm.call("res.partner", "action_open_contract_lookup", [[partner[0]]])
            : {};
        this.addDialog(LookupDialog, {
            action,
            relation: this.relation,
            onSelect: this.update,
        });
    }
}
LookupMany2One.template = "helpdesk_contract_lookup.LookupMany2One";
registry.category("fields").add("contact_lookup_many2one", LookupMany2One);
