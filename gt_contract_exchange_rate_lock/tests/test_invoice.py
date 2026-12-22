from datetime import date

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tests.common import new_test_user

from .common import FxCase


@tagged('post_install', '-at_install')
class TestInvoiceFx(FxCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.a.country_id = cls.env.ref('base.us')
        cls.env['account.chart.template'].try_loading('generic_coa', cls.a)
        cls.a.currency_id = cls.inr
        cls.a.gt_fx_policy = 'apply'
        cls.book = new_test_user(cls.env, 'fx_book', groups='account.group_account_manager',
                                 company_id=cls.a.id, company_ids=[Command.set(cls.a.ids)])
        cls.first = date(2025, 5, 2)
        cls.second = date(2025, 5, 4)
        cls.env['res.currency.rate'].create([
            dict(currency_id=cls.usd.id, company_id=cls.a.id, name=date(2025, 5, day), rate=1 / value)
            for day, value in [(1, 87), (3, 83), (5, 88)]])
        cls.product.taxes_id = [Command.clear()]

    def contract(self, qty=1, price=50000, tax=None, rate=85, **extra):
        order = self.order()
        order.write(dict(gt_fx_contract_rate=rate, **extra))
        order.order_line.write(dict(product_uom_qty=qty, price_unit=price,
                                    tax_ids=[Command.set(tax.ids if tax else [])]))
        order.action_fx_submit()
        order.with_user(self.finance).action_fx_approve()
        order.action_confirm()
        return order

    def invoice(self, order=None, day=None, final=False):
        moves = (order or self.contract())._create_invoices(final=final).with_user(self.book).with_company(self.a)
        moves.invoice_date = day or self.first
        return moves

    def balanced(self, move, amount):
        self.assertEqual(move.state, 'posted')
        self.assertTrue(self.inr.is_zero(sum(move.line_ids.mapped('balance'))))
        self.assertEqual(sum(move.line_ids.filtered(lambda l: l.display_type == 'payment_term').mapped('balance')), amount)

    def test_dataset(self):
        order = self.contract(5, 10000)
        a = self.invoice(order)
        a.invoice_line_ids.quantity = 2
        a.write(dict(gt_fx_bank_rate=86.5, gt_fx_bank_date=self.first))
        a.action_post()
        self.assertEqual(a.invoice_currency_rate, 1 / 85)
        self.assertEqual(a.invoice_line_ids.price_unit, 10000)
        self.assertEqual(a.invoice_line_ids.balance, -1700000)
        self.assertEqual(a.invoice_line_ids.amount_currency, -20000)
        self.balanced(a, 1700000)
        self.assertEqual((a.amount_total, a.gt_fx_contract_amount_company, a.gt_fx_reference_amount_company,
                          a.gt_fx_variance_amount, a.gt_fx_bank_amount_company, a.gt_fx_bank_variance_amount),
                         (20000, 1700000, 1740000, 40000, 1730000, 30000))
        self.assertEqual(order.order_line.qty_to_invoice, 3)
        b = self.invoice(order, self.second)
        b.action_post()
        self.balanced(b, 2550000)
        self.assertEqual((b.amount_total, b.gt_fx_contract_amount_company, b.gt_fx_reference_amount_company,
                          b.gt_fx_variance_amount), (30000, 2550000, 2490000, -60000))
        self.assertEqual(a.gt_fx_contract_amount_company + b.gt_fx_contract_amount_company, 4250000)
        self.assertEqual(a.gt_fx_variance_amount + b.gt_fx_variance_amount, -20000)
        with self.assertRaises(UserError):
            self.invoice(order)
        credit = a._reverse_moves([dict(invoice_date=self.second, date=self.second)])
        credit.invoice_line_ids.quantity = 0.5
        credit.action_post()
        self.balanced(credit, -425000)
        self.assertEqual(credit.gt_fx_contract_amount_company, 425000)
        self.assertEqual(credit.gt_fx_variance_amount, -10000)
        self.assertEqual(a.amount_total, 20000)
