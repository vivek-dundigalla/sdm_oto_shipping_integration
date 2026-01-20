from odoo import models, api


class AccountMove(models.Model):
    _inherit = 'account.move'

    @api.model
    def _update_tryoto_payment_on_payment_state_change(self, moves):
        """Update Tryoto payment status when invoice payment state changes"""
        for move in moves:
            if move.move_type == 'out_invoice' and move.invoice_origin:
                # Find related sale orders
                sale_orders = self.env['sale.order'].search([
                    ('name', '=', move.invoice_origin),
                    ('tryoto_order_id', '!=', False)
                ])
                
                if sale_orders:
                    sale_orders._update_tryoto_payment_status()

    def _compute_payment_state(self):
        """Override to trigger Tryoto update when payment state changes"""
        # Store old payment states
        old_payment_states = {move.id: move.payment_state for move in self}
        
        # Call parent method
        result = super()._compute_payment_state()
        
        # Check for changes and update Tryoto
        changed_moves = self.filtered(
            lambda m: m.id in old_payment_states and 
            old_payment_states[m.id] != m.payment_state and
            m.move_type == 'out_invoice'
        )
        
        if changed_moves:
            self._update_tryoto_payment_on_payment_state_change(changed_moves)
        
        return result

    def action_post(self):
        """Override to update Tryoto when invoice is posted"""
        result = super().action_post()
        
        # Update Tryoto for newly posted invoices
        posted_invoices = self.filtered(lambda m: m.move_type == 'out_invoice' and m.invoice_origin)
        if posted_invoices:
            self._update_tryoto_payment_on_payment_state_change(posted_invoices)
        
        return result