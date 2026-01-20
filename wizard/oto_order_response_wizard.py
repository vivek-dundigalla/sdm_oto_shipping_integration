from odoo import models, fields, api, _

class OtoOrderResponseWizard(models.TransientModel):
    _name = 'oto.order.response.wizard'
    _description = 'Tryoto Order Response Wizard'

    order_id = fields.Char(string='Tryoto Order ID', readonly=True)
    message = fields.Text(string='Message', readonly=True)
    response_json = fields.Text(string='Full Response', readonly=True)
    success = fields.Boolean(string="Success", readonly=True)
    oto_id = fields.Char(string="OTO ID", readonly=True)

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)

        response_json = self.env.context.get("default_response_json")

        if response_json:
            try:
                import json
                data = json.loads(response_json)

                res["success"] = bool(data.get("success"))

                res["oto_id"] = str(
                    data.get("otoId") or data.get("oto_id") or data.get("id") or ""
                )
                res["response_json"] = response_json

            except Exception:
                res["success"] = False
                res["oto_id"] = ""

        return res

    def action_close(self):
        return {'type': 'ir.actions.act_window_close'}
