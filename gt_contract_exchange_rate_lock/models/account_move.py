import math

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from .contract_fx_audit import DIGITS
from .quote import BANK
from .res_company import POLICY
from .sale_order import validate_rate

BUILD = object()
POST = object()


class Move(models.Model):
    _name = 'account.move'
    _inherit = ['account.move', 'gt.fx.quote.mixin']

    gt_fx_policy = fields.Selection(POLICY, 'Agreed Accounting Policy', readonly=True, copy=False, groups='base.group_user')
    gt_fx_contract_rate = fields.Float('Approved Contract Rate', digits=DIGITS, readonly=True, copy=False, groups='base.group_user')
    gt_fx_company_currency_id = fields.Many2one('res.currency', readonly=True, copy=False, groups='base.group_user')
    gt_fx_currency_id = fields.Many2one('res.currency', readonly=True, copy=False, groups='base.group_user')
    gt_fx_company_id = fields.Many2one('res.company', readonly=True, copy=False, groups='base.group_user')
    gt_fx_snapshot_at = fields.Datetime(readonly=True, copy=False, groups='base.group_user')
    gt_fx_provenance = fields.Json(readonly=True, copy=False, groups='base.group_no_one')
    gt_fx_approvals = fields.Text('Source Approvals', compute='_fx_approvals', groups='base.group_user')
    gt_fx_reference_rate = fields.Float('Informational Reference Rate', digits=0, readonly=True, copy=False, groups='base.group_user')
    gt_fx_reference_date = fields.Date('Comparison Date', readonly=True, copy=False, groups='base.group_user')
    gt_fx_effective_date = fields.Date('Quote Effective Date', readonly=True, copy=False, groups='base.group_user')
    gt_fx_applied_native_rate = fields.Float('Posted Native Rate', digits=0, readonly=True, copy=False, groups='base.group_user')
    gt_fx_accounting_rate = fields.Float('Actual Accounting Rate', compute='_fx_amounts', digits=DIGITS, groups='base.group_user')
    gt_fx_contract_amount_company = fields.Monetary('Contract Equivalent', compute='_fx_amounts',
                                                     currency_field='gt_fx_company_currency_id', groups='base.group_user')
    gt_fx_reference_amount_company = fields.Monetary('Reference Equivalent', compute='_fx_amounts',
                                                      currency_field='gt_fx_company_currency_id', groups='base.group_user')
    gt_fx_variance_amount = fields.Monetary('Reference Variance', compute='_fx_amounts',
                                            currency_field='gt_fx_company_currency_id', groups='base.group_user')
    gt_fx_variance_percent = fields.Float('Reference Variance (%)', compute='_fx_amounts', digits=(20, 4), groups='base.group_user')

    @api.depends_context('uid', 'company')
    def _fx_approvals(self):
        snapshots = self.sudo().mapped('gt_fx_provenance')
        ids = {item['order'] for snapshot in snapshots for item in snapshot or []}
        permitted = set(self.env['sale.order'].browse(ids)._filtered_access('read').ids)
        for move in self:
            lines = []
            for item in move.sudo().gt_fx_provenance or []:
                if item['order'] in permitted:
                    lines.append('{name} · {reference} · {date} · {reviewer} · {approved} UTC'.format(**item))
            move.gt_fx_approvals = '\n'.join(lines)

    @api.depends('amount_total', 'gt_fx_contract_rate', 'gt_fx_reference_rate',
                 'invoice_currency_rate', 'gt_fx_company_currency_id', 'gt_fx_applied_native_rate')
    def _fx_amounts(self):
        for move in self:
            home = move.gt_fx_company_currency_id
            rate, ref = move.gt_fx_contract_rate, move.gt_fx_reference_rate
            native = move.gt_fx_applied_native_rate or move.invoice_currency_rate
            move.gt_fx_accounting_rate = 1 / native if native else 0
            contract = home.round(move.amount_total * rate) if rate else 0
            comparison = home.round(move.amount_total * ref) if ref else 0
            move.gt_fx_contract_amount_company = contract
            move.gt_fx_reference_amount_company = comparison
            move.gt_fx_variance_amount = home.round(comparison - contract) if ref else 0
            move.gt_fx_variance_percent = (ref / rate - 1) * 100 if ref and rate else 0

    @api.depends('gt_fx_policy', 'gt_fx_contract_rate', 'currency_id', 'company_currency_id',
                 'company_id', 'invoice_date', 'taxable_supply_date')
    def _compute_invoice_currency_rate(self):
        super()._compute_invoice_currency_rate()
        for move in self.filtered(lambda m: m.gt_fx_policy == 'apply'):
            move.invoice_currency_rate = 1 / move.gt_fx_contract_rate

    def _fx_refresh(self, posting=False):
        date = self.invoice_date or fields.Date.context_today(self)
        doc, home = self.currency_id, self.company_currency_id
        rates = self.env['res.currency']._get_rates(self.company_id, date)
        effective = rates[doc.id][1]
        rate = 0
        if doc.active and home.active and effective and effective <= date and (
                not rates[home.id][1] or rates[home.id][1] <= date):
            rate = doc._get_conversion_rate(doc, home, self.company_id, date)
            if not math.isfinite(rate) or rate <= 0:
                rate = 0
        vals = dict(gt_fx_reference_rate=rate, gt_fx_reference_date=date,
                    gt_fx_effective_date=effective if rate else False,
                    gt_fx_applied_native_rate=self.invoice_currency_rate if posting else False)
        super(Move, self).write(vals)

    def _fx_sources(self):
        return self.sudo().line_ids.sale_line_ids.order_id.sorted('id')

    def _fx_validate(self, initial=False):
        orders = self._fx_sources()
        if not self.gt_fx_policy:
            if any(orders.mapped('gt_fx_enabled')):
                raise UserError(self.env._('Create contract invoices from the confirmed sales order.'))
            return
        orders.lock_for_update()
        if (not orders or self.move_type not in ('out_invoice', 'out_refund')
                or self.company_id != self.gt_fx_company_id
                or self.currency_id != self.gt_fx_currency_id
                or self.company_currency_id != self.gt_fx_company_currency_id):
            raise ValidationError(self.env._('Restore the approved company, currencies and source orders.'))
        validate_rate(self.env, self.gt_fx_contract_rate)
        if self.gt_fx_policy == 'apply' and self.invoice_currency_rate != 1 / self.gt_fx_contract_rate:
            raise ValidationError(self.env._('The native accounting rate must match the approved contract rate.'))
        if any(not math.isfinite(self.amount_total * r) for r in (
                self.gt_fx_contract_rate, self.gt_fx_reference_rate, self.gt_fx_bank_rate)):
            raise ValidationError(self.env._('The converted amount is outside the supported range.'))
        for line in self.sudo().line_ids.filtered(lambda l: l.display_type == 'product'):
            if not line.sale_line_ids or line.currency_id != self.currency_id:
                raise UserError(self.env._('Invoice unrelated commercial charges separately.'))
            if line.product_id != line.sale_line_ids.product_id and not line.is_downpayment:
                raise UserError(self.env._('Keep the invoiced product consistent with its contract line.'))
        history = []
        for order in orders:
            if (not order.gt_fx_enabled or order.gt_fx_state != 'locked'
                    or not order.gt_fx_approved_by or not order.gt_fx_approved_at or not order.gt_fx_locked_at
                    or order.partner_invoice_id != self.partner_id
                    or order.gt_fx_approved_policy != self.gt_fx_policy
                    or order.gt_fx_approved_rate != self.gt_fx_contract_rate
                    or order.company_id != self.company_id or order.currency_id != self.currency_id
                    or not all(order._fields[k].convert_to_write(order[k], order) == v
                               for k, v in order._snapshot().items())):
                raise ValidationError(self.env._('Incompatible sales contract or invoice address. Invoice separately.'))
            history.append(dict(order=order.id, partner=order.partner_invoice_id.id,
                                approver=order.gt_fx_approved_by.id, approved=str(order.gt_fx_approved_at),
                                locked=str(order.gt_fx_locked_at), reference=order.gt_fx_approved_reference,
                                date=str(order.gt_fx_approved_rate_date), name=order.name,
                                reviewer=order.gt_fx_approved_by.name))
        # Names are labels frozen at issue, never identity keys.
        if initial:
            return history
        frozen = self.sudo().gt_fx_provenance
        if len(history) != len(frozen) or any(
                a[k] != b[k] for a, b in zip(history, frozen) for k in a if k not in ('name', 'reviewer')):
            raise ValidationError(self.env._('Restore the original contract approvals and source lines.'))

    def _fx_log(self, event, reason=None):
        for order in self._fx_sources():
            self.env['gt.contract.fx.audit']._record_event(dict(
                order_id=order.id, move_id=self.id, company_id=self.company_id.id,
                actor_id=self.env.uid, event_datetime=fields.Datetime.now(), event_type=event,
                new_rate=self.gt_fx_contract_rate, policy_snapshot=self.gt_fx_policy,
                comparison_rate=self.gt_fx_reference_rate, native_rate=self.invoice_currency_rate,
                currency_id=self.currency_id.id, company_currency_id=self.company_currency_id.id,
                contract_reference=order.gt_fx_approved_reference, reason=reason))
            order.invalidate_recordset(['gt_fx_audit_count'])

    @api.model
    def default_get(self, names):
        return {k: v for k, v in super().default_get(names).items() if not k.startswith('gt_fx_')}

    @api.model_create_multi
    def create(self, vals_list):
        seeds = []
        for vals in vals_list:
            if any(k.startswith('gt_fx_') for k in vals):
                raise AccessError(self.env._('Only the sales workflow can set contract data.'))
            vals.pop('_fx_group', None)
            seed = vals.pop('_fx_seed', None)
            seeds.append(seed)
            if seed is None:
                continue
            if not isinstance(seed, models.BaseModel) or seed._name not in ('sale.order', 'account.move'):
                raise AccessError(self.env._('Use the sales or reversal wizard.'))
            seed.check_access('read')
            seed.lock_for_update()
            if seed._name == 'sale.order':
                policy, rate = seed.gt_fx_approved_policy, seed.gt_fx_approved_rate
            else:
                seed._fx_validate()
                policy, rate = seed.gt_fx_policy, seed.gt_fx_contract_rate
            validate_rate(self.env, rate)
            vals.update(gt_fx_policy=policy, gt_fx_contract_rate=rate, gt_fx_company_id=seed.company_id.id,
                        gt_fx_currency_id=seed.currency_id.id, gt_fx_company_currency_id=seed.company_id.currency_id.id,
                        gt_fx_snapshot_at=fields.Datetime.now())
            if policy == 'apply':
                vals['invoice_currency_rate'] = 1 / rate
        target = self.with_context(_fx_build=BUILD) if any(seeds) else self
        moves = super(Move, target).create(vals_list).with_env(self.env)
        for move, seed in zip(moves, seeds):
            if seed is None:
                if target is not self:
                    move._fx_validate()
                if move.sudo().reversed_entry_id.gt_fx_policy:
                    raise UserError(self.env._('Use the original invoice reversal action.'))
                continue
            if move.reversed_entry_id and (seed._name != 'account.move' or move.reversed_entry_id != seed):
                raise UserError(self.env._('Reverse the original contract invoice directly.'))
            if move.state != 'draft':
                raise UserError(self.env._('Create contract invoices as drafts before posting.'))
            history = move._fx_validate(initial=True)
            if seed._name == 'account.move':
                history = seed.sudo().gt_fx_provenance
            super(Move, move.sudo()).write({'gt_fx_provenance': history})
            move._fx_refresh()
            move._fx_validate()
            move._fx_log('credit' if move.move_type == 'out_refund' else 'invoice')
            if move.gt_fx_policy == 'apply':
                move._fx_log('apply')
        return moves

    def write(self, vals):
        if any(k.startswith('gt_fx_') and k not in BANK for k in vals):
            raise AccessError(self.env._('Contract snapshots cannot be edited.'))
        changes = self._quote_changes(vals, 'account.group_account_invoice') if BANK.intersection(vals) else {}
        watched = {'company_id', 'currency_id', 'partner_id', 'move_type', 'reversed_entry_id',
                   'invoice_currency_rate', 'invoice_date', 'date', 'state', 'line_ids', 'invoice_line_ids'}
        if not watched.intersection(vals) and not changes:
            return super().write(vals)
        protected = self.filtered('gt_fx_policy')
        if protected:
            protected.check_access('write')
            protected.lock_for_update()
            if 'reversed_entry_id' in vals or (vals.get('state') == 'posted' and self.env.context.get('_fx_post') is not POST):
                raise UserError(self.env._('Use the standard posting and reversal actions.'))
            for move in protected:
                if 'invoice_currency_rate' in vals and (move.gt_fx_policy == 'apply' or move.state == 'posted'):
                    if vals['invoice_currency_rate'] != move.invoice_currency_rate:
                        raise UserError(self.env._('The contract accounting rate cannot be changed manually.'))
                if move.state == 'posted' and 'invoice_date' in vals:
                    raise UserError(self.env._('Reset to draft before changing the invoice date.'))
        result = super().write(vals)
        if 'reversed_entry_id' in vals and any(self.sudo().reversed_entry_id.mapped('gt_fx_policy')):
            raise UserError(self.env._('Use the standard reversal action.'))
        for move in protected:
            if move.state == 'draft' and ('invoice_date' in vals or 'state' in vals):
                move._fx_refresh()
            move._fx_validate()
            if changes:
                move._fx_log('quote', changes[move.id])
            if vals.get('state') in ('draft', 'cancel'):
                move._fx_log(vals['state'])
        return result

    @api.ondelete(at_uninstall=False)
    def _check_contract_history(self):
        if any(self.mapped('gt_fx_policy')):
            raise UserError(self.env._('Cancel contract invoices to preserve their approval history.'))

    def _recompute_cash_rounding_lines(self):
        result = super()._recompute_cash_rounding_lines()
        # Native cash rounding converts the adjustment with the currency table.
        # Keep the native amount, sign, tax links and accounts, and align its
        # company balance before Odoo synchronizes the receivable terms.
        if self.invoice_cash_rounding_id and self.gt_fx_policy == 'apply' and self.state == 'draft':
            for line in self.line_ids.filtered(lambda item: item.display_type == 'rounding'):
                balance = self.company_currency_id.round(line.amount_currency * self.gt_fx_contract_rate)
                if self.company_currency_id.compare_amounts(balance, line.balance):
                    line.write({'balance': balance, 'amount_currency': line.amount_currency})
        return result

    def _fx_check_posted_lines(self):
        home, doc = self.company_currency_id, self.currency_id
        if not home.is_zero(sum(self.line_ids.mapped('balance'))):
            raise ValidationError(self.env._('The contract invoice is out of balance.'))
        if self.gt_fx_policy != 'apply':
            return
        for line in self.line_ids.filtered(lambda item: item.display_type == 'rounding'):
            if home.compare_amounts(line.balance, line.amount_currency * self.gt_fx_contract_rate):
                raise ValidationError(self.env._('Recompute cash rounding at the approved invoice rate.'))
        # Tax synchronization can distribute residual rounding across lines.
        # Check in both currencies with room for one rounding unit in each.
        tolerance = home.rounding + doc.rounding * self.gt_fx_contract_rate
        for line in self.line_ids.filtered(lambda l: l.display_type == 'product'):
            expected = line.amount_currency / self.invoice_currency_rate
            if (not math.isfinite(expected) or not math.isfinite(line.balance)
                    or abs(line.balance - expected) > tolerance
                    or doc.compare_amounts(line.amount_currency, self.direction_sign * line.price_subtotal)):
                raise ValidationError(self.env._(
                    'The journal items do not reflect the contract rate and invoice amounts. Review the draft.'))

    def _post(self, soft=True):
        protected = self.filtered('gt_fx_policy')
        if not protected:
            return super()._post(soft)
        protected.check_access('write')
        protected.lock_for_update()
        with self.env.cr.savepoint():
            for move in protected:
                move._fx_validate()
            posted = super(Move, self.with_context(_fx_post=POST))._post(soft).with_env(self.env)
            for move in posted & protected:
                move._fx_refresh(posting=True)
                move._fx_validate()
                move._fx_check_posted_lines()
                move._fx_log('refund' if move.move_type == 'out_refund' else 'posted')
            return posted

    def _reverse_moves(self, default_values_list=None, cancel=False):
        defaults = default_values_list or [{} for move in self]
        for move, vals in zip(self, defaults):
            if move.gt_fx_policy:
                vals['_fx_seed'] = move
        return super()._reverse_moves(defaults, cancel=cancel)


class Reversal(models.TransientModel):
    _inherit = 'account.move.reversal'

    def _modify_default_reverse_values(self, origin_move):
        vals = super()._modify_default_reverse_values(origin_move)
        if origin_move.gt_fx_policy:
            vals['_fx_seed'] = origin_move
        return vals


class MoveLine(models.Model):
    _inherit = 'account.move.line'

    def _fx_guard_links(self):
        for line in self.sudo():
            if line.move_id.gt_fx_policy and line.display_type == 'product':
                raise UserError(self.env._('Create contract invoice lines through Sales.'))
            if any(line.sale_line_ids.order_id.mapped('gt_fx_enabled')):
                raise UserError(self.env._('Contract sales lines cannot be reassigned.'))

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        if self.env.context.get('_fx_build') is not BUILD:
            lines._fx_guard_links()
        return lines

    def write(self, vals):
        if {'product_id', 'currency_id'}.intersection(vals):
            for line in self.sudo().filtered(lambda l: l.move_id.gt_fx_policy and l.display_type == 'product'):
                if any(vals[k] != line[k].id for k in {'product_id', 'currency_id'}.intersection(vals)):
                    raise UserError(self.env._('Keep the original product and currency on contract lines.'))
        if not {'move_id', 'sale_line_ids', 'display_type'}.intersection(vals):
            return super().write(vals)
        self._fx_guard_links()
        result = super().write(vals)
        self._fx_guard_links()
        return result

    @api.ondelete(at_uninstall=False)
    def _fx_unlink(self):
        self._fx_guard_links()


class SaleLine(models.Model):
    _inherit = 'sale.order.line'

    def _fx_guard_links(self):
        for line in self.sudo():
            if line.invoice_lines and (line.order_id.gt_fx_enabled or any(line.invoice_lines.move_id.mapped('gt_fx_policy'))):
                raise UserError(self.env._('Contract invoice links cannot be changed on sales lines.'))

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines._fx_guard_links()
        return lines

    def write(self, vals):
        if not {'order_id', 'invoice_lines', 'product_id'}.intersection(vals):
            return super().write(vals)
        self._fx_guard_links()
        result = super().write(vals)
        self._fx_guard_links()
        return result

    @api.ondelete(at_uninstall=False)
    def _fx_unlink(self):
        self._fx_guard_links()
