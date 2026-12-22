from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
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

    def runs(self, query):
        return self.env["erp.ecommerce.search.run"].search([("query", "=", query)])

    def proposal(self, query="zzqx mouse"):
        self.authenticate("tv3_tester", "tv3_tester_pw")
        self.call(query=query)
        self.runs(query)._process()
        return self.env["erp.ecommerce.search.proposal"].search([("query", "=", query)])

    def reviewer(self, login="tv3_reviewer", **values):
        return new_test_user(self.env, login, groups="base.group_user,erp_ecommerce_student.group_search_reviewer", **values)

    def page(self, params):
        return self.url_open("/shop/ai-search?" + params)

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
        self.runs("zzqx mouse")._process()
        proposal = self.env["erp.ecommerce.search.proposal"].search([("query", "=", "zzqx mouse")])
        self.assertEqual(proposal.state, "draft")

    def test_11_vietnamese_without_accents(self):
        item = self.env["product.template"].create({"name": "Zzqx bình giữ nhiệt", "is_published": True})
        self.assertIn(item.id, self.ids(query="zzqx binh giu nhiet"))

    def test_12_price_min(self):
        self.assertNotIn(self.shown.id, self.ids(query="zzqx mouse", price_min=10 ** 9))

    def test_13_price_range_includes(self):
        self.assertIn(self.shown.id, self.ids(query="zzqx mouse", price_min=0, price_max=10 ** 9))

    def test_14_limit(self):
        self.assertLessEqual(len(self.ids(query="zzqx mouse", limit=1)), 1)

    def test_15_bad_limit(self):
        self.assertEqual(self.call(query="mouse", limit="many")["status"], "invalid_input")

    def test_16_query_not_text(self):
        self.assertEqual(self.call(query=123)["status"], "invalid_input")

    def test_17_page_shows_result(self):
        response = self.page("q=zzqx+mouse")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Zzqx wireless mouse", response.text)

    def test_18_page_invalid_price(self):
        self.assertIn("không hợp lệ", self.page("q=mouse&price_max=-5").text)

    def test_19_page_hides_unpublished(self):
        self.assertNotIn("Zzqx secret mouse</a>", self.page("q=zzqx+secret+mouse").text)

    def test_20_same_request_one_job(self):
        self.authenticate("tv3_tester", "tv3_tester_pw")
        self.call(query="zzqx mouse")
        self.call(query="zzqx mouse")
        self.assertEqual(len(self.runs("zzqx mouse")), 1)

    def test_21_job_runs_once(self):
        proposal = self.proposal()
        proposal.run_id._process()
        self.assertEqual(self.env["erp.ecommerce.search.proposal"].search_count([("run_id", "=", proposal.run_id.id)]), 1)

    def test_22_source_changed_before_job(self):
        self.authenticate("tv3_tester", "tv3_tester_pw")
        self.call(query="zzqx mouse")
        self.shown.is_published = False
        run = self.runs("zzqx mouse")
        run._process()
        self.assertEqual(run.state, "expired")

    def test_23_model_failure_retries_then_fails(self):
        self.authenticate("tv3_tester", "tv3_tester_pw")
        self.call(query="zzqx mouse")
        run = self.runs("zzqx mouse")
        target = "odoo.addons.erp_ecommerce_student.models.search_run.rank"
        with patch(target, side_effect=RuntimeError("down")):
            for attempt in range(3):
                run._process()
        self.assertEqual((run.state, run.attempts), ("failed", 3))

    def test_24_accept(self):
        proposal = self.proposal()
        proposal.with_user(self.reviewer()).action_accept()
        self.assertEqual(proposal.state, "accepted")

    def test_25_accept_after_change_expires(self):
        proposal = self.proposal()
        self.shown.list_price = 200
        proposal.with_user(self.reviewer()).action_accept()
        self.assertEqual(proposal.state, "expired")

    def test_26_reject_needs_reason(self):
        proposal = self.proposal()
        with self.assertRaises(UserError):
            proposal.with_user(self.reviewer()).action_reject()

    def test_27_reject_with_reason(self):
        proposal = self.proposal().with_user(self.reviewer())
        proposal.write({"decision_reason": "Sai loại hàng"})
        proposal.action_reject()
        self.assertEqual(proposal.state, "rejected")

    def test_28_review_twice(self):
        proposal = self.proposal().with_user(self.reviewer())
        proposal.action_accept()
        with self.assertRaises(UserError):
            proposal.action_accept()

    def test_29_without_group(self):
        proposal = self.proposal()
        user = new_test_user(self.env, "tv3_plain", groups="base.group_user")
        with self.assertRaises(AccessError):
            proposal.with_user(user).action_accept()

    def test_30_other_company(self):
        proposal = self.proposal()
        company = self.env["res.company"].create({"name": "Zzqx Co"})
        user = self.reviewer("tv3_other", company_id=company.id, company_ids=[(6, 0, company.ids)])
        Proposal = self.env["erp.ecommerce.search.proposal"].with_user(user)
        self.assertFalse(Proposal.search([("id", "=", proposal.id)]))

    def test_31_portal_sees_only_published(self):
        new_test_user(self.env, "tv3_portal", groups="base.group_portal", password="tv3_portal_pw")
        self.authenticate("tv3_portal", "tv3_portal_pw")
        found = self.ids(query="zzqx mouse")
        self.assertIn(self.shown.id, found)
        self.assertNotIn(self.hidden.id, found)
