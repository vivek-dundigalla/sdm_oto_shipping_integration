import json
import logging
from odoo import http, _
from odoo.http import request

_logger = logging.getLogger(__name__)


class TryotoWebhook(http.Controller):

    @http.route('/tryoto/webhook', type='json', auth='none', methods=['POST', 'PUT'], csrf=False)
    def tryoto_webhook_handler(self, **kwargs):
        """Handle incoming webhooks from Tryoto (orderStatus and shipmentError types)"""
        try:
            # Verify authorization if configured
            auth_key = request.env['ir.config_parameter'].sudo().get_param('sdm_oto_shipping_integration.oto_webhook_auth_key')
            if auth_key:
                auth_header = request.httprequest.headers.get('Authorization')
                if auth_header != auth_key:
                    _logger.warning("Invalid webhook authorization")
                    return {'success': False, 'message': 'Invalid authorization'}
            
            # Verify webhook signature if secret is configured
            webhook_secret = request.env['ir.config_parameter'].sudo().get_param('sdm_oto_shipping_integration.oto_webhook_secret')
            if webhook_secret:
                signature = request.httprequest.headers.get('X-Tryoto-Signature') or request.httprequest.headers.get('X-Signature')
                if signature:
                    import hmac
                    import hashlib
                    
                    payload = request.httprequest.get_data()
                    expected_signature = hmac.new(
                        webhook_secret.encode('utf-8'),
                        payload,
                        hashlib.sha256
                    ).hexdigest()
                    
                    if not hmac.compare_digest(signature, expected_signature):
                        _logger.warning("Invalid webhook signature")
                        return {'success': False, 'message': 'Invalid signature'}
            
            # Get the JSON data from the request
            data = request.jsonrequest or {}
            
            # Log the incoming webhook for debugging
            _logger.info("Tryoto webhook received: %s", json.dumps(data, indent=2))
            
            # Tryoto sends orderStatus or shipmentError webhooks
            # orderStatus: order status changes (pending, processing, shipped, delivered, etc.)
            # shipmentError: errors during shipment creation
            
            # Extract order reference and status
            order_ref = data.get('orderRef') or data.get('order_ref') or data.get('orderId')
            status = data.get('status') or data.get('orderStatus')
            
            if not order_ref:
                _logger.warning("Tryoto webhook missing orderRef: %s", data)
                return {'success': False, 'message': 'Missing orderRef'}
            
            # Check if this is a shipment error webhook
            if data.get('error') or data.get('errorMessage'):
                return self._handle_shipment_error(data)
            
            # Handle order status changes
            if status:
                return self._handle_order_status_change(data)
            
            # If no specific handler, log and acknowledge
            _logger.info("Tryoto webhook acknowledged: %s", data)
            return {'success': True, 'message': 'Webhook received'}
                
        except Exception as e:
            _logger.error("Error processing Tryoto webhook: %s", str(e), exc_info=True)
            return {'success': False, 'message': str(e)}

    def _handle_order_status_change(self, data):
        """Handle order status change webhook from Tryoto"""
        try:
            order_ref = data.get('orderRef') or data.get('order_ref') or data.get('orderId')
            status = data.get('status') or data.get('orderStatus')
            tracking_number = data.get('trackingNumber') or data.get('tracking_number') or data.get('awb')
            carrier = data.get('carrier') or data.get('courierName')
            timestamp = data.get('timestamp') or data.get('updatedAt')
            
            if not order_ref:
                return {'success': False, 'message': 'Missing orderRef'}
            
            # Find the sale order in Odoo
            sale_order = request.env['sale.order'].sudo().search([
                '|', ('name', '=', order_ref), ('tryoto_order_id', '=', order_ref)
            ], limit=1)
            
            if not sale_order:
                _logger.warning("Sale order %s not found for Tryoto webhook", order_ref)
                return {'success': False, 'message': 'Order not found'}
            
            # Build status message
            message = _("Tryoto Order Status Update")
            if status:
                message += _("\nStatus: %s") % status
            if tracking_number:
                message += _("\nTracking Number: %s") % tracking_number
            if carrier:
                message += _("\nCarrier: %s") % carrier
            if timestamp:
                message += _("\nTimestamp: %s") % timestamp
            
            # Add any additional fields from webhook
            if data.get('estimatedDeliveryDate'):
                message += _("\nEstimated Delivery: %s") % data['estimatedDeliveryDate']
            if data.get('actualDeliveryDate'):
                message += _("\nActual Delivery: %s") % data['actualDeliveryDate']
            
            sale_order.message_post(body=message)
            
            # Update tracking info on related pickings
            if tracking_number and status:
                pickings = sale_order.picking_ids.filtered(lambda p: p.state not in ['done', 'cancel'])
                for picking in pickings:
                    picking.carrier_tracking_ref = tracking_number
                    
                    # If status indicates delivery, validate the picking
                    if status.lower() in ['delivered', 'completed']:
                        if picking.state == 'assigned':
                            picking.button_validate()
                        picking.message_post(body=_("Delivered via Tryoto on %s") % (timestamp or 'Unknown'))
                    elif status.lower() in ['shipped', 'in_transit', 'out_for_delivery']:
                        picking.message_post(body=_("Shipped via Tryoto: %s") % tracking_number)
            
            _logger.info("Updated sale order %s with status %s", order_ref, status)
            return {'success': True, 'message': 'Order status updated'}
            
        except Exception as e:
            _logger.error("Error handling order status webhook: %s", str(e), exc_info=True)
            return {'success': False, 'message': str(e)}

    def _handle_shipment_error(self, data):
        """Handle shipment error webhook from Tryoto"""
        try:
            order_ref = data.get('orderRef') or data.get('order_ref') or data.get('orderId')
            error_message = data.get('errorMessage') or data.get('error') or data.get('message')
            error_code = data.get('errorCode') or data.get('code')
            
            if not order_ref:
                return {'success': False, 'message': 'Missing orderRef'}
            
            # Find the sale order
            sale_order = request.env['sale.order'].sudo().search([
                '|', ('name', '=', order_ref), ('tryoto_order_id', '=', order_ref)
            ], limit=1)
            
            if not sale_order:
                _logger.warning("Sale order %s not found for shipment error webhook", order_ref)
                return {'success': False, 'message': 'Order not found'}
            
            # Build error message
            message = _("⚠️ Tryoto Shipment Error")
            if error_code:
                message += _("\nError Code: %s") % error_code
            if error_message:
                message += _("\nError: %s") % error_message
            
            # Post as a note with warning
            sale_order.message_post(
                body=message,
                message_type='notification',
                subtype_xmlid='mail.mt_note'
            )
            
            _logger.error("Shipment error for order %s: %s", order_ref, error_message)
            return {'success': True, 'message': 'Shipment error logged'}
            
        except Exception as e:
            _logger.error("Error handling shipment error webhook: %s", str(e), exc_info=True)
            return {'success': False, 'message': str(e)}



    @http.route('/tryoto/webhook/test', type='http', auth='none', methods=['GET'], csrf=False)
    def tryoto_webhook_test(self):
        """Test endpoint to verify webhook URL is accessible"""
        return "Tryoto webhook endpoint is active"
    
    @http.route('/tryoto/webhook/test-post', type='json', auth='none', methods=['POST', 'PUT'], csrf=False)
    def tryoto_webhook_test_post(self):
        """Test endpoint for POST/PUT requests"""
        data = request.jsonrequest or {}
        _logger.info("Test webhook received: %s", json.dumps(data, indent=2))
        return {'success': True, 'message': 'Test webhook received', 'data': data}