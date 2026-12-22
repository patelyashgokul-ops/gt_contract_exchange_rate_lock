from odoo import api, fields, models
from odoo.exceptions import AccessError

from .res_company import POLICY

STATES = [('none', 'Off'), ('draft', 'Draft'), ('pending', 'Pending Approval'),
          ('approved', 'Approved'), ('rejected', 'Rejected'), ('locked', 'Locked')]
DIGITS = (28, 12)


class ContractAudit(models.Model):
    _name = 'gt.contract.fx.audit'
    _description = 'Contract Rate History'
    _order = 'id desc'
    _rec_name = 'event_type'

    move_id = fields.Many2one('account.move', ondelete='restrict', index=True)
    comparison_rate = fields.Float(digits=DIGITS)
    native_rate = fields.Float(digits=0)
    order_id = fields.Many2one('sale.order', required=True, ondelete='restrict', index=True)
    company_id = fields.Many2one('res.company', required=True)
    event_type = fields.Selection([
        ('created', 'Proposed'), ('changed', 'Terms Changed'), ('submitted', 'Submitted'),
        ('withdrawn', 'Withdrawn'), ('approved', 'Approved'), ('rejected', 'Rejected'),
        ('invalidated', 'Approval Invalidated'), ('revised', 'Revised'),
        ('disabled', 'Disabled'), ('locked', 'Locked'),
        ('invoice', 'Invoice Created'), ('credit', 'Credit Created'), ('apply', 'Applied'),
        ('quote', 'Quote Changed'), ('posted', 'Invoice Posted'), ('refund', 'Credit Posted'),
        ('draft', 'Reset to Draft'), ('cancel', 'Cancelled')], required=True)
    previous_state = fields.Selection(STATES)
    new_state = fields.Selection(STATES)
    previous_rate = fields.Float(digits=DIGITS)
    new_rate = fields.Float(digits=DIGITS)
    rate_date = fields.Date()
    currency_id = fields.Many2one('res.currency')
    company_currency_id = fields.Many2one('res.currency')
    partner_id = fields.Many2one('res.partner')
    actor_id = fields.Many2one('res.users', required=True)
    event_datetime = fields.Datetime(required=True)
    reason = fields.Text()
    contract_reference = fields.Char()
    policy_snapshot = fields.Selection(POLICY)

    @api.model_create_multi
    def create(self, vals_list):
        raise AccessError(self.env._('Only contract transitions can create history.'))

    @api.model
    def _record_event(self, values):
        # Caller has validated the order, transition and company.
        return super(ContractAudit, self.with_context({}).sudo()).create([values])

    def write(self, vals):
        raise AccessError(self.env._('Contract history is read-only.'))

    @api.ondelete(at_uninstall=False)
    def _protect_history(self):
        raise AccessError(self.env._('Contract history cannot be deleted.'))
