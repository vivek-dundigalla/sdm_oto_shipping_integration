import requests
import json
import time
import logging
from odoo import models, fields, api, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

class DeliveryCarrier(models.Model):
    _inherit = 'delivery.carrier'

    delivery_type = fields.Selection(selection_add=[('oto', 'OTO Shipping')], ondelete={'oto': 'set default'})
    oto_service_type = fields.Selection([('standard', 'Standard'), ('express', 'Express')], string="OTO Service Type", default='standard')

    def _oto_get_api_url(self, endpoint):
        ICP = self.env['ir.config_parameter'].sudo()
        test_mode = ICP.get_param('sdm_oto_shipping_integration.oto_test_mode', 'False') == 'True'
        
        if test_mode:
            base_url = ICP.get_param('sdm_oto_shipping_integration.oto_test_api_base_url', 'https://staging-api.tryoto.com/rest/v2')
        else:
            base_url = ICP.get_param('sdm_oto_shipping_integration.oto_api_base_url', 'https://api.tryoto.com/rest/v2')
        
        return f"{base_url.rstrip('/')}/{endpoint.lstrip('/')}"

    def _oto_get_headers(self):
        access_token = self.env['ir.config_parameter'].sudo().get_param('sdm_oto_shipping_integration.oto_access_token')
        if not access_token:
            access_token = self._oto_refresh_access_token()
        return {
            'Authorization': f'Bearer {access_token}',
            'Content-Type': 'application/json',
            'Accept': 'application/json'
        }

    def _oto_refresh_access_token(self):
        ICP = self.env['ir.config_parameter'].sudo()
        refresh_token = ICP.get_param('sdm_oto_shipping_integration.oto_refresh_token')
        if not refresh_token:
            _logger.error("OTO Refresh Token is not configured.")
            raise UserError(_("OTO Refresh Token is not configured. Please configure it in Settings."))
        
        _logger.info("Attempting to refresh OTO access token...")
        url = self._oto_get_api_url('refreshToken')
        payload = {'refreshToken': refresh_token}
        
        try:
            response = requests.post(url, json=payload, headers={'Content-Type': 'application/json'})
            response.raise_for_status()
            data = response.json()
            
            # Check for access token in various possible keys
            access_token = data.get('accessToken') or data.get('access_token')
            
            if access_token:
                ICP.set_param('sdm_oto_shipping_integration.oto_access_token', access_token)
                return access_token
            else:
                raise UserError(_("Could not retrieve access token from OTO. Response: %s") % response.text)
        except requests.exceptions.RequestException as e:
            raise UserError(_("Failed to refresh OTO access token: %s. Response: %s") % (str(e), e.response.text if e.response else ''))

    def _oto_api_request(self, endpoint, method='POST', payload=None):
        url = self._oto_get_api_url(endpoint)
        headers = self._oto_get_headers()
        
        try:
            if method == 'GET':
                response = requests.get(url, headers=headers, params=payload)
            else:
                response = requests.post(url, headers=headers, json=payload)
            
            if response.status_code == 401:
                # Token might be expired, try refreshing once
                _logger.info("OTO API 401 Unauthorized, refreshing token...")
                self._oto_refresh_access_token()
                headers = self._oto_get_headers()
                if method == 'GET':
                    response = requests.get(url, headers=headers, params=payload)
                else:
                    response = requests.post(url, headers=headers, json=payload)
            
            response.raise_for_status()
            return response.json()
        except requests.exceptions.RequestException as e:
            error_msg = str(e)
            if e.response:
                error_msg += f"\nResponse: {e.response.text}"
            raise UserError(_("OTO API Request Failed: %s") % error_msg)

    def oto_rate_shipment(self, order):
        # Construct payload for checkOTODeliveryFee
        # Construct payload for checkDeliveryFee
        # We use a simplified version of the shipment payload
        payload = self._oto_prepare_shipment_payload(order, is_rate_check=True)
        
        try:
            response = self._oto_api_request('checkDeliveryFee', payload=payload)
            
            # Assuming response structure: {'deliveryFee': 10.0, 'currency': 'SAR', ...}
            # or {'price': 10.0, ...}
            price = float(response.get('deliveryFee') or response.get('price') or 0.0)
            
            if not price and not response.get('success', True):
                 return {
                    'success': False,
                    'price': 0.0,
                    'error_message': response.get('message', 'Unknown error from OTO'),
                    'warning_message': False
                }

            return {
                'success': True,
                'price': price,
                'error_message': False,
                'warning_message': False
            }
        except Exception as e:
            return {
                'success': False,
                'price': 0.0,
                'error_message': str(e),
                'warning_message': False
            }

    def oto_send_shipping(self, pickings):
        res = []
        for picking in pickings:
            try:
                # Construct payload
                payload = self._oto_prepare_shipment_payload(picking)
                
                try:
                    response = self._oto_api_request('createOrder', payload=payload)
                except UserError as e:
                    # Check for OTO1009 (Duplicate Order ID) in the error message or response
                    error_str = str(e)
                    if 'OTO1009' in error_str:
                        _logger.info(f"Order ID {payload['orderId']} already exists. Retrying with timestamp suffix.")
                        import time
                        import random
                        # Generate new unique ID
                        suffix = f"{int(time.time())}-{random.randint(100, 999)}"
                        new_order_id = f"{picking.name}-{suffix}"
                        payload['orderId'] = new_order_id
                        
                        # Also update reference if it exists
                        if payload.get('reference'):
                             payload['reference'] = f"{payload['reference']}-{suffix}"
                             
                        # Retry creation
                        response = self._oto_api_request('createOrder', payload=payload)
                    else:
                        raise e

                order_id = response.get('otoId') or response.get('orderId') or response.get('id') or response.get('order_id')
                if not order_id:
                     # Sometimes error messages come in different formats
                     msg = response.get('message') or response.get('error') or str(response)
                     raise UserError(_("No Order ID in response: %s") % msg)

                # Tracking reference
                tracking_number = str(order_id)
                
                # Fetch Label
                label_data = self._oto_get_label(order_id)
                if label_data:
                     try:
                        import base64
                        # Check if label_data is a URL or binary content
                        # Based on typical API behavior if it returns bytes we base64 it
                        # If it is a URL we might need to fetch it first, or just save the link.
                        # However, Odoo delivery usually expects attachment. 
                        # Let's assume _oto_get_label returns the PDF binary content as bytes
                        # If _oto_get_label fetches from a URL, it should return content.
                        
                        picking.message_post(
                            body=_("OTO Label"),
                            attachments=[('OTO_Label_%s.pdf' % order_id, base64.b64encode(label_data))]
                        )
                     except Exception as e:
                        _logger.warning("Failed to attach OTO label: %s", e)

                res.append({
                    'exact_price': float(response.get('deliveryFee') or response.get('price') or 0.0),
                    'tracking_number': tracking_number,
                })
                
                picking.message_post(body=_("OTO Order Created: %s") % order_id)
                
            except Exception as e:
                # Handle friendly error for duplicate order if it bubbled up differently
                if hasattr(e, 'response') and e.response: # Check if it's a request error with response
                     try:
                         resp_json = e.response.json()
                         if resp_json.get('otoErrorCode') == 'OTO1009':
                             # This should have been handled by the retry logic above, but checking just in case
                             pass 
                     except ValueError:
                         pass
                         
                raise UserError(_("Error sending shipment to OTO: %s") % str(e))
        return res

    def _oto_get_label(self, order_id):
        # API Endpoint: GET /rest/v2/print/{orderId}
        # Returns PDF content directly or URL? 
        # Documentation usually implies a download or a link. 
        # Let's assume it returns the file content (binary) or we handle a redirect.
        
        endpoint = f"print/{order_id}"
        # This endpoint is a GET request usually
        # But _oto_api_request defaults to JSON handling. 
        # We need raw content for PDF.
        
        url = self._oto_get_api_url(endpoint)
        headers = self._oto_get_headers()
        # Remove 'Accept: application/json' if we expect PDF, or keep it if API handles it.
        # Usually for PDF files 'Accept' isn't stricter.
        
        try:
             response = requests.get(url, headers=headers)
             response.raise_for_status()
             
             # Check content type
             if 'application/json' in response.headers.get('Content-Type', ''):
                 # Maybe it returned a JSON with a URL?
                 data = response.json()
                 if 'url' in data:
                      # Fetch the URL
                      pdf_response = requests.get(data['url'])
                      pdf_response.raise_for_status()
                      return pdf_response.content
                 elif 'pdf' in data:
                      # Maybe base64 string?
                      import base64
                      return base64.b64decode(data['pdf'])
                 else:
                      _logger.warning("Unknown label response format: %s", data)
                      return None
             else:
                 # Assume it's the raw PDF
                 return response.content
        except Exception as e:
            _logger.warning("Failed to fetch OTO label for order %s: %s", order_id, e)
            return None

    def _oto_prepare_shipment_payload(self, record, is_rate_check=False):
        # record can be order (for rate) or picking (for shipment)
        import re
        
        def clean_phone(phone_num):
            if not phone_num: return ""
            return re.sub(r'[^0-9]', '', str(phone_num))

        if is_rate_check:
            partner = record.partner_shipping_id
            company = record.company_id
            lines = record.order_line.filtered(lambda l: not l.is_delivery and not l.display_type)
            total_amount = record.amount_total
            order_ref = record.name
            payment_method = 'prepaid' # Rate check usually assumes prepaid or standard
        else:
            partner = record.partner_id
            company = record.company_id
            lines = record.move_ids
            total_amount = record.sale_id.amount_total if record.sale_id else 0.0
            order_ref = record.name
            
            # Determine Payment Info
            payment_method = "cod" 
            if record.sale_id:
                # Check payment state from invoices
                is_paid = False
                invoices = record.sale_id.invoice_ids.filtered(lambda inv: inv.state == 'posted')
                if invoices and all(inv.payment_state in ['paid', 'in_payment'] for inv in invoices):
                     is_paid = True
                     
                if is_paid:
                    payment_method = "paid"
            
        # --- VALIDATION ---
        errors = []
        if not partner.name:
            errors.append(_("- Customer Name is missing"))
        if not (partner.mobile or partner.phone):
            errors.append(_("- Customer Mobile/Phone is missing"))
        if not partner.city:
            errors.append(_("- Customer City is missing"))
        if not partner.street:
             errors.append(_("- Customer Address (Street) is missing"))
        if not lines:
            errors.append(_("- No items found to ship"))
            
        if errors:
            raise UserError(_("Validation Error(s) for OTO Shipment:\n%s") % "\n".join(errors))

        items = []
        for line in lines:
            product = line.product_id
            qty = line.product_uom_qty if is_rate_check else line.quantity
            price = line.price_unit if is_rate_check else (line.sale_line_id.price_unit if line.sale_line_id else product.list_price)
            
            items.append({
                'name': product.name,
                'quantity': int(qty),
                'price': price,
                'sku': product.default_code or '',
                'weight': product.weight,
            })

        # Basic payload structure
        payload = {
            'orderId': order_ref,
            'customer': {
                'name': partner.name,
                'email': partner.email or 'noemail@example.com',
                'mobile': clean_phone(partner.mobile or partner.phone),
                'address': partner.street,
                'city': partner.city,
                'country': partner.country_id.code if partner.country_id else 'SA',
                'district': partner.state_id.name if partner.state_id else '',
                'postcode': partner.zip or '',
            },
            'items': items,
            'amount': total_amount,
            'payment_method': payment_method, 
            'amount_due': 0 if payment_method == 'paid' else float(total_amount),
            'currency': company.currency_id.name,
        }
        
        # Add Brand ID if configured
        brand_id = self.env['ir.config_parameter'].sudo().get_param('sdm_oto_shipping_integration.oto_brand_id')
        if brand_id:
            payload['brandId'] = brand_id
        
        if not is_rate_check:
            payload['createShipment'] = "true"
            if hasattr(record, 'oto_delivery_option_id') and record.oto_delivery_option_id:
                payload['deliveryOptionId'] = record.oto_delivery_option_id
            payload['ref1'] = record.origin or ''
        
        # Add service type if configured
        if self.oto_service_type:
            payload['serviceType'] = self.oto_service_type

        return payload

    def oto_get_tracking_link(self, picking):
        # Tracking link format
        return f"https://track.tryoto.com/{picking.carrier_tracking_ref}"

    def oto_cancel_shipment(self, pickings):
        for picking in pickings:
             if not picking.carrier_tracking_ref:
                  continue
             try:
                 # Endpoint: /rest/v2/cancelOrder
                 # Payload: {'orderId': '...'}
                 payload = {'orderId': picking.carrier_tracking_ref}
                 response = self._oto_api_request('cancelOrder', payload=payload)
                 
                 if not response.get('success'):
                      msg = response.get('message') or response.get('error') or "Unknown error"
                      if "already cancelled" not in str(msg).lower(): # Ignore if already cancelled
                           raise UserError(_("Failed to cancel OTO order: %s") % msg)
                 
                 picking.message_post(body=_("OTO Order Cancelled"))
                 
             except Exception as e:
                 raise UserError(_("Error cancelling OTO shipment: %s") % str(e))
