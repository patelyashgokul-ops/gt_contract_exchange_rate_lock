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
        cls.book = new_test_user(cls.env, 'fx_book', context={'no_reset_password': True}, groups='account.group_account_manager',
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
        self.review(order).action_fx_approve()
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
        self.assertEqual(a.gt_fx_reference_amount_company + b.gt_fx_reference_amount_company, 4230000)
        self.assertAlmostEqual(a.gt_fx_variance_percent, 100 * 2 / 85, places=4)
        self.assertAlmostEqual(b.gt_fx_variance_percent, -100 * 2 / 85, places=4)
        self.assertEqual(a.gt_fx_variance_amount + b.gt_fx_variance_amount, -20000)
        with self.assertRaises(UserError):
            self.invoice(order)
        credit = a._reverse_moves([dict(invoice_date=self.second, date=self.second)])
        credit.invoice_line_ids.quantity = 0.5
        credit.action_post()
        self.balanced(credit, -425000)
        self.assertEqual(credit.gt_fx_contract_amount_company, 425000)
        self.assertEqual(a.gt_fx_contract_amount_company - credit.gt_fx_contract_amount_company, 1275000)
        self.assertEqual(credit.gt_fx_variance_amount, -10000)
        self.assertEqual(a.amount_total, 20000)

    def tax(self):
        return self.env['account.tax'].with_company(self.a).create(dict(
            name='Export 10', amount=10, amount_type='percent', type_tax_use='sale'))

    def test_advances(self):
        for tax in [None, self.tax()]:
            with self.subTest(taxed=bool(tax)):
                order = self.contract(tax=tax)
                total = 55000 if tax else 50000
                for method, expected in [('percentage', total / 5), ('fixed', 5000)]:
                    wizard = order.env['sale.advance.payment.inv'].create(dict(
                        sale_order_ids=[Command.set(order.ids)], advance_payment_method=method,
                        amount=20, fixed_amount=5000))
                    dp = wizard._create_invoices(order).with_user(self.book)
                    dp.invoice_date = self.first
                    dp.action_post()
                    self.assertEqual(dp.amount_total, expected)
                    self.assertEqual(dp.gt_fx_contract_rate, 85)
                    self.balanced(dp, expected * 85)
                    self.settle(dp)
                    self.assertEqual(dp.amount_tax, self.usd.round(expected / 11) if tax else 0)
                final = self.invoice(order, self.second, True)
                final.action_post()
                self.assertEqual(final.amount_total, total * .8 - 5000)
                self.balanced(final, final.amount_total * 85)
                self.settle(final)

    def test_grouping(self):
        orders = self.contract() | self.contract(gt_fx_reference='SECOND')
        orders |= self.contract(rate=85.00000001) | self.contract(rate=87)
        self.a.gt_fx_policy = 'reference'
        orders |= self.contract()
        ordinary = self.order('none')
        ordinary.action_confirm()
        moves = self.invoice(orders | ordinary)
        self.assertEqual(len(moves), 5)
        grouped = moves.filtered(lambda m: len(m._fx_sources()) == 2)
        self.assertEqual(grouped.amount_total, 100000)
        moves.action_post()
        self.balanced(grouped, 8500000)
        self.assertEqual({a['reference'] for a in grouped.sudo().gt_fx_provenance}, {'SECOND', 'EXP-161'})
        self.assertFalse(moves.filtered(lambda m: ordinary in m._fx_sources()).gt_fx_policy)
        self.assertEqual(len(moves.filtered(lambda m: m.gt_fx_policy == 'reference')), 1)

    def test_payments(self):
        move = self.invoice()
        move.action_post()
        bank = self.env['account.journal'].with_company(self.a).search([
            ('company_id', '=', self.a.id), ('type', '=', 'bank')], limit=1)
        method = bank.inbound_payment_method_line_ids[:1]
        method.payment_account_id = bank.default_account_id
        for amount in (20000, 30000):
            pay = move.env['account.payment.register'].with_context(
                active_model='account.move', active_ids=move.ids).create(dict(
                    payment_date=date(2025, 5, 6), amount=amount, journal_id=bank.id,
                    payment_method_line_id=method.id, currency_id=self.usd.id))._create_payments()
            self.assertEqual(pay.amount, amount)
            self.assertEqual(sum(pay.move_id.line_ids.mapped('debit')), amount * 88)
            self.assertEqual(move.amount_residual, 30000 if amount == 20000 else 0)
        terms = move.line_ids.filtered(lambda l: l.display_type == 'payment_term')
        exchanges = terms.matched_credit_ids.exchange_move_id
        self.assertEqual(sum(exchanges.line_ids.mapped('debit')), 150000)
        self.assertEqual(len(exchanges), 2)

    def test_full_credit(self):
        move = self.invoice()
        move.action_post()
        credit = move._reverse_moves([dict(invoice_date=self.second, date=self.second)], cancel=True)
        self.assertEqual(credit.reversed_entry_id, move)
        self.assertEqual(credit.sudo().gt_fx_provenance, move.sudo().gt_fx_provenance)
        self.balanced(credit, -4250000)
        self.assertEqual((move.amount_residual, credit.amount_residual), (0, 0))

    def test_reference(self):
        self.a.gt_fx_policy = 'reference'
        move = self.invoice()
        self.assertAlmostEqual(move.invoice_currency_rate, 1 / 87)
        move.invoice_date = self.second
        self.assertAlmostEqual(move.invoice_currency_rate, 1 / 83)
        move.invoice_currency_rate = 1 / 84
        self.a.gt_fx_policy = 'apply'
        move.action_post()
        self.balanced(move, 4200000)
        self.assertEqual(move.gt_fx_policy, 'reference')
        self.assertEqual(move.gt_fx_reference_amount_company, 4150000)
        self.assertEqual(move.gt_fx_accounting_rate, 84)
        self.env['res.currency.rate'].search([('company_id', '=', self.a.id),
                                             ('name', '=', date(2025, 5, 3))]).rate = 1 / 89
        move.invalidate_recordset()
        self.assertEqual(move.gt_fx_reference_amount_company, 4150000)

    def test_terms_and_tax(self):
        move = self.invoice()
        frozen = move.sudo().gt_fx_provenance
        move.invoice_date = self.second
        move.date = self.second
        move.invoice_line_ids.write(dict(quantity=2, price_unit=100, discount=10,
                                         tax_ids=[Command.set(self.tax().ids)]))
        move.invoice_payment_term_id = self.env.ref('account.account_payment_term_advance_60days')
        move.action_post()
        self.assertEqual(move.sudo().gt_fx_provenance, frozen)
        self.assertEqual(move.amount_tax, 18)
        self.assertEqual(move.line_ids.filtered('tax_line_id').balance, -1530)
        self.assertEqual(len(move.line_ids.filtered(lambda l: l.display_type == 'payment_term')), 2)
        self.balanced(move, 16830)

    def test_integrity(self):
        order = self.contract()
        move = self.invoice(order)
        self.assertFalse(order.with_user(self.own).has_access('read'))
        self.assertFalse(move.with_user(self.own).gt_fx_approvals)
        self.assertEqual(bool(move.gt_fx_approvals), order.with_user(self.book).has_access('read'))
        self.assertIn('EXP-161', move.sudo().gt_fx_approvals)
        for vals in [dict(gt_fx_contract_rate=84), dict(gt_fx_policy=False), dict(gt_fx_provenance=[]),
                     dict(invoice_currency_rate=0.1), dict(company_id=self.b.id), dict(currency_id=self.eur.id),
                     dict(partner_id=self.a.partner_id.id), dict(state='posted'),
                     dict(invoice_line_ids=[Command.create(dict(product_id=self.product.id, price_unit=3))])]:
            with self.subTest(vals=vals), self.assertRaises(UserError):
                move.with_context(_fx_build=True, _fx_post=True, check_move_validity=False).write(vals)
        for vals in [dict(gt_fx_contract_rate=85), dict(_fx_seed=order.id), dict(gt_fx_snapshot_at=self.first)]:
            with self.assertRaises(UserError):
                move.create(vals)
        other = self.contract(rate=87)
        for command in [Command.clear(), Command.link(other.order_line.id), Command.set(other.order_line.ids)]:
            with self.assertRaises(UserError):
                move.sudo().invoice_line_ids.write({'sale_line_ids': [command]})
        with self.assertRaises(UserError):
            order.order_line.sudo().write({'invoice_lines': [Command.clear()]})
        duplicate = move.copy()
        self.assertFalse(duplicate.gt_fx_policy or duplicate._fx_sources() or duplicate.gt_fx_bank_rate)
        with self.assertRaises(UserError):
            duplicate.invoice_line_ids.sudo().sale_line_ids = order.order_line
        self.a.gt_fx_enabled = False
        move._post(soft=True)
        self.balanced(move, 4250000)
        for vals in [dict(gt_fx_policy='reference'), dict(gt_fx_bank_rate=86, gt_fx_bank_date=self.first)]:
            with self.assertRaises(UserError):
                move.write(vals)
        move.button_draft()
        self.assertEqual(move.gt_fx_contract_rate, 85)
        move.button_cancel()
        self.assertEqual(order.gt_fx_state, 'locked')
        self.assertTrue({'posted', 'draft', 'cancel'} <= set(self.audit.search([('move_id', '=', move.id)]).mapped('event_type')))

    def test_bank(self):
        order = self.contract()
        order.write(dict(gt_fx_bank_rate=86.5, gt_fx_bank_date=self.first))
        self.assertEqual(order.gt_fx_bank_variance_amount, 75000)
        move = self.invoice(order)
        for rate in [0, -1, float('nan'), float('inf'), 1e-15]:
            with self.assertRaises(UserError):
                move.write(dict(gt_fx_bank_rate=rate, gt_fx_bank_date=self.first))
        with self.assertRaises(UserError):
            move.gt_fx_bank_rate = 85
        move.write(dict(gt_fx_bank_rate=86.5, gt_fx_bank_date=self.first))
        self.assertEqual(move.invoice_currency_rate, 1 / 85)
        self.assertAlmostEqual(move.gt_fx_bank_variance_percent, 150 / 85, places=4)

    def test_ordinary(self):
        ordinary = self.order('none', price=self.local)
        ordinary.action_confirm()
        move = self.invoice(ordinary)
        self.assertFalse(move.gt_fx_policy)
        for kind in ['out_invoice', 'out_refund', 'in_invoice']:
            doc = move.with_context(default_gt_fx_contract_rate=85, default_gt_fx_policy='apply').create(
                dict(move_type=kind, partner_id=self.customer.id, currency_id=self.usd.id, invoice_date=self.first))
            self.assertFalse(doc.gt_fx_contract_rate or doc.gt_fx_policy)
            self.assertAlmostEqual(doc.invoice_currency_rate, 1 / 87)

    def test_installments(self):
        order = self.contract(10, 5000)
        for qty in (2, 3, 5):
            move = self.invoice(order, self.first if qty == 2 else self.second)
            move.invoice_line_ids.quantity = qty
            move.action_post()
            self.balanced(move, qty * 425000)
            self.settle(move)
        self.assertEqual(order.order_line.qty_to_invoice, 0)

    def test_precision(self):
        for rate in [0.000123456789, 87]:
            move = self.invoice(self.contract(rate=rate))
            move.action_post()
            self.balanced(move, self.inr.round(50000 * rate))
            if rate == 87:
                self.assertTrue(move.gt_fx_effective_date)
                self.assertEqual(move.gt_fx_variance_amount, 0)
        yen = self.env.ref('base.JPY')
        yen.active = True
        price = self.env['product.pricelist'].create(dict(name='JPY test', currency_id=yen.id, company_id=False))
        move = self.invoice(self.contract(pricelist_id=price.id, rate=.556789, price=101))
        move.action_post()
        self.assertFalse(move.gt_fx_effective_date)
        self.assertEqual(move.currency_id.rounding, 1)
        self.balanced(move, 56.24)

    def test_isolation(self):
        self.b.country_id = self.env.ref('base.us')
        self.env['account.chart.template'].try_loading('generic_coa', self.b)
        self.b.currency_id = self.eur
        one = self.contract()
        two = self.order(company=self.b)
        two.gt_fx_contract_rate = 0.92
        two.action_fx_submit()
        self.review(two, self.both).action_fx_approve()
        two.action_confirm()
        invoices = (one | two)._create_invoices()
        self.assertEqual(len(invoices), 2)
        cross = invoices.filtered(lambda m: m.company_id == self.b)
        self.assertEqual(cross.gt_fx_company_currency_id, self.eur)
        self.assertEqual(cross.gt_fx_policy, 'reference')
        self.assertEqual(cross.with_company(self.a).gt_fx_contract_rate, .92)
        self.assertAlmostEqual(two.with_company(self.a).gt_fx_reference_rate, .9)
        b_only = new_test_user(self.env, 'fx_b_only', groups='account.group_account_invoice',
                               context={'no_reset_password': True}, company_id=self.b.id,
                               company_ids=[Command.set(self.b.ids)])
        self.assertTrue(cross.with_user(b_only).has_access('read'))
        self.assertFalse((invoices - cross).with_user(b_only).has_access('read'))
        with self.assertRaises(UserError):
            cross.with_user(self.book).with_context(allowed_company_ids=self.a.ids).read(['gt_fx_contract_rate'])
        self.assertTrue(self.audit.search([('move_id', '=', cross.id)]))
        self.assertFalse(self.audit.with_user(self.finance).search([('move_id', '=', cross.id)]))

    def test_rollback(self):
        from unittest.mock import patch
        order = self.contract()
        events = [('order_id', '=', order.id), ('move_id', '!=', False)]
        with self.assertRaises(UserError):
            with self.env.cr.savepoint():
                self.invoice(order)
                raise UserError('Rollback enclosing sales operation')
        self.assertFalse(self.audit.search(events))
        move = self.invoice(order)
        Model = type(move)
        original = Model._fx_log

        def fail_after_log(doc, event, reason=None):
            original(doc, event, reason)
            if event == 'posted':
                raise UserError('Posting failure')

        with patch.object(Model, '_fx_log', fail_after_log), self.assertRaises(UserError):
            move._post(soft=False)
        self.assertEqual(move.state, 'draft')
        self.assertFalse(self.audit.search(events + [('event_type', '=', 'posted')]))

    def test_full_payment(self):
        move = self.invoice()
        move.action_post()
        bank = self.env['account.journal'].with_company(self.a).search([
            ('company_id', '=', self.a.id), ('type', '=', 'bank')], limit=1)
        bank.currency_id = self.usd
        method = bank.inbound_payment_method_line_ids[:1]
        method.payment_account_id = bank.default_account_id
        payment = move.env['account.payment.register'].with_context(
            active_model='account.move', active_ids=move.ids).create(dict(
                payment_date=date(2025, 5, 6), journal_id=bank.id,
                payment_method_line_id=method.id, currency_id=self.usd.id))._create_payments()
        self.assertEqual(move.amount_residual, 0)
        self.assertEqual(sum(payment.move_id.line_ids.mapped('debit')), 4400000)
        self.assertEqual(len(move.line_ids.matched_credit_ids.exchange_move_id), 1)

    def test_delivery_replacement(self):
        self.product.invoice_policy = 'delivery'
        address = self.env['res.partner'].create(dict(
            parent_id=self.customer.id, name='Billing Office', type='invoice'))
        order = self.contract(qty=10, price=100, partner_invoice_id=address.id)
        order.order_line.qty_delivered = 4
        move = self.invoice(order)
        self.assertEqual(move.amount_total, 400)
        self.assertEqual(move.partner_id, address)
        move.fiscal_position_id = self.env['account.fiscal.position'].with_company(self.a).create(
            dict(name='FX test position', company_id=self.a.id))
        move.action_post()
        self.balanced(move, 34000)
        wizard = move.env['account.move.reversal'].with_context(
            active_model='account.move', active_ids=move.ids).create(dict(
                date=self.second, journal_id=move.journal_id.id))
        wizard.modify_moves()
        replacement = wizard.new_move_ids
        self.assertEqual(replacement.state, 'draft')
        self.assertEqual(replacement.sudo().gt_fx_provenance, move.sudo().gt_fx_provenance)
        self.assertEqual(replacement.invoice_currency_rate, 1 / 85)
        self.assertEqual(replacement._fx_sources(), order)
        self.assertEqual(move.amount_residual, 0)

    def test_rpc_and_import(self):
        from odoo.service.model import call_kw
        move = self.invoice()
        with self.assertRaises(UserError):
            call_kw(move, 'write', [move.ids, {'gt_fx_contract_rate': 97}],
                    {'context': {'_fx_build': True, 'allowed_company_ids': self.a.ids}})
        result = move.with_context(import_file=True).load(
            ['.id', 'gt_fx_contract_rate'], [[str(move.id), '97']])
        self.assertFalse(result['ids'])
        self.assertTrue(any(message['type'] == 'error' for message in result['messages']))
        self.assertEqual(move.gt_fx_contract_rate, 85)

    def test_auto_post_outstanding(self):
        from unittest.mock import patch
        move = self.invoice()
        move.auto_post = 'at_date'
        # Suppress only the cron transaction commits in TransactionCase.
        with patch.object(type(self.env['ir.cron']), '_commit_progress', return_value=60):
            move.sudo()._autopost_draft_entries()
        self.balanced(move, 4250000)
        self.assertTrue(self.audit.search([('move_id', '=', move.id), ('event_type', '=', 'posted')]))
        bank = self.env['account.journal'].with_company(self.a).search([
            ('company_id', '=', self.a.id), ('type', '=', 'bank')], limit=1)
        method = bank.inbound_payment_method_line_ids[:1]
        method.payment_account_id = bank.default_account_id
        receipt = move.env['account.payment'].create(dict(
            partner_id=move.partner_id.id, payment_type='inbound', partner_type='customer',
            currency_id=self.usd.id, amount=50000, date=date(2025, 5, 6),
            journal_id=bank.id, payment_method_line_id=method.id))
        receipt.action_post()
        outstanding = receipt.move_id.line_ids.filtered(lambda l: l.account_id.account_type == 'asset_receivable')
        self.assertEqual(outstanding.balance, -4400000)
        self.assertEqual(move.amount_residual, 50000)
        move.js_assign_outstanding_line(outstanding.id)
        self.assertEqual(move.amount_residual, 0)
        self.assertTrue(outstanding.reconciled)

    def settle(self, move):
        bank = self.env['account.journal'].with_company(self.a).search([
            ('company_id', '=', self.a.id), ('type', '=', 'bank')], limit=1)
        method = bank.inbound_payment_method_line_ids[:1]
        method.payment_account_id = bank.default_account_id
        payment = move.env['account.payment.register'].with_context(
            active_model='account.move', active_ids=move.ids).create(dict(
                payment_date=date(2025, 5, 6), journal_id=bank.id,
                payment_method_line_id=method.id, currency_id=self.usd.id))._create_payments()
        self.assertEqual(move.amount_residual, 0)
        self.assertEqual(sum(payment.move_id.line_ids.mapped('debit')), move.amount_total * 88)
        return payment

    def test_payment_cancellation(self):
        move = self.invoice(self.contract(price=20000))
        move.action_post()
        self.balanced(move, 1700000)
        payment = self.settle(move)
        self.assertEqual(sum(payment.move_id.line_ids.mapped('debit')), 1760000)
        self.assertEqual(len(move.line_ids.matched_credit_ids.exchange_move_id), 1)
        payment.action_draft()
        payment.action_cancel()
        self.assertEqual(payment.state, 'canceled')
        self.assertEqual(move.amount_residual, 20000)
        self.assertEqual(move.invoice_currency_rate, 1 / 85)
        self.balanced(move, 1700000)

    def test_reference_installments(self):
        self.a.gt_fx_policy = 'reference'
        order = self.contract(5, 10000)
        move = self.invoice(order)
        move.invoice_line_ids.quantity = 2
        self.assertAlmostEqual(move.invoice_currency_rate, 1 / 87)
        self.assertEqual(move.gt_fx_variance_amount, 40000)
        move.action_post()
        self.balanced(move, 1740000)
        self.settle(move)
        self.assertIn('posted', self.audit.search(order.action_fx_history()['domain']).mapped('event_type'))

    def test_portal_and_reports(self):
        order = self.contract(gt_fx_approval_note='PRIVATE-REVIEW-161')
        move = self.invoice(order)
        move.write(dict(gt_fx_bank_rate=86, gt_fx_bank_date=self.first, gt_fx_bank_reference='PRIVATE-BANK-161'))
        move.action_post()
        portal = new_test_user(self.env, 'fx_guest', groups='base.group_portal',
                               context={'no_reset_password': True}, company_id=self.a.id,
                               company_ids=[Command.set(self.a.ids)])
        portal.partner_id.parent_id = self.customer
        for doc, report in [(order, 'sale.report_saleorder'), (move, 'account.report_invoice')]:
            for user in [portal, self.env.ref('base.public_user')]:
                self.assertFalse(any(k.startswith('gt_fx_') for k in doc.with_user(user).fields_get()))
                with self.assertRaises(UserError):
                    doc.with_user(user).read(['gt_fx_bank_reference'])
            self.assertEqual(doc.with_user(portal).read(['amount_total'])[0]['amount_total'], 50000)
            html = self.env['ir.actions.report'].with_company(self.a)._render_qweb_html(report, doc.ids)[0]
            for secret in [b'PRIVATE-', b'EXP-161', b'Reference Variance', b'Rate History']:
                self.assertNotIn(secret, html)

    def test_relations_and_reset(self):
        order = self.contract()
        move = self.invoice(order)
        other = self.invoice()
        with self.assertRaises(UserError):
            move.invoice_line_ids.sudo().move_id = other
        with self.assertRaises(UserError):
            other.reversed_entry_id = move
        with self.assertRaises(UserError):
            other.copy({'reversed_entry_id': move.id})
        move.action_post()
        self.a.gt_fx_enabled = False
        self.assertEqual(move.gt_fx_policy, 'apply')
        self.assertTrue(order.gt_fx_audit_count)
        ordinary = self.order('none')
        ordinary.action_confirm()
        self.assertFalse(self.invoice(ordinary).gt_fx_policy)
        self.a.fiscalyear_lock_date = self.first
        with self.assertRaises(UserError):
            move.button_draft()

    def test_rounding_and_direction(self):
        currency = self.env.ref('base.KWD')
        currency.active = True
        self.assertEqual(currency.rounding, .001)
        price = self.env['product.pricelist'].create(dict(
            name='Three decimals', currency_id=currency.id, company_id=False))
        move = self.invoice(self.contract(pricelist_id=price.id, rate=270, price=1.23))
        move.invoice_line_ids.quantity = .5
        self.assertEqual(move.amount_total, .615)
        self.assertEqual(move.gt_fx_direction, 'INR per 1 KWD')
        move.action_post()
        self.balanced(move, 166.05)
        cash = self.invoice(self.contract(price=100.02))
        account = cash.invoice_line_ids.account_id
        cash.invoice_cash_rounding_id = self.env['account.cash.rounding'].with_company(self.a).create(dict(
            name='Nearest five cents', rounding=.05, profit_account_id=account.id, loss_account_id=account.id))
        cash.action_post()
        self.assertEqual(cash.amount_total, 100)
        self.balanced(cash, 8500)
        self.assertEqual(cash.line_ids.filtered(lambda line: line.display_type == 'rounding').balance, 1.70)
        self.a.gt_fx_policy = 'reference'
        native = self.invoice(self.contract(price=100.02))
        native.invoice_cash_rounding_id = cash.invoice_cash_rounding_id
        native.action_post()
        self.assertEqual(native.amount_total, 100)
        self.balanced(native, 8700)

    def test_company_receipt_and_hash_lock(self):
        move = self.invoice()
        move.journal_id.sudo().restrict_mode_hash_table = True
        move.action_post()
        self.assertTrue(move.secured)
        with self.assertRaises(UserError):
            move.button_draft()
        bank = self.env['account.journal'].with_company(self.a).search([
            ('company_id', '=', self.a.id), ('type', '=', 'bank')], limit=1)
        method = bank.inbound_payment_method_line_ids[:1]
        method.payment_account_id = bank.default_account_id
        receipt = move.env['account.payment'].create(dict(
            partner_id=move.partner_id.id, payment_type='inbound', partner_type='customer',
            currency_id=self.inr.id, amount=88000, date=date(2025, 5, 6),
            journal_id=bank.id, payment_method_line_id=method.id))
        receipt.action_post()
        outstanding = receipt.move_id.line_ids.filtered(lambda line: line.account_id.account_type == 'asset_receivable')
        self.assertEqual(outstanding.balance, -88000)
        move.js_assign_outstanding_line(outstanding.id)
        self.assertLess(move.amount_residual, 50000)
        self.assertGreater(move.amount_residual, 0)
        outstanding.remove_move_reconcile()
        self.assertEqual(move.amount_residual, 50000)
        self.assertEqual(move.invoice_currency_rate, 1 / 85)
        self.assertTrue(move.secured)
