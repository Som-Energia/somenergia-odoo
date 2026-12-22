import logging
import pytz

from odoo import http
from odoo.http import request
from odoo.exceptions import AccessError, UserError, ValidationError


_logger = logging.getLogger(__name__)
_HELPDESK_GROUP = "helpdesk_mgmt.group_helpdesk_user"


class HelpdeskContractLookupController(http.Controller):
    def _check_access(self):
        user = request.env.user
        if not user.has_group(_HELPDESK_GROUP):
            raise AccessError("You do not have access to Contract Lookup.")

    def _get_or_create_odoo_partner(
        self, partner_id, partner_name, partner_vat, partner_email=None, partner_phone=None,
        partner_lang=None,
    ):
        return request.env["helpdesk.contract.lookup.service"]._get_or_create_odoo_partner(
            partner_id, partner_name, partner_vat, partner_email, partner_phone, partner_lang
        )

    @http.route(
        "/helpdesk_contract_lookup/search",
        type="json",
        auth="user",
        methods=["POST"],
        csrf=False,
    )
    def search(self, field="phone", value="", limit=None):
        self._check_access()
        try:
            return request.env["helpdesk.contract.lookup.service"].search(
                field=field,
                value=value,
                limit=limit,
            )
        except (ValidationError, UserError, AccessError):
            raise
        except Exception as exc:
            _logger.exception("Unexpected error during search")
            raise UserError("Unexpected error while searching contracts: %s" % exc)

    @http.route(
        "/helpdesk_contract_lookup/contract_details",
        type="json",
        auth="user",
        methods=["POST"],
        csrf=False,
    )
    def contract_details(self, contract_numbers=None):
        self._check_access()
        contract_numbers = contract_numbers or []
        try:
            return request.env["helpdesk.contract.lookup.service"].contract_details(
                contract_numbers=contract_numbers
            )
        except (ValidationError, UserError, AccessError):
            raise
        except Exception as exc:
            _logger.exception("Unexpected error during contract details")
            raise UserError("Unexpected error while fetching contract details: %s" % exc)

    @http.route(
        "/helpdesk_contract_lookup/phonecall_form_view_id",
        type="json",
        auth="user",
        methods=["POST"],
        csrf=False,
    )
    def phonecall_form_view_id(self):
        self._check_access()
        view = request.env.ref(
            "helpdesk_contract_lookup.view_crm_phonecall_form_lookup",
            raise_if_not_found=False,
        )
        return {"view_id": view.id if view else False}

    def _call_partner_values(
        self, partner_id, partner_name, partner_vat, partner_email, partner_phone,
        contract_id=None, contract_name=None, partner_lang=None,
    ):
        contract_values = {
            "som_erp_contract_id": False,
            "som_contract_erp_id": False,
            "som_contract_name": contract_name or False,
            "som_contract_address": False,
        }
        if contract_id is not None:
            partner, contract, data = request.env[
                "helpdesk.contract.lookup.service"
            ]._prepare_local_contract(contract_id)
            holder = data["partner"]
            partner_id, partner_name, partner_vat = holder["id"], holder.get("name"), holder.get("vat")
            partner_email = holder.get("www_email")
            partner_phone = holder.get("www_phone") or holder.get("www_mobile")
            contract_values = dict(data["contract_values"], som_erp_contract_id=contract.id)
        if not partner_id:
            raise ValidationError("partner_id is required.")
        if contract_id is None:
            partner = self._get_or_create_odoo_partner(
                partner_id, partner_name, partner_vat, partner_email, partner_phone, partner_lang
            )
        return {
            **contract_values,
            "partner_id": partner.id,
            "som_caller_erp_id": partner_id,
            "som_caller_name": partner_name or False,
            "som_caller_vat": partner_vat or False,
        }

    @http.route(
        "/helpdesk_contract_lookup/link_partner_to_call",
        type="json",
        auth="user",
        methods=["POST"],
        csrf=False,
    )
    def link_partner_to_call(
            self, phonecall_id=None, partner_id=None, partner_name=None, partner_vat=None,
            contract_name=None, partner_email=None, partner_phone=None, contract_id=None,
            partner_lang=None):
        self._check_access()
        if not phonecall_id or (not partner_id and contract_id is None):
            raise ValidationError("phonecall_id and partner_id are required.")
        phonecall = request.env["crm.phonecall"].browse(phonecall_id)
        if not phonecall.exists():
            raise ValidationError("Phone call record not found.")
        phonecall.check_access_rights("read")
        phonecall.check_access_rule("read")

        values = self._call_partner_values(
            partner_id, partner_name, partner_vat, partner_email, partner_phone,
            contract_id, contract_name, partner_lang,
        )
        # Helpdesk agents may link other agents' visible calls without a sales role.
        phonecall.sudo().write(values)
        result = {"status": "ok"}
        if contract_id is not None:
            result["partner_id"] = values["som_caller_erp_id"]
            result["partner_name"] = values["som_caller_name"]
        return result

    @http.route(
        "/helpdesk_contract_lookup/prepare_ticket",
        type="json", auth="user", methods=["POST"], csrf=False,
    )
    def prepare_ticket(self, partner_id=None, contract_id=None):
        self._check_access()
        request.env["helpdesk.ticket"].check_access_rights("create")
        service = request.env["helpdesk.contract.lookup.service"]
        if contract_id is not None:
            partner, contract, data = service._prepare_local_contract(contract_id)
        else:
            partner = service._prepare_ticket_contact(partner_id)
            contract = request.env["som.erp.contract"]
        # Preparing defaults never creates a ticket. The ordinary form handles
        # required fields, permissions and the final save or cancellation.
        return {
            "odoo_partner_id": partner.id,
            "partner_id": partner.som_erp_id,
            "odoo_contract_id": contract.id if contract else False,
        }

    @http.route(
        "/helpdesk_contract_lookup/open_partner_in_odoo",
        type="json",
        auth="user",
        methods=["POST"],
        csrf=False,
    )
    def open_partner_in_odoo(
        self, partner_id=None, partner_name=None, partner_vat=None, partner_email=None, partner_phone=None,
        partner_lang=None,
    ):
        self._check_access()
        if not partner_id:
            raise ValidationError("partner_id is required.")

        odoo_partner = self._get_or_create_odoo_partner(
            partner_id, partner_name, partner_vat, partner_email, partner_phone, partner_lang
        )
        if not odoo_partner:
            raise UserError("Could not resolve Odoo partner.")

        return {"status": "ok", "odoo_partner_id": odoo_partner.id}

    @http.route(
        "/helpdesk_contract_lookup/register_incoming_call",
        type="json",
        auth="user",
        methods=["POST"],
        csrf=False,
    )
    def register_incoming_call(
        self, partner_id=None, partner_name=None, partner_vat=None, partner_phone=None, partner_email=None,
        contract_id=None, partner_lang=None,
    ):
        self._check_access()
        if not partner_id and contract_id is None:
            raise ValidationError("partner_id is required.")

        values = self._call_partner_values(
            partner_id, partner_name, partner_vat, partner_email, partner_phone, contract_id,
            partner_lang=partner_lang,
        )
        display_name = partner_phone or values["som_caller_name"] or values["som_caller_erp_id"]
        values.update({
            "name": "Incoming call %s" % display_name,
            "som_phone": partner_phone or False,
            "partner_phone": partner_phone or False,
            "user_id": request.env.user.id,
            "direction": "in",
            "state": "open",
        })
        phonecall = request.env["crm.phonecall"].sudo().create(values)
        result = {"status": "ok", "phonecall_id": phonecall.id}
        if contract_id is not None:
            result["partner_id"] = values["som_caller_erp_id"]
        return result

    @http.route(
        "/helpdesk_contract_lookup/partner_ticket_counts",
        type="json",
        auth="user",
        methods=["POST"],
        csrf=False,
    )
    def partner_ticket_counts(self, partner_ids=None, contract_id=None):
        self._check_access()
        if not isinstance(partner_ids, list) or any(
            type(partner_id) is not int or partner_id <= 0 for partner_id in partner_ids
        ):
            raise ValidationError("partner_ids must be a list of positive integers.")
        if contract_id is not None and len(partner_ids) != 1:
            raise ValidationError("A contract filter requires exactly one partner.")
        if not partner_ids:
            return {"counts": {}}
        partners = request.env["res.partner"].with_context(active_test=False).search(
            [("som_erp_id", "in", partner_ids)]
        )
        by_erp_id = {}
        for partner in partners:
            by_erp_id.setdefault(partner.som_erp_id, partner)
        counts = {}
        for partner_id in dict.fromkeys(partner_ids):
            partner = by_erp_id.get(partner_id)
            domain = self._ticket_domain(partner, contract_id)
            counts[str(partner_id)] = {
                "odoo_partner_found": bool(partner),
                "total": request.env["helpdesk.ticket"].search_count(domain) if domain is not None else 0,
            }
        return {"counts": counts}

    def _ticket_domain(self, partner, contract_id):
        if contract_id is not None:
            if type(contract_id) is not int or contract_id <= 0:
                raise ValidationError("A positive integer contract_id is required.")
            return [("som_erp_contract_id.erp_id", "=", contract_id)]
        if not partner:
            return None
        # Restore the normal context so archived contacts do not include archived tickets.
        return partner.with_context(request.env.context).action_view_helpdesk_tickets()["domain"]

    @http.route(
        "/helpdesk_contract_lookup/partner_tickets",
        type="json",
        auth="user",
        methods=["POST"],
        csrf=False,
    )
    def partner_tickets(self, partner_id=None, contract_id=None):
        self._check_access()
        if type(partner_id) is not int or partner_id <= 0:
            raise ValidationError("A positive integer partner_id is required.")

        partner = request.env["res.partner"].with_context(active_test=False).search(
            [("som_erp_id", "=", partner_id)], limit=1
        )
        domain = self._ticket_domain(partner, contract_id)
        if domain is None:
            return {"tickets": [], "total": 0, "odoo_partner_found": False}

        tickets_model = request.env["helpdesk.ticket"]
        tickets = tickets_model.search(domain, order="write_date desc, id desc")
        return {
            "odoo_partner_found": bool(partner),
            "total": len(tickets),
            "tickets": [{
                "id": ticket.id,
                "number": ticket.number,
                "name": ticket.name,
                "stage": ticket.stage_id.name or "",
                "team": ticket.team_id.name or "",
                "assigned_user": ticket.user_id.name or "",
                "write_date": ticket.write_date,
            } for ticket in tickets],
        }

    @http.route(
        "/helpdesk_contract_lookup/partner_phonecalls",
        type="json",
        auth="user",
        methods=["POST"],
        csrf=False,
    )
    def partner_phonecalls(self, partner_id=None, contract_id=None):
        self._check_access()
        if not partner_id:
            raise ValidationError("partner_id is required.")

        partner_model = request.env["res.partner"]

        odoo_partner = partner_model.sudo().with_context(active_test=False).search(
            [("som_erp_id", "=", partner_id)], limit=1
        )
        if contract_id is not None:
            if type(contract_id) is not int or contract_id <= 0:
                raise ValidationError("A positive integer contract_id is required.")
            # Callinfo input is stopped and backfilled before switching to lookup.
            # The local relation is the only contract identity after that cutover.
            domain = [("som_erp_contract_id.erp_id", "=", contract_id)]
        elif not odoo_partner:
            return {"phonecalls": [], "odoo_partner_found": False}
        else:
            domain = [("partner_id", "=", odoo_partner.id)]

        calls = request.env["crm.phonecall"].search(
            domain,
            order="date desc",
        )

        result = []
        user_tz = pytz.timezone(request.env.user.tz or "UTC")
        for call in calls:
            # Format duration (float minutes) as MM:SS
            total_seconds = int((call.duration or 0) * 60)
            minutes = total_seconds // 60
            seconds = total_seconds % 60
            duration_str = "%d:%02d" % (minutes, seconds) if call.duration else ""

            categories = [
                {
                    "name": cat.name,
                    "color": cat._get_color_rgb(cat.som_family_color)["rgb"] if cat.som_family_color else "#e0e0e0",
                }
                for cat in call.som_category_ids
            ]

            result.append({
                "id": call.id,
                "name": call.name or "",
                "date": call.date.replace(tzinfo=pytz.utc).astimezone(user_tz).strftime("%Y-%m-%d %H:%M") if call.date else "",
                "state": call.state or "",
                "direction": call.direction or "",
                "phone": call.partner_phone or "",
                "duration": duration_str,
                "agent": call.user_id.name if call.user_id else "",
                "description": call.description or "",
                "categories": categories,
                "pbx_call_id": call.som_pbx_call_id or "",
                "contract_name": call.som_contract_name or "",
            })

        return {"phonecalls": result, "odoo_partner_found": bool(odoo_partner)}
