import json
import time

from odoo import api, fields, models
from odoo.tools import file_open

MAX_ATTEMPTS = 3
TIME_LIMIT = 30  # giây, giới hạn mềm: kiểm tra sau khi xử lý xong

_cache = {}


def load_model():
    if not _cache:
        import numpy as np
        with file_open("erp_ecommerce_student/data_model/meta.json") as f:
            meta = json.load(f)
        with file_open("erp_ecommerce_student/data_model/search_ecm01.npz", "rb", filter_ext=(".npz",)) as f:
            _cache.update(E=np.load(f, allow_pickle=False)["E"], meta=meta)
    return _cache


def rank(query, items, limit):
    from ..search_core.retrieval import Searcher
    model = load_model()
    searcher = Searcher([i["text"] for i in items], model["E"],
                        model["meta"]["alpha"], model["meta"]["threshold"])
    results = []
    for hit in searcher.search(query, limit):
        item = items[hit["index"]]
        results.append({k: item[k] for k in ("id", "name", "url", "price", "fingerprint")})
        results[-1].update(score=hit["score"], reason=hit["reason"])
    return results


def fingerprint(product):
    """Dấu vết nội dung: đổi tên/mô tả/giá gốc/công bố thì đề xuất cũ hết hạn."""
    return json.dumps([product.name, str(product.description_ecommerce or ""), product.description_sale or "",
                       product.list_price, product.is_published, product.sale_ok, product.active])


class EcommerceSearchRun(models.Model):
    _name = "erp.ecommerce.search.run"
    _description = "Ecommerce AI search job"
    _order = "id desc"

    business_key = fields.Char(required=True, readonly=True)
    query = fields.Char(required=True, readonly=True)
    requester_id = fields.Many2one("res.users", required=True, readonly=True)
    website_id = fields.Many2one("website", required=True, readonly=True)
    company_id = fields.Many2one("res.company", required=True, readonly=True)
    model_version = fields.Char(readonly=True)
    snapshot = fields.Json(readonly=True)
    state = fields.Selection([("queued", "Queued"), ("done", "Done"), ("failed", "Failed"),
                              ("expired", "Expired")], default="queued", required=True, readonly=True)
    attempts = fields.Integer(readonly=True)
    last_error = fields.Char(readonly=True)

    _unique_key = models.Constraint("unique(business_key)", "Yêu cầu này đã tồn tại.")

    def _still_valid(self):
        self.ensure_one()
        if not self.requester_id.active:
            return False
        ids = [i["id"] for i in self.snapshot["items"]]
        products = {p.id: p for p in self.env["product.template"].sudo().browse(ids).exists()}
        return all(i["id"] in products and fingerprint(products[i["id"]]) == i["fingerprint"]
                   for i in self.snapshot["items"])

    def _process(self):
        for run in self.filtered(lambda r: r.state == "queued"):
            try:
                with self.env.cr.savepoint():
                    if not run._still_valid():
                        run.state = "expired"
                        continue
                    started = time.monotonic()
                    snap = run.snapshot
                    results = rank(snap["q"], snap["items"], snap["limit"])
                    if time.monotonic() - started > TIME_LIMIT:
                        raise TimeoutError("Quá thời gian xử lý")
                    self.env["erp.ecommerce.search.proposal"].sudo().create({
                        "run_id": run.id, "task": "ECM-AI-01", "query": run.query,
                        "requester_id": run.requester_id.id, "website_id": run.website_id.id,
                        "company_id": run.company_id.id, "model_version": run.model_version,
                        "result": results, "state": "draft" if results else "abstained",
                    })
                    run.state = "done"
            except Exception as error:
                run.attempts += 1
                run.last_error = type(error).__name__
                if run.attempts >= MAX_ATTEMPTS:
                    run.state = "failed"

    @api.model
    def _cron_process(self):
        self.sudo().search([("state", "=", "queued")], limit=20, order="id")._process()
