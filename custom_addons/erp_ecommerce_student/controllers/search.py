import json, math
import numpy as np
from odoo import http
from odoo.fields import Domain
from odoo.http import request
from odoo.tools import file_open, html2plaintext
from ..search_core.retrieval import Searcher

_cache = {}

def _model():
    if not _cache:
        with file_open("erp_ecommerce_student/data_model/meta.json") as f:
            meta = json.load(f)
        with file_open("erp_ecommerce_student/data_model/search_ecm01.npz", "rb", filter_ext=(".npz",)) as f:
            _cache.update(E=np.load(f, allow_pickle=False)["E"], meta=meta)
    return _cache

def _number(value):
    if value in (None, ""):
        return None
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise ValueError
    return number

class AiSearch(http.Controller):

    @http.route("/shop/ai_search", type="jsonrpc", auth="public", website=True)
    def ai_search(self, query="", price_min=None, price_max=None, in_stock=False, limit=10):
        try:
            low, high = _number(price_min), _number(price_max)
            limit = max(1, min(int(limit), 20))
        except (TypeError, ValueError):
            return {"status": "invalid_input", "results": []}
        if not isinstance(query, str) or not query.strip() or len(query) > 200:
            return {"status": "invalid_input", "results": []}

        website = request.website
        Product = request.env["product.template"]  # KHÔNG sudo: giữ ACL/record rule
        if in_stock and "is_storable" not in Product._fields:
            return {"status": "stock_filter_unavailable", "results": []}
        domain = Domain(website.sale_product_domain()) & Domain("website_published", "=", True)
        items = []
        for product in Product.search(domain):
            # giá tính ở server theo pricelist/thuế của phiên, không nhận từ client
            price = product._get_combination_info()["price"]
            if (low is not None and price < low) or (high is not None and price > high):
                continue
            if in_stock and product.is_storable and not product.allow_out_of_stock_order:
                # chỉ đọc số tồn (true/false), không trả số lượng ra ngoài
                variants = product.sudo().product_variant_ids.with_context(warehouse_id=website.warehouse_id.id)
                if not any(v.free_qty > 0 for v in variants):
                    continue
            text = " ".join(filter(None, [
                product.name,
                html2plaintext(product.description_ecommerce or ""),
                product.description_sale,
                " ".join(product.attribute_line_ids.value_ids.mapped("name")),
            ]))
            items.append((product, price, text))

        model = _model()
        meta = model["meta"]
        searcher = Searcher([i[2] for i in items], model["E"], meta["alpha"], meta["threshold"])
        results = []
        for hit in searcher.search(query, limit):
            product, price, _text = items[hit["index"]]
            results.append({"id": product.id, "name": product.name, "url": product.website_url,
                            "price": price, "score": hit["score"], "reason": hit["reason"],
                            "write_date": str(product.write_date)})

        user = request.env.user
        if results and not user._is_public():
            request.env["erp.ecommerce.search.proposal"].sudo().create({
                "task": "ECM-AI-01", "query": query.strip(), "requester_id": user.id,
                "website_id": website.id, "company_id": website.company_id.id,
                "model_version": meta["data_sha256"][:12], "result": results,
            })
        return {"status": "ok" if results else "no_result", "results": results}
