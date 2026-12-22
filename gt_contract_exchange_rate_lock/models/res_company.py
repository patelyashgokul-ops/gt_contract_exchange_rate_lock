from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

POLICY = [('reference', 'Reference Only'), ('apply', 'Apply Approved Rate')]
OPTIONS = {'gt_fx_enabled', 'gt_fx_policy'}


class Company(models.Model):
    _inherit = 'res.company'

    gt_fx_enabled = fields.Boolean('Enable Contract Exchange Rate Lock', groups='base.group_user')
    gt_fx_policy = fields.Selection(POLICY, default='reference', required=True,
                                    string='Contract Accounting Policy', groups='base.group_user')

    def _check_fx_settings(self):
        if not self.env.su and (not self.env.user.has_group('account.group_account_manager')
                                or self - self.env.companies):
            raise AccessError(self.env._('Accounting manager access in this company is required.'))

    @api.model_create_multi
    def create(self, vals_list):
        if any(OPTIONS.intersection(v) for v in vals_list) or any(
                'default_' + k in self.env.context for k in OPTIONS):
            self._check_fx_settings()
        return super().create(vals_list)

    def write(self, vals):
        if OPTIONS.intersection(vals):
            self._check_fx_settings()
        if 'currency_id' in vals:
            self.check_access('write')
            changed = self.filtered(lambda c: c.currency_id.id != vals['currency_id'])
            if changed:
                changed.lock_for_update()
                orders = self.env['sale.order'].sudo().search([
                    ('company_id', 'in', changed.ids), ('gt_fx_state', 'in', ['approved', 'pending', 'locked'])])
                if orders.filtered(lambda order: order.gt_fx_state != 'approved'):
                    raise UserError(self.env._('Withdraw pending contracts first. Locked contracts require their original company currency.'))
                if orders:
                    # Return to the caller's permissions before changing quotations.
                    orders = orders.with_env(self.env)
                    orders._fx_guard()
                    for order in orders:
                        order._invalidate_approval()
        return super().write(vals)


class Settings(models.TransientModel):
    _inherit = 'res.config.settings'

    gt_fx_enabled = fields.Boolean(related='company_id.gt_fx_enabled', readonly=False, groups='base.group_user')
    gt_fx_policy = fields.Selection(related='company_id.gt_fx_policy', readonly=False, groups='base.group_user')
