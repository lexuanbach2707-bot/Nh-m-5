# -*- coding: utf-8 -*-
{
    'name': 'ERP Ecommerce Student',
    'version': '19.0.1.0.0',
    'category': 'Website/eCommerce',
    'summary': 'Cart price/stock snapshot, payment idempotency, returns/refunds, and local AI run/proposal workflow',
    'author': 'Tran Nhan',
    'license': 'LGPL-3',
    'depends': [
        'base', 'sales_team', 'sale', 'sale_stock', 'stock',
        'account', 'payment', 'portal', 'website_sale', 'website_sale_stock',
    ],
    'data': [
        'security/groups.xml',
        'security/ir.model.access.csv',
        'security/rules.xml',
        'data/ir_config_data.xml',
        'data/cron.xml',
        'views/sale_order_views.xml',
        'views/student_views.xml',
    ],
    'demo': [
        'demo/demo_products.xml',
        'demo/student_demo.xml',
    ],
    'installable': True,
    'application': False,
}
