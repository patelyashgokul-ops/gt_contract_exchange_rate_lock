from odoo import api, fields, models
from odoo.exceptions import AccessError


class Rejection(models.TransientModel):
    _name = 'gt.contract.fx.rejection'
    _description = 'Reject Contract Rate'

    order_id = fields.Many2one('sale.order', required=True, readonly=True)
    revision = fields.Char(readonly=True)
    policy = fields.Char(required=True, readonly=True)
    reason = fields.Text()

    @api.model
    def _open_for(self, order):
        return super(Rejection, self.with_context({})).create([dict(
            order_id=order.id, revision=order.gt_fx_revision, policy=order.gt_fx_policy, reason=False)])

    @api.model_create_multi
    def create(self, vals_list):
        raise AccessError(self.env._('Open the rejection form from the pending quotation.'))

    def write(self, vals):
        if vals.keys() - {'reason'}:
            raise AccessError(self.env._('Open the correct quotation to reject its rate.'))
        return super().write(vals)

    def action_reject(self):
        self.ensure_one()
        self.check_access('write')
        self.order_id.with_context(fx_revision=self.revision, fx_policy=self.policy)._reject_rate(self.reason)
        return {'type': 'ir.actions.act_window_close'}
