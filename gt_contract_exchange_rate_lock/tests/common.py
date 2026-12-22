from datetime import date

from odoo import Command
from odoo.tests.common import TransactionCase, new_test_user

from ..models.sale_order import USER, APPROVER


class FxCase(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.usd, cls.inr, cls.eur = [env.ref('base.' + code) for code in ('USD', 'INR', 'EUR')]
        (cls.inr | cls.usd | cls.eur).active = True
        cls.a, cls.b = env['res.company'].create([
            dict(name='Contract ' + name, currency_id=currency.id, gt_fx_enabled=True)
            for name, currency in [('A', cls.inr), ('B', cls.eur)]])
        env.user.company_ids = [Command.link(cls.a.id), Command.link(cls.b.id)]
        cls.customer = env['res.partner'].create({'name': 'Export Customer'})
        cls.product = env['product.product'].create(dict(name='Consulting', type='service'))
        cls.foreign, cls.local, cls.other = env['product.pricelist'].create([
            dict(name='Export ' + c.name, currency_id=c.id, company_id=False)
            for c in [cls.usd, cls.inr, cls.eur]])
        cls.day = date(2030, 5, 2)
        env['res.currency.rate'].create([
            dict(currency_id=cls.usd.id, company_id=c.id, name=date(2030, 5, 1), rate=1 / value)
            for c, value in [(cls.a, 86), (cls.b, 0.9)]])
        cls.terms = dict(gt_fx_enabled=True, gt_fx_contract_rate=85,
                         gt_fx_reference='EXP-161', gt_fx_contract_rate_date=cls.day)

        def user(login, roles='', multi=False, own=False):
            sales = 'sales_team.group_sale_salesman' + ('' if own else '_all_leads')
            return new_test_user(env, login, groups=sales + (',' + roles if roles else ''),
                                 context={'no_reset_password': True},
                                 company_id=cls.a.id, company_ids=[Command.set(
                                     [cls.a.id, cls.b.id] if multi else [cls.a.id])])

        cls.sales = user('fx_sales', USER, True)
        cls.finance = user('fx_review', APPROVER)
        cls.both = user('fx_both', USER + ',' + APPROVER, True)
        cls.normal = user('fx_normal')
        cls.own = user('fx_own', APPROVER, own=True)
        cls.audit = env['gt.contract.fx.audit']

    def review(self, order, user=None):
        return order.with_user(user or self.finance).with_context(
            fx_revision=order.gt_fx_revision, fx_policy=order.gt_fx_policy)

    def values(self, company=None, price=None):
        return dict(company_id=(company or self.a).id, partner_id=self.customer.id,
                    user_id=self.sales.id, pricelist_id=(price or self.foreign).id,
                    order_line=[Command.create(dict(product_id=self.product.id,
                                                    product_uom_qty=1, price_unit=50000))])

    def order(self, stage='draft', company=None, price=None):
        vals = self.values(company, price)
        if stage != 'none':
            vals.update(self.terms)
        order = self.env['sale.order'].with_user(self.sales).with_company(company or self.a).create(vals)
        if stage in ('pending', 'approved', 'locked'):
            order.action_fx_submit()
        if stage in ('approved', 'locked'):
            self.review(order).action_fx_approve()
        if stage == 'locked':
            order.action_confirm()
        return order
