from odoo import fields, models


class Rejection(models.TransientModel):
    _name = 'gt.contract.fx.rejection'
    _description = 'Reject Contract Rate'

    order_id = fields.Many2one('sale.order', required=True, readonly=True)
    reason = fields.Text(required=True)

    def action_reject(self):
        self.ensure_one()
        self.check_access('write')
        self.order_id._reject_rate(self.reason)
        return {'type': 'ir.actions.act_window_close'}
