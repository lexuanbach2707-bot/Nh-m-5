from odoo.tests import HttpCase, new_test_user, tagged

@tagged("post_install", "-at_install")
class TestAiSearch(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        new_test_user(cls.env, "tv3_tester", groups="base.group_system", password="tv3_tester_pw")
        make = cls.env["product.template"].create
        cls.shown = make({"name": "Zzqx wireless mouse", "list_price": 100, "is_published": True})
        cls.hidden = make({"name": "Zzqx secret mouse", "list_price": 100, "is_published": False})

    def call(self, **params):
        return self.make_jsonrpc_request("/shop/ai_search", params)

    def ids(self, **params):
        return [r["id"] for r in self.call(**params)["results"]]

    def test_01_published_found(self):
        self.assertIn(self.shown.id, self.ids(query="zzqx mouse"))

    def test_02_unpublished_hidden_from_public(self):
        self.assertNotIn(self.hidden.id, self.ids(query="zzqx secret mouse"))

    def test_03_unpublished_hidden_from_admin(self):
        self.authenticate("tv3_tester", "tv3_tester_pw")
        self.assertNotIn(self.hidden.id, self.ids(query="zzqx secret mouse"))

    def test_04_price_max(self):
        self.assertNotIn(self.shown.id, self.ids(query="zzqx mouse", price_max=1))

    def test_05_not_saleable(self):
        self.shown.sale_ok = False
        self.assertNotIn(self.shown.id, self.ids(query="zzqx mouse"))

    def test_06_empty_query(self):
        self.assertEqual(self.call(query="   ")["status"], "invalid_input")

    def test_07_long_query(self):
        self.assertEqual(self.call(query="a" * 201)["status"], "invalid_input")

    def test_08_bad_price(self):
        for bad in (-1, "abc", "nan"):
            self.assertEqual(self.call(query="mouse", price_max=bad)["status"], "invalid_input")

    def test_09_public_creates_no_proposal(self):
        Proposal = self.env["erp.ecommerce.search.proposal"]
        before = Proposal.search_count([])
        self.call(query="zzqx mouse")
        self.assertEqual(Proposal.search_count([]), before)

    def test_10_logged_in_creates_draft(self):
        self.authenticate("tv3_tester", "tv3_tester_pw")
        self.call(query="zzqx mouse")
        proposal = self.env["erp.ecommerce.search.proposal"].search([("query", "=", "zzqx mouse")])
        self.assertEqual(proposal.state, "draft")
