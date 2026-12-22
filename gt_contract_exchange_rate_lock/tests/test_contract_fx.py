from unittest.mock import patch

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from .common import FxCase


@tagged('post_install', '-at_install')
class TestContractFx(FxCase):
    def test_01_install(self):
        self.assertEqual(self.env.ref('base.module_gt_contract_exchange_rate_lock').state, 'installed')

    def test_02_foreign(self):
        self.assertEqual(self.order().gt_fx_state, 'draft')
        with self.assertRaises(ValidationError):
            self.order(price=self.local)

    def test_03_domestic(self):
        order = self.order('none', price=self.local)
        order.action_confirm()
        self.assertEqual(order.state, 'sale')

    def test_04_positive(self):
        order = self.order('none')
        order.write(dict(self.terms, gt_fx_contract_rate=0.00000123))
        self.assertEqual(order.gt_fx_contract_rate, 0.00000123)

    def test_05_zero(self):
        order = self.order()
        with self.assertRaises(ValidationError):
            order.write({'gt_fx_contract_rate': 0})

    def test_06_invalid(self):
        order = self.order()
        for rate in [-1, float('nan'), float('inf'), 1e-15, 1e300]:
            with self.assertRaises(ValidationError):
                order.write({'gt_fx_contract_rate': rate})

    def test_07_direction(self):
        order = self.order()
        self.assertEqual(order.gt_fx_contract_amount_company, 4250000)
        self.assertAlmostEqual(order.gt_fx_reference_rate, 86)
        self.assertEqual(order.gt_fx_variance_amount, 50000)
        self.assertAlmostEqual(order.gt_fx_variance_percent, 100 / 85, places=4)
        self.assertEqual(self.usd._convert(1, self.inr, self.a, self.day), 86)

    def test_08_inverse(self):
        move = self.env['account.move'].with_company(self.a).new(dict(
            move_type='out_invoice', company_id=self.a.id, currency_id=self.usd.id))
        self.assertAlmostEqual(move._get_expected_currency_rate_at(self.day), 1 / 86)

    def test_09_rounding(self):
        order = self.order()
        order.order_line.price_unit = 10.23
        order.gt_fx_contract_rate = 85.12345
        self.assertEqual(order.gt_fx_contract_amount_company, self.inr.round(10.23 * 85.12345))
        self.assertEqual(order.gt_fx_variance_amount, self.inr.round(
            order.gt_fx_reference_amount_company - order.gt_fx_contract_amount_company))

    def test_10_missing(self):
        order = self.order(price=self.other)
        order.gt_fx_contract_rate_date = '1900-01-01'
        self.assertFalse(order.gt_fx_reference_available)

    def test_11_submit(self):
        order = self.order('pending')
        self.assertEqual(order.gt_fx_submitted_by, self.sales)
        with self.assertRaises(UserError):
            order.gt_fx_contract_rate = 99
        order.action_fx_withdraw()
        self.assertEqual(order.gt_fx_state, 'draft')
        order.gt_fx_reference = ' '
        with self.assertRaises(ValidationError):
            order.action_fx_submit()

    def test_12_submit_denied(self):
        order = self.order()
        with self.assertRaises(AccessError):
            order.with_user(self.normal).action_fx_submit()

    def test_13_approve(self):
        self.assertEqual(self.order('approved').gt_fx_approved_by, self.finance)

    def test_14_review_denied(self):
        order = self.order('pending')
        with self.assertRaises(AccessError):
            order.action_fx_approve()
        with self.assertRaises(AccessError):
            order.with_user(self.own).action_fx_reject()

    def test_15_self(self):
        order = self.order().with_user(self.both)
        order.action_fx_submit()
        with self.assertRaises(AccessError):
            order.action_fx_approve()

    def wizard(self, order, reason):
        action = self.review(order).action_fx_reject()
        wizard = self.env[action['res_model']].with_user(self.finance).browse(action['res_id'])
        wizard.reason = reason
        return wizard

    def test_16_reason(self):
        wizard = self.wizard(self.order('pending'), '  ')
        with self.assertRaises(ValidationError):
            wizard.action_reject()

    def test_17_revision(self):
        order = self.order('pending')
        self.wizard(order, 'Expired').action_reject()
        self.assertEqual(order.gt_fx_rejection_reason, 'Expired')
        order.action_fx_revise()
        order.action_fx_submit()
        self.assertEqual(order.gt_fx_state, 'pending')

    def test_18_unapproved(self):
        order = self.order('pending')
        with self.assertRaises(UserError):
            order.action_confirm()

    def test_19_lock(self):
        orders = self.order('approved') | self.order('approved')
        orders.action_confirm()
        self.assertEqual(orders.mapped('gt_fx_state'), ['locked', 'locked'])

    def test_20_rollback(self):
        order = self.order('approved')
        with patch.object(type(order), '_action_confirm', side_effect=UserError('Standard failure')):
            with self.assertRaisesRegex(UserError, 'Standard failure'):
                order.action_confirm()
        self.assertEqual(order.state, 'draft')
        self.assertEqual(order.gt_fx_state, 'approved')
        self.assertFalse(self.audit.search_count([('order_id', '=', order.id), ('event_type', '=', 'locked')]))

    def test_21_locked(self):
        order = self.order('locked')
        for vals in [dict(gt_fx_contract_rate=88), dict(gt_fx_enabled=False),
                     dict(pricelist_id=self.other.id), dict(currency_id=self.eur.id)]:
            with self.assertRaises(UserError):
                order.write(vals)
        with self.assertRaises(UserError):
            self.foreign.currency_id = self.eur

    def test_22_invalidate(self):
        for vals in [dict(gt_fx_contract_rate=87), dict(gt_fx_reference='new'),
                     dict(gt_fx_contract_rate_date='2029-01-01'),
                     dict(partner_id=self.normal.partner_id.id), dict(pricelist_id=self.other.id)]:
            order = self.order('approved')
            order.write(vals)
            self.assertEqual(order.gt_fx_state, 'draft')
            self.assertFalse(order.gt_fx_approved_by)

    def test_23_forgery(self):
        order = self.order().with_context(_fx_confirm=True)
        with self.assertRaises(AccessError):
            order.write({'gt_fx_state': 'approved'})
        with self.assertRaises(UserError):
            order.write({'state': 'sale'})

    def test_24_create(self):
        model = self.env['sale.order'].with_company(self.a)
        with self.assertRaises(AccessError):
            model.create(dict(self.values(), gt_fx_approved_by=self.finance.id))
        self.assertEqual(model.with_context(default_gt_fx_state='locked').create(self.values()).gt_fx_state, 'none')

    def test_25_history(self):
        order = self.order('approved')
        history = self.audit.with_user(self.sales).search(order.action_fx_history()['domain'])
        self.assertEqual(len(history), 3)
        with self.assertRaises(AccessError):
            history.write({'reason': 'fake'})
        with self.assertRaises(AccessError):
            history.unlink()
        self.assertFalse(history.with_user(self.own).search([('id', 'in', history.ids)]))
        with self.assertRaises(AccessError):
            history.with_user(self.own).read(['reason'])

    def test_26_fake_history(self):
        with self.assertRaises(AccessError):
            self.audit.with_user(self.finance).create({'event_type': 'approved'})

    def test_27_isolation(self):
        order = self.order('pending', self.b)
        self.assertAlmostEqual(order.gt_fx_reference_rate, 0.9)
        self.assertFalse(self.audit.with_user(self.finance).search([('order_id', '=', order.id)]))
        with self.assertRaises(AccessError):
            order.with_user(self.finance).with_context(allowed_company_ids=[self.a.id]).action_fx_history()
        self.review(order, self.both).action_fx_approve()
        self.assertEqual(order.with_company(self.a).gt_fx_approved_company_currency_id, self.eur)

    def test_28_cross_company(self):
        order = self.order('pending', self.b)
        with self.assertRaises(AccessError):
            order.with_user(self.finance).with_context(allowed_company_ids=[self.a.id]).action_fx_approve()

    def test_29_copy(self):
        copy = self.order('locked').copy()
        self.assertEqual(copy.gt_fx_state, 'none')
        self.assertFalse(copy.gt_fx_enabled or copy.gt_fx_locked_at or copy.gt_fx_approved_by)

    def test_30_totals(self):
        order = self.order('none')
        before = (order.amount_total, order.amount_tax, order.order_line.price_unit)
        order.write(self.terms)
        order.action_fx_submit()
        self.review(order).action_fx_approve()
        order.action_confirm()
        self.assertEqual(before, (order.amount_total, order.amount_tax, order.order_line.price_unit))

    def test_31_standard(self):
        order = self.order('none').with_user(self.normal)
        order.action_confirm()
        self.assertEqual(order.gt_fx_state, 'none')

    def test_32_serialization(self):
        order = self.order('pending')
        with patch.object(type(order), 'lock_for_update', side_effect=UserError('Busy')):
            with self.assertRaisesRegex(UserError, 'Busy'):
                self.review(order).action_fx_approve()
        self.assertEqual(order.gt_fx_state, 'pending')

    def test_33_policy(self):
        order = self.order('approved')
        with self.assertRaises(AccessError):
            self.a.with_user(self.finance).gt_fx_policy = 'apply'
        self.a.gt_fx_policy = 'apply'
        order.action_confirm()
        self.assertEqual(order.gt_fx_approved_policy, 'reference')
        self.assertEqual(self.b.gt_fx_policy, 'reference')

    def test_34_disable(self):
        order = self.order('locked')
        self.a.gt_fx_enabled = False
        with self.assertRaises(UserError):
            order.gt_fx_contract_rate = 90

    def test_35_cancel(self):
        order = self.order('locked')
        order.with_context(disable_cancel_warning=True).action_cancel()
        self.assertEqual(order.state, 'cancel')
        self.assertEqual(order.gt_fx_approved_rate, 85)
        with self.assertRaises(UserError):
            order.action_draft()

    def test_36_company_currency(self):
        order = self.order('approved')
        self.a.currency_id = self.eur
        self.assertEqual(order.gt_fx_state, 'draft')
        self.assertFalse(order.gt_fx_approved_currency_id)

    def test_37_parity(self):
        self.env['res.currency.rate'].create(dict(
            company_id=self.a.id, name='2030-05-01', currency_id=self.eur.id, rate=1))
        order = self.order(price=self.other)
        self.assertTrue(order.gt_fx_reference_available)
        self.assertEqual(order.gt_fx_reference_rate, 1)

    def test_38_inactive(self):
        currency = self.env.ref('base.JPY')
        currency.active = True
        price = self.env['product.pricelist'].create(dict(
            name='Temporary JPY', currency_id=currency.id, company_id=False))
        order = self.order(price=price)
        currency.active = False
        with self.assertRaises(ValidationError):
            order.action_fx_submit()

    def test_39_policy_enabled(self):
        self.a.gt_fx_policy = 'apply'
        order = self.order('approved')
        self.a.gt_fx_enabled = False
        order.action_confirm()
        self.assertEqual(order.gt_fx_approved_policy, 'apply')
        self.assertEqual(order.gt_fx_state, 'locked')

    def test_review_revision_and_wizard(self):
        order = self.order('pending')
        stale = self.review(order)
        wizard = self.wizard(order, 'Update rate')
        with self.assertRaises(AccessError):
            wizard.order_id = self.order('pending')
        with self.assertRaises(AccessError):
            wizard.with_user(self.normal).action_reject()
        with self.assertRaises(AccessError):
            wizard.create({'order_id': order.id})
        order.action_fx_withdraw()
        order.gt_fx_contract_rate = 91
        order.action_fx_submit()
        for action in [stale.action_fx_approve, wizard.action_reject]:
            with self.assertRaises(UserError):
                action()
        latest = self.review(order)
        self.a.gt_fx_policy = 'apply'
        with self.assertRaises(UserError):
            latest.action_fx_approve()
        wizard = self.wizard(order, 'Check date')
        wizard.action_reject()
        with self.assertRaises(UserError):
            wizard.action_reject()
        order.action_fx_revise()
        order.gt_fx_reference = 'Updated terms'
        order.action_fx_submit()
        self.review(order).action_fx_approve()
        order.action_confirm()
        self.assertEqual(order.gt_fx_approved_rate, 91)
        events = self.audit.search(order.action_fx_history()['domain'], order='id')
        self.assertEqual(events.mapped('event_type'), [
            'created', 'submitted', 'withdrawn', 'changed', 'submitted', 'rejected',
            'revised', 'changed', 'submitted', 'approved', 'locked'])

    def test_history_scope(self):
        order = self.order('locked')
        with self.assertRaises(AccessError):
            order.with_user(self.normal).action_fx_history()
        events = self.audit.with_user(self.sales).search(order.action_fx_history()['domain'])
        self.assertEqual(order.gt_fx_audit_count, len(events))
        with self.assertRaises(AccessError):
            events[:1].copy()
        with self.assertRaises(AccessError):
            order.with_user(self.normal).write({'gt_fx_approved_by': self.normal.id})
        with self.assertRaises(AccessError):
            order.with_user(self.finance).with_context(allowed_company_ids=self.b.ids).action_fx_history()
        try:
            result = events.load(['event_type', 'order_id/.id'], [['approved', str(order.id)]])
        except AccessError:
            return
        self.assertFalse(result['ids'])
