from odoo import models, fields, api, _

class TryotoOrder(models.Model):
    _name = 'tryoto.order'
    _description = 'Tryoto Order'
    _order = 'create_date desc'
    _inherit = ['mail.thread', 'mail.activity.mixin']

    name = fields.Char(string="OTO Order ID", required=True, copy=False, readonly=True, index=True)
    picking_id = fields.Many2one('stock.picking', string="Picking", readonly=True)
    sale_order_id = fields.Many2one('sale.order', related='picking_id.sale_id', string="Sale Order", store=True, readonly=True)
    partner_id = fields.Many2one('res.partner', string="Customer", related='picking_id.partner_id', store=True, readonly=True)
    date_order = fields.Datetime(string="Sale Order Date",related="sale_order_id.date_order",store=True,readonly=True)
    payment_term_id = fields.Many2one("account.payment.term",string="Payment Terms",related="sale_order_id.payment_term_id",store=True,readonly=True)
    line_ids = fields.One2many("tryoto.order.line", "tryoto_order_id", string="Order Lines", readonly=True)
    status = fields.Selection([
        ('new', 'New'),
        ('created', 'Created'),
        ('shipped', 'Shipped'),
        ('delivered', 'Delivered'),
        ('cancelled', 'Cancelled'),
        ('failed', 'Failed')
    ], string="Order Status", default='new', tracking=True)
    
    oto_response = fields.Text(string="API Response", readonly=True)
    tracking_number = fields.Char(string="Tracking Number", readonly=True)
    order_date = fields.Datetime(string="Order Date", readonly=True)
    payment_method = fields.Char(string="Payment Method", readonly=True)
    sender_name = fields.Char(string="Sender Name", readonly=True)
    customer_phone = fields.Char(string="Telephone", readonly=True)
    customer_address = fields.Char(string="Address", readonly=True)
    currency_id = fields.Many2one('res.currency', string="Currency", readonly=True)
    amount = fields.Monetary(string="Order Value", currency_field='currency_id', readonly=True)
    amount_due = fields.Monetary(string="Cash to be Collected", currency_field='currency_id', readonly=True)
    
    def action_view_picking(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'stock.picking',
            'view_mode': 'form',
            'res_id': self.picking_id.id,
            'target': 'current',
        }

class TryotoOrderLine(models.Model):
    _name = "tryoto.order.line"
    _description = "Tryoto Order Line"
    _order = "id asc"

    tryoto_order_id = fields.Many2one("tryoto.order", string="Tryoto Order", required=True, ondelete="cascade")
    sale_line_id = fields.Many2one("sale.order.line", string="Sale Order Line", readonly=True)
    product_id = fields.Many2one("product.product", string="Product", readonly=True)
    name = fields.Char(string="Description", readonly=True)
    product_uom_qty = fields.Float(string="Quantity", readonly=True)
    price_unit = fields.Float(string="Unit Price", readonly=True)
    price_subtotal = fields.Monetary(string="Subtotal", readonly=True)
    currency_id = fields.Many2one("res.currency", related="tryoto_order_id.currency_id", store=True, readonly=True)