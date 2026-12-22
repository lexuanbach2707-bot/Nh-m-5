{
    'name': 'ERP Ecommerce Student',
    'version': '19.0.1.0.0',
    'category': 'Website/eCommerce',
    'summary': 'Custom extensions for Ecommerce (Odoo 19.0) - ECM-MF-01 & ECM-MF-04',
    'depends': ['base', 'website_sale'],
    'external_dependencies': {'python': ['numpy']},
    'data': [
        'security/ir.model.access.csv',
        'data/ir_config_data.xml',
        'views/sale_order_views.xml',
        'security/search_security.xml',
        'views/search_views.xml',
    ],
    'demo': ['demo/demo_products.xml'],
    'installable': True,
    'application': False,
    'license': 'LGPL-3',
}
