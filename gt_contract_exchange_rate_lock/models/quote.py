import math

from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .contract_fx_audit import DIGITS

BANK = {'gt_fx_bank_rate', 'gt_fx_bank_date', 'gt_fx_bank_reference'}


class ContractQuote(models.AbstractModel):
    _name = 'gt.fx.quote.mixin'
    _description = 'Estimated contract proceeds'

    gt_fx_company_currency_id = fields.Many2one('res.currency', groups='base.group_user')
    gt_fx_bank_rate = fields.Float('Bank Quote', digits=DIGITS, copy=False, groups='base.group_user')
    gt_fx_bank_date = fields.Date('Quote Date', copy=False, groups='base.group_user')
    gt_fx_bank_reference = fields.Char('Bank Reference', copy=False, groups='base.group_user')
    gt_fx_bank_amount_company = fields.Monetary('Estimated Proceeds', compute='_bank_preview',
                                                 currency_field='gt_fx_company_currency_id', groups='base.group_user')
    gt_fx_bank_variance_amount = fields.Monetary('Quote Variance', compute='_bank_preview',
                                                  currency_field='gt_fx_company_currency_id', groups='base.group_user')
    gt_fx_bank_variance_percent = fields.Float('Quote Variance (%)', compute='_bank_preview', digits=(20, 4), groups='base.group_user')

    @api.depends(lambda model: () if model._abstract else (
        'amount_total', 'gt_fx_contract_rate', 'gt_fx_bank_rate', 'gt_fx_company_currency_id'))
    def _bank_preview(self):
        for doc in self:
            home = doc.gt_fx_company_currency_id
            bank, rate = doc.gt_fx_bank_rate, doc.gt_fx_contract_rate
            amount = home.round(doc.amount_total * bank) if bank and home else 0
            doc.gt_fx_bank_amount_company = amount
            doc.gt_fx_bank_variance_amount = home.round(amount - home.round(doc.amount_total * rate)) if bank and home else 0
            doc.gt_fx_bank_variance_percent = (bank / rate - 1) * 100 if bank and rate else 0

    def _quote_changes(self, vals, role):
        from .sale_order import validate_rate
        self.check_access('write')
        if not self.env.user.has_group(role) or self.company_id - self.env.companies:
            raise AccessError(self.env._('Quote changes require the appropriate document role and company.'))
        self.lock_for_update()
        changes = {}
        for doc in self:
            if doc._name == 'sale.order':
                eligible = doc.gt_fx_state == 'locked' and doc.state == 'sale'
            else:
                eligible = doc.gt_fx_policy and doc.state == 'draft'
            if not eligible:
                raise ValidationError(self.env._('Enter a quote on a locked order or draft contract invoice.'))
            old = {key: doc[key] for key in BANK}
            new = old | {key: vals[key] for key in BANK.intersection(vals)}
            validate_rate(new['gt_fx_bank_rate'])
            if not new['gt_fx_bank_date'] or not math.isfinite(float(new['gt_fx_bank_rate']) * doc.amount_total):
                raise ValidationError(self.env._('Supply a quote date and a representable equivalent.'))
            changes[doc.id] = str(old) + ' → ' + str(new)
        return changes
