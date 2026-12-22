import math
from uuid import uuid4

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from .contract_fx_audit import DIGITS, STATES
from .quote import BANK
from .res_company import POLICY

USER = 'gt_contract_exchange_rate_lock.group_user'
APPROVER = 'gt_contract_exchange_rate_lock.group_approver'
TERMS = {'gt_fx_contract_rate', 'gt_fx_contract_rate_date', 'gt_fx_reference', 'gt_fx_approval_note'}
IDENTITY = {'partner_invoice_id', 'partner_id', 'company_id', 'currency_id', 'pricelist_id'}
CONFIRM = object()


def validate_rate(env, rate):
    try:
        number = float(rate)
    except (ValueError, TypeError, OverflowError):
        number = 0
    if not math.isfinite(number) or not 1e-12 <= number < 1e15:
        raise ValidationError(env._('Enter a positive, finite rate representable with 12 decimal places.'))


class SaleOrder(models.Model):
    _name = 'sale.order'
    _inherit = ['sale.order', 'gt.fx.quote.mixin']

    def _get_invoice_grouping_keys(self):
        return super()._get_invoice_grouping_keys() + ['_fx_group']

    def _prepare_invoice(self):
        vals = super()._prepare_invoice()
        vals['_fx_group'] = ()
        if self.gt_fx_enabled:
            self.check_access('read')
            self.lock_for_update()
            if self.gt_fx_state != 'locked' or self.state != 'sale':
                raise UserError(self.env._('Confirm the approved contract before invoicing.'))
            vals['_fx_group'] = (self.gt_fx_approved_policy, self.gt_fx_approved_rate,
                                 self.gt_fx_approved_company_currency_id.id)
            vals['_fx_seed'] = self
        return vals

    gt_fx_enabled = fields.Boolean('Use Contract Rate', copy=False, groups='base.group_user')
    gt_fx_available = fields.Boolean(related='company_id.gt_fx_enabled', groups='base.group_user')
    gt_fx_company_currency_id = fields.Many2one(related='company_id.currency_id', string='Contract Company Currency', groups='base.group_user')
    gt_fx_policy = fields.Selection(related='company_id.gt_fx_policy', groups='base.group_user')
    gt_fx_state = fields.Selection(STATES, string='Rate Status', default='none', required=True,
                                   readonly=True, copy=False, index=True, groups='base.group_user')
    gt_fx_contract_rate = fields.Float('Proposed Rate', digits=DIGITS, copy=False, groups='base.group_user')
    gt_fx_contract_rate_date = fields.Date('Rate Date', copy=False, groups='base.group_user')
    gt_fx_reference = fields.Char('Contract Reference', copy=False, groups='base.group_user')
    gt_fx_approval_note = fields.Text('Proposal Note', copy=False, groups='base.group_user')
    gt_fx_revision = fields.Char(readonly=True, copy=False, groups='base.group_user')
    gt_fx_submitted_by = fields.Many2one('res.users', 'Submitted By', readonly=True, copy=False, groups='base.group_user')
    gt_fx_submitted_at = fields.Datetime('Submitted At', readonly=True, copy=False, groups='base.group_user')
    gt_fx_approved_by = fields.Many2one('res.users', 'Approved By', readonly=True, copy=False, groups='base.group_user')
    gt_fx_approved_at = fields.Datetime('Approved At', readonly=True, copy=False, groups='base.group_user')
    gt_fx_rejection_reason = fields.Text('Rejection Reason', readonly=True, copy=False, groups='base.group_user')
    gt_fx_locked_by = fields.Many2one('res.users', 'Locked By', readonly=True, copy=False, groups='base.group_user')
    gt_fx_locked_at = fields.Datetime('Locked At', readonly=True, copy=False, groups='base.group_user')
    gt_fx_approved_rate = fields.Float('Approved Rate', digits=DIGITS, readonly=True, copy=False, groups='base.group_user')
    gt_fx_approved_currency_id = fields.Many2one('res.currency', readonly=True, copy=False, groups='base.group_user')
    gt_fx_approved_company_currency_id = fields.Many2one('res.currency', readonly=True, copy=False, groups='base.group_user')
    gt_fx_approved_company_id = fields.Many2one('res.company', readonly=True, copy=False, groups='base.group_user')
    gt_fx_approved_partner_id = fields.Many2one('res.partner', readonly=True, copy=False, groups='base.group_user')
    gt_fx_approved_rate_date = fields.Date(readonly=True, copy=False, groups='base.group_user')
    gt_fx_approved_reference = fields.Char(readonly=True, copy=False, groups='base.group_user')
    gt_fx_approved_policy = fields.Selection(POLICY, 'Agreed Accounting Policy', readonly=True, copy=False, groups='base.group_user')
    gt_fx_contract_amount_company = fields.Monetary('Contract Equivalent', compute='_compute_fx',
                                                    currency_field='gt_fx_company_currency_id', groups='base.group_user')
    gt_fx_reference_rate = fields.Float('Reference Rate', compute='_compute_fx', digits=DIGITS, groups='base.group_user')
    gt_fx_reference_rate_date = fields.Date('Reference Date', compute='_compute_fx', groups='base.group_user')
    gt_fx_reference_available = fields.Boolean(compute='_compute_fx', groups='base.group_user')
    gt_fx_reference_amount_company = fields.Monetary('Reference Equivalent', compute='_compute_fx',
                                                     currency_field='gt_fx_company_currency_id', groups='base.group_user')
    gt_fx_variance_amount = fields.Monetary('Reference Variance', compute='_compute_fx',
                                           currency_field='gt_fx_company_currency_id', groups='base.group_user')
    gt_fx_variance_percent = fields.Float('Variance (%)', compute='_compute_fx', digits=(20, 4), groups='base.group_user')
    gt_fx_audit_count = fields.Integer(compute='_compute_audit_count', groups=USER + ',' + APPROVER)

    @api.depends_context('uid', 'company')
    def _compute_audit_count(self):
        counts = dict((order.id, count) for order, count in self.env['gt.contract.fx.audit']._read_group(
            [('order_id', 'in', self.ids)], ['order_id'], ['__count']))

        for order in self:
            order.gt_fx_audit_count = counts.get(order.id, 0)

    @api.depends('amount_total', 'company_id.currency_id', 'currency_id', 'gt_fx_contract_rate',
                 'gt_fx_contract_rate_date', 'gt_fx_enabled')
    def _compute_fx(self):
        for order in self:
            home = order.company_id.currency_id
            doc = order.currency_id
            date = order.gt_fx_contract_rate_date
            rate = order.gt_fx_contract_rate if order.gt_fx_enabled else 0
            ref = equivalent = comparison = 0
            effective = False
            if home and doc and home != doc and rate > 0:
                equivalent = home.round(order.amount_total * rate)
                if date and order.company_id:
                    # Native fallback can return 1 or the earliest future quote.
                    rates = self.env['res.currency']._get_rates(order.company_id, date)
                    effective = rates[doc.id][1]
                    if (doc.active and home.active and effective and effective <= date
                            and (not rates[home.id][1] or rates[home.id][1] <= date)):
                        ref = doc._get_conversion_rate(doc, home, order.company_id, date)
                        comparison = home.round(order.amount_total * ref)
            order.gt_fx_contract_amount_company = equivalent
            order.gt_fx_reference_available = bool(ref)
            order.gt_fx_reference_rate = ref
            order.gt_fx_reference_rate_date = effective if ref else False
            order.gt_fx_reference_amount_company = comparison
            order.gt_fx_variance_amount = home.round(comparison - equivalent) if ref else 0
            order.gt_fx_variance_percent = (ref - rate) / rate * 100 if ref else 0

    def _fx_guard(self, group=None):
        self.check_access('write')
        if group and not self.env.user.has_group(group):
            raise AccessError(self.env._('Your role cannot perform this contract action.'))
        self.lock_for_update()
        if self.company_id - self.env.companies:
            raise AccessError(self.env._('Select the order company first.'))

    def _validate_terms(self, complete=True):
        self.ensure_one()
        doc, home = self.currency_id, self.company_id.currency_id
        validate_rate(self.env, self.gt_fx_contract_rate)
        if not doc.active or not home.active or doc == home or (
                self.pricelist_id and self.pricelist_id.currency_id != doc):
            raise ValidationError(self.env._('Choose an active foreign currency matching the pricelist.'))
        if not math.isfinite(self.gt_fx_contract_rate * self.amount_total):
            raise ValidationError(self.env._('Contract equivalent exceeds supported precision.'))
        if complete and (not self.gt_fx_contract_rate_date or not (self.gt_fx_reference or '').strip()):
            raise ValidationError(self.env._('A rate date and contract reference are required.'))

    def _snapshot(self):
        return dict(gt_fx_approved_company_id=self.company_id.id,
                    gt_fx_approved_partner_id=self.partner_id.id,
                    gt_fx_approved_currency_id=self.currency_id.id,
                    gt_fx_approved_company_currency_id=self.company_id.currency_id.id,
                    gt_fx_approved_rate=self.gt_fx_contract_rate,
                    gt_fx_approved_rate_date=self.gt_fx_contract_rate_date,
                    gt_fx_approved_reference=self.gt_fx_reference)

    def _transition(self, event, state, values=None, previous=None):
        old_state = self.gt_fx_state
        old_rate = self.gt_fx_contract_rate if previous is None else previous
        super(SaleOrder, self).write(dict(values or {}, gt_fx_state=state))
        self.env['gt.contract.fx.audit']._record_event(dict(
            order_id=self.id, company_id=self.company_id.id, actor_id=self.env.uid,
            event_datetime=fields.Datetime.now(), event_type=event,
            previous_state=old_state, new_state=state, previous_rate=old_rate,
            new_rate=self.gt_fx_contract_rate, currency_id=self.currency_id.id,
            company_currency_id=self.company_id.currency_id.id, partner_id=self.partner_id.id,
            rate_date=self.gt_fx_contract_rate_date, contract_reference=self.gt_fx_reference,
            policy_snapshot=self.gt_fx_approved_policy or self.company_id.gt_fx_policy,
            reason=self.gt_fx_rejection_reason or self.gt_fx_approval_note))
        self.invalidate_recordset(['gt_fx_audit_count'])
        self.message_post(body=self.env._('Contract rate: %s', dict(STATES)[state]),
                          subtype_xmlid='mail.mt_note')

    def _require_stage(self, stage):
        if self.gt_fx_state != stage or self.state not in ('draft', 'sent'):
            raise UserError(self.env._('This contract action is unavailable at the current stage.'))

    def action_fx_submit(self):
        self._fx_guard(USER)
        for order in self:
            order._require_stage('draft')
            order._validate_terms()
            if not order.company_id.gt_fx_enabled:
                raise UserError(self.env._('Contract rates are disabled.'))
            order._transition('submitted', 'pending', dict(
                gt_fx_revision=uuid4().hex, gt_fx_submitted_by=self.env.uid, gt_fx_submitted_at=fields.Datetime.now()))

    def action_fx_withdraw(self):
        self._fx_guard(USER)
        for order in self:
            order._require_stage('pending')
            order._transition('withdrawn', 'draft')

    def action_fx_revise(self):
        self._fx_guard(USER)
        for order in self:
            if order.gt_fx_state == 'approved':
                order._invalidate_approval()
            else:
                order._require_stage('rejected')
                order._transition('revised', 'draft', {'gt_fx_rejection_reason': False})

    def _invalidate_approval(self, previous=None):
        self._require_stage('approved')
        clear = dict.fromkeys(self._snapshot(), False)
        clear.update(gt_fx_approved_by=False, gt_fx_approved_at=False, gt_fx_approved_policy=False)
        self._transition('invalidated', 'draft', clear, previous)

    def _review(self):
        self.ensure_one()
        self._fx_guard(APPROVER)
        for order in self:
            order._require_stage('pending')
            if order.gt_fx_submitted_by == self.env.user:
                raise AccessError(self.env._('You cannot review a proposal you submitted.'))
            if (self.env.context.get('fx_revision') != order.gt_fx_revision
                    or self.env.context.get('fx_policy') != order.gt_fx_policy):
                raise UserError(self.env._('The proposal or accounting policy changed. Reload before reviewing.'))

    def action_fx_approve(self):
        self._review()
        for order in self:
            order._validate_terms()
            if not order.company_id.gt_fx_enabled:
                raise UserError(self.env._('Contract rates are disabled.'))
            order._transition('approved', 'approved', dict(
                order._snapshot(), gt_fx_approved_policy=order.company_id.gt_fx_policy,
                gt_fx_approved_by=self.env.uid, gt_fx_approved_at=fields.Datetime.now()))

    def action_fx_reject(self):
        self.ensure_one()
        self._review()
        wizard = self.env['gt.contract.fx.rejection']._open_for(self)
        return dict(type='ir.actions.act_window', res_model=wizard._name, res_id=wizard.id,
                    name=self.env._('Reject Rate'), view_mode='form', target='new')

    def _reject_rate(self, reason):
        self.ensure_one()
        self._review()
        if len((reason or '').strip()) < 3:
            raise ValidationError(self.env._('Explain why the rate was rejected.'))
        self._transition('rejected', 'rejected', {'gt_fx_rejection_reason': reason.strip()})

    def action_fx_history(self):
        self.ensure_one()
        self.check_access('read')
        self.env['gt.contract.fx.audit'].check_access('read')
        return dict(type='ir.actions.act_window', name=self.env._('Contract Rate History'),
                    res_model='gt.contract.fx.audit', view_mode='list,form',
                    domain=[('order_id', '=', self.id)])

    @api.model
    def default_get(self, names):
        defaults = super().default_get(names)
        for key in list(defaults):
            if key.startswith('gt_fx_'):
                defaults.pop(key)
        if 'gt_fx_state' in names:
            defaults['gt_fx_state'] = 'none'
        return defaults

    @api.model
    def _check_input(self, vals):
        keys = {k for k in vals if k.startswith('gt_fx_')}
        if keys - TERMS - {'gt_fx_enabled'}:
            raise AccessError(self.env._('Contract metadata is managed by the approval workflow.'))
        if 'gt_fx_contract_rate' in vals and (vals['gt_fx_contract_rate'] or vals.get('gt_fx_enabled')):
            validate_rate(self.env, vals['gt_fx_contract_rate'])
        return keys

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._check_input(vals)
            if not vals.get('gt_fx_enabled') and any(vals.get(k) for k in TERMS):
                raise ValidationError(self.env._('Enable contract rates before proposing terms.'))
        orders = super().create(vals_list)
        enabled = orders.filtered('gt_fx_enabled')
        if enabled:
            enabled._fx_guard(USER)
            for order in enabled:
                order._start_proposal()
        return orders

    def _start_proposal(self):
        self._require_stage('none')
        if not self.company_id.gt_fx_enabled:
            raise UserError(self.env._('Contract rates are disabled.'))
        self._validate_terms(False)
        self._transition('created', 'draft', previous=0)

    def write(self, vals):
        if BANK.intersection(vals):
            changes = self._quote_changes(vals, USER)
            result = super().write({key: vals[key] for key in BANK.intersection(vals)})
            for order in self:
                order._log_quote(changes[order.id])
            vals = {key: val for key, val in vals.items() if key not in BANK}
            if not vals:
                return result
        keys = self._check_input(vals)
        if not keys and not (IDENTITY | {'state'}).intersection(vals):
            return super().write(vals)
        if not keys and not any(self.mapped('gt_fx_enabled')):
            return super().write(vals)
        self._fx_guard(USER if keys else None)
        changes = {}
        for order in self:
            if not order.gt_fx_enabled and not vals.get('gt_fx_enabled'):
                if any(vals.get(k) for k in TERMS):
                    raise ValidationError(self.env._('Enable contract rates first.'))
                continue
            state = vals.get('state', order.state)
            if order.gt_fx_state == 'locked':
                if state not in ('sale', 'cancel') or (order.state == 'cancel' and state != 'cancel'):
                    raise UserError(self.env._('Duplicate the order to replace a locked contract.'))
            elif state == 'sale' and self.env.context.get('_fx_confirm') is not CONFIRM:
                raise UserError(self.env._('Use Confirm to lock the approved rate.'))
            changed = {k for k in keys | IDENTITY.intersection(vals)
                       if order._fields[k].convert_to_write(order[k], order) != vals[k]}
            if not changed:
                continue
            if 'gt_fx_contract_rate' in changed and vals.get('gt_fx_enabled', True):
                validate_rate(self.env, vals['gt_fx_contract_rate'])
            if order.gt_fx_state in ('locked', 'pending', 'rejected') or order.state not in ('draft', 'sent'):
                raise UserError(self.env._('Contract terms are protected. Withdraw or revise when available.'))
            if not vals.get('gt_fx_enabled', True) and order.gt_fx_state != 'draft':
                raise UserError(self.env._('Only draft proposals can be disabled.'))
            changes[order.id] = order.gt_fx_contract_rate

        result = super().write(vals)
        for order in self.browse(list(changes)):
            old = changes[order.id]
            if order.company_id not in self.env.companies:
                raise AccessError(self.env._('Unauthorized contract company.'))
            if not order.gt_fx_enabled:
                order._transition('disabled', 'none', dict.fromkeys(TERMS, False), old)
            elif order.gt_fx_state == 'none':
                order._start_proposal()
            else:
                # A partner switch can select a domestic pricelist. Discard
                # approval immediately, then require eligibility on submission.
                if 'gt_fx_contract_rate' in vals:
                    order._validate_terms(False)
                if order.gt_fx_state == 'approved':
                    order._invalidate_approval(old)
                else:
                    order._transition('changed', 'draft', previous=old)
        return result

    def _log_quote(self, reason):
        self.env['gt.contract.fx.audit']._record_event(dict(
            order_id=self.id, company_id=self.company_id.id, actor_id=self.env.uid,
            event_datetime=fields.Datetime.now(), event_type='quote', reason=reason,
            currency_id=self.currency_id.id, company_currency_id=self.company_id.currency_id.id,
            contract_reference=self.gt_fx_approved_reference, new_rate=self.gt_fx_approved_rate,
            policy_snapshot=self.gt_fx_approved_policy))
        self.invalidate_recordset(['gt_fx_audit_count'])

    @api.ondelete(at_uninstall=False)
    def _check_rate_history(self):
        if self.env['gt.contract.fx.audit'].sudo().search_count([('order_id', 'in', self.ids)], limit=1):
            raise UserError(self.env._('Cancel orders with contract history to retain the approval record.'))

    def action_confirm(self):
        enabled = self.filtered('gt_fx_enabled')
        if not enabled:
            return super().action_confirm()
        enabled._fx_guard()
        with self.env.cr.savepoint():
            for order in enabled:
                order._require_stage('approved')
                order._validate_terms()
                if not (order.gt_fx_approved_by and order.gt_fx_approved_at
                        and order.gt_fx_approved_policy and order.gt_fx_submitted_by
                        and order.gt_fx_approved_by != order.gt_fx_submitted_by
                        and all(order._fields[k].convert_to_write(order[k], order) == v
                                for k, v in order._snapshot().items())):
                    raise UserError(self.env._('Contract approval no longer matches this quotation.'))
            result = super(SaleOrder, self.with_context(_fx_confirm=CONFIRM)).action_confirm()
            for order in enabled:
                if order.state != 'sale' or order.gt_fx_state != 'approved':
                    raise UserError(self.env._('Contract confirmation did not finish.'))
                order._transition('locked', 'locked', dict(
                    gt_fx_locked_by=self.env.uid, gt_fx_locked_at=fields.Datetime.now()))
        return result


class Pricelist(models.Model):
    _inherit = 'product.pricelist'

    def write(self, vals):
        if 'currency_id' in vals:
            self.check_access('write')
            changed = self.filtered(lambda p: p.currency_id.id != vals['currency_id'])
            if changed:
                changed.lock_for_update()
                if self.env['sale.order'].sudo().search_count([
                        ('pricelist_id', 'in', changed.ids), ('gt_fx_enabled', '=', True)], limit=1):
                    raise UserError(self.env._('Use a new pricelist for a different contract currency.'))
        return super().write(vals)
