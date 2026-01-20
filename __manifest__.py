{
    'name': 'OTO Shipping Integration',
    'version': '18.0.1.0.0',
    'category': 'Inventory/Delivery',
    'summary': 'Integrate OTO Shipping Service',
    'description': """
        This module integrates OTO Shipping Service with Odoo.
        It allows you to:
        - Calculate shipping rates
        - Create shipments
        - Track shipments
    """,
    'author': 'SDM',
    'depends': ['delivery', 'stock', 'stock_delivery', 'sale', 'account'],
    'data': [
        'security/ir.model.access.csv',
        'views/res_config_settings_views.xml',
        'views/stock_picking_views.xml',
        'views/oto_order_views.xml',
        # 'views/sale_order_views.xml',
        'wizard/oto_order_response_wizard_views.xml',
    ],
    'controllers': [
        'controllers',
    ],
    'installable': True,
    'application': False,
    'license': 'OPL-1',
}
