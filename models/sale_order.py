import json
import requests
from odoo import models, api, fields, _
from odoo.exceptions import UserError


class SaleOrder(models.Model):
    _inherit = "sale.order"
    
    tryoto_order_id = fields.Char(string="Tryoto Order ID", readonly=True, help="ID of the order in Tryoto system")

    def _get_oto_api_config(self):
        """Get OTO API configuration from settings with JWT token"""
        config = self.env['ir.config_parameter'].sudo()
        
        base_url = config.get_param('sdm_oto_shipping_integration.oto_api_base_url', 'https://api.tryoto.com/rest/v2')
        test_mode = config.get_param('sdm_oto_shipping_integration.oto_test_mode', False)
        
        if test_mode:
            base_url = config.get_param('sdm_oto_shipping_integration.oto_test_api_base_url', 'https://staging-api.tryoto.com/rest/v2')
        
        # Try to get a fresh JWT token
        settings = self.env['res.config.settings'].create({})
        jwt_token = settings._get_jwt_token()
        
        if not jwt_token:
            raise UserError(_("No JWT token found. Please check connection in OTO Shipping settings first."))
        
        return {
            'base_url': base_url.rstrip('/'),
            'access_token': jwt_token
        }

    def _format_order_dates(self):
        """Format order dates for Tryoto API"""
        order_datetime = self.date_order
        if order_datetime:
            # Handle timezone-aware datetime
            if hasattr(order_datetime, 'astimezone') and order_datetime.tzinfo:
                # Convert to user's timezone or remove timezone info
                order_datetime = order_datetime.replace(tzinfo=None)
            
            order_date_str = order_datetime.strftime("%d/%m/%Y %H:%M")
            delivery_date_str = order_datetime.strftime("%d/%m/%Y")
        else:
            # Fallback to current time if no date_order
            from datetime import datetime
            now = datetime.now()
            order_date_str = now.strftime("%d/%m/%Y %H:%M")
            delivery_date_str = now.strftime("%d/%m/%Y")
        
        return order_date_str, delivery_date_str

    def _get_delivery_amount(self):
        """Get delivery amount from order lines"""
        delivery_amount = 0.0
        
        # Look for delivery lines in order_line
        for line in self.order_line:
            if line.is_delivery:
                delivery_amount += line.price_subtotal
        
        return delivery_amount

    def _get_payment_status(self):
        """Get payment status based on invoice state"""
        if not self.invoice_ids:
            return "unpaid"
        
        # Check if all invoices are paid
        paid_invoices = self.invoice_ids.filtered(lambda inv: inv.payment_state == 'paid')
        if len(paid_invoices) == len(self.invoice_ids):
            return "paid"
        
        # Check if any invoice is partially paid
        partial_invoices = self.invoice_ids.filtered(lambda inv: inv.payment_state == 'partial')
        if partial_invoices:
            return "partial"
        
        return "unpaid"

    def _update_tryoto_payment_status(self):
        """Update payment status in Tryoto when invoice payment changes"""
        for order in self:
            # Only update if order was already sent to Tryoto
            if not hasattr(order, 'tryoto_order_id') or not order.tryoto_order_id:
                continue
                
            try:
                config = order._get_oto_api_config()
                payment_status = order._get_payment_status()
                
                # Calculate amounts
                total_paid = sum(order.invoice_ids.filtered(lambda inv: inv.payment_state == 'paid').mapped('amount_total'))
                amount_due = order.amount_total - total_paid
                
                url = f"{config['base_url']}/updateOrderPayment"
                
                payload = {
                    "orderId": order.name,
                    "payment_method": "paid" if payment_status == "paid" else "unpaid",
                    "amount": float(order.amount_total),
                    "amount_due": float(amount_due),
                    "payment_status": payment_status,
                    "total_paid": float(total_paid)
                }
                
                headers = {
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {config['access_token']}"
                }
                
                response = requests.post(
                    url,
                    headers=headers,
                    data=json.dumps(payload),
                    timeout=30
                )
                
                if response.status_code in (200, 201):
                    # Log successful update
                    order.message_post(
                        body=_("Tryoto payment status updated: %s (Amount Due: %s)") % (payment_status, amount_due)
                    )
                else:
                    # Log failed update but don't raise error
                    order.message_post(
                        body=_("Failed to update Tryoto payment status: %s") % response.text
                    )
                    
            except Exception as e:
                # Log error but don't raise it to avoid blocking invoice processes
                order.message_post(
                    body=_("Error updating Tryoto payment status: %s") % str(e)
                )

    def _validate_company_info(self):
        """Validate that company information is complete for Tryoto"""
        company = self.company_id
        missing_fields = []
        
        if not company.name:
            missing_fields.append("Company Name")
        if not company.phone:
            missing_fields.append("Company Phone")
        if not company.email:
            missing_fields.append("Company Email")
        if not company.street:
            missing_fields.append("Company Street Address")
        if not company.city:
            missing_fields.append("Company City")
        if not company.zip:
            missing_fields.append("Company Postal Code")
        if not company.country_id:
            missing_fields.append("Company Country")
            
        if missing_fields:
            raise UserError(
                _("Company information is incomplete for Tryoto integration. Missing fields: %s\n\nPlease update your company information in Settings > Companies.") 
                % ", ".join(missing_fields)
            )

    def action_create_tryoto_order_new(self):
        """Create order in Tryoto system using official API"""
        for order in self:
            if not order.partner_id:
                raise UserError(_("Customer is required to create Tryoto order."))
            
            # Validate company information
            order._validate_company_info()
            
            # Get API configuration
            config = self._get_oto_api_config()
            
            # Use the correct Tryoto API endpoint based on documentation
            url = f"{config['base_url']}/createOrder"
            
            # Get delivery amount and formatted dates
            delivery_amount = order._get_delivery_amount()
            order_date_str, delivery_date_str = order._format_order_dates()
            
            # Prepare the payload according to Tryoto API documentation
            company = order.company_id
            customer = order.partner_id
            
            # Build the order payload according to Tryoto API spec
            payload = {
                "orderId": order.name,
                "reference": order.client_order_ref or "",  # Your internal order reference
                "customer": {
                    "name": customer.name,
                    "email": customer.email or "",
                    "mobile": customer.phone or customer.mobile or "",
                    "address": {
                        "line1": customer.street or "",
                        "line2": customer.street2 or "",
                        "city": customer.city or "",
                        "state": customer.state_id.name if customer.state_id else "",
                        "postal_code": customer.zip or "",
                        "country": customer.country_id.code if customer.country_id else ""
                    }
                },
                "sender": {
                    "name": company.name,
                    "email": company.email or "",
                    "phone": company.phone or "",
                    "address": {
                        "line1": company.street or "",
                        "line2": company.street2 or "",
                        "city": company.city or "",
                        "state": company.state_id.name if company.state_id else "",
                        "postal_code": company.zip or "",
                        "country": company.country_id.code if company.country_id else ""
                    }
                },
                "items": [
                    {
                        "name": line.product_id.name,
                        "sku": line.product_id.default_code or "",
                        "quantity": int(line.product_uom_qty),
                        "price": float(line.price_unit),
                        "weight": float(line.product_id.weight or 0),
                        "dimensions": {
                            "length": 10,  # Default values - you may want to add these fields to product
                            "width": 10,
                            "height": 10
                        }
                    }
                    for line in order.order_line
                    if not line.display_type and not line.is_delivery
                ],
                "shipping": {
                    "service": "standard",  # You may want to make this configurable
                    "amount": float(delivery_amount)
                },
                "payment": {
                    "method": order._get_payment_status(),
                    "amount": float(order.amount_total),
                    "currency": order.currency_id.name
                },
                "metadata": {
                    "order_date": order_date_str,
                    "delivery_date": delivery_date_str,
                    "notes": "Created from Odoo"
                }
            }

            # Use JWT token for authentication
            headers = {
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Authorization": f"Bearer {config['access_token']}",
                "User-Agent": "Odoo-Tryoto-Integration/1.0"
            }

            try:
                import logging
                _logger = logging.getLogger(__name__)
                _logger.info(f"Creating Tryoto order with JWT authentication")
                _logger.info(f"Payload: {json.dumps(payload, indent=2)}")
                
                response = requests.post(
                    url,
                    headers=headers,
                    data=json.dumps(payload),
                    timeout=30
                )
                
                _logger.info(f"Tryoto API response: {response.status_code} - {response.text}")
                
                if response.status_code in (200, 201):
                    result = response.json()
                    
                    # Store the Tryoto order ID for future updates
                    tryoto_order_id = result.get('id') or result.get('order_id') or result.get('reference')
                    order.tryoto_order_id = tryoto_order_id
                    
                    # Add success message to chatter
                    order.message_post(
                        body=_("Tryoto order created successfully. Order ID: %s") % tryoto_order_id
                    )
                    
                    # Show success notification
                    return {
                        'type': 'ir.actions.client',
                        'tag': 'display_notification',
                        'params': {
                            'title': _('Success'),
                            'message': _('Tryoto order created successfully: %s') % tryoto_order_id,
                            'type': 'success',
                            'sticky': False,
                        }
                    }
                elif response.status_code == 401:
                    # JWT token might be expired, try to refresh
                    try:
                        settings = self.env['res.config.settings'].create({})
                        new_jwt = settings._get_jwt_token()
                        if new_jwt != config['access_token']:
                            # Token was refreshed, try again
                            headers["Authorization"] = f"Bearer {new_jwt}"
                            response = requests.post(url, headers=headers, data=json.dumps(payload), timeout=30)
                            
                            if response.status_code in (200, 201):
                                result = response.json()
                                tryoto_order_id = result.get('id') or result.get('order_id') or result.get('reference')
                                order.tryoto_order_id = tryoto_order_id
                                order.message_post(body=_("Tryoto order created successfully. Order ID: %s") % tryoto_order_id)
                                
                                return {
                                    'type': 'ir.actions.client',
                                    'tag': 'display_notification',
                                    'params': {
                                        'title': _('Success'),
                                        'message': _('Tryoto order created successfully: %s') % tryoto_order_id,
                                        'type': 'success',
                                        'sticky': False,
                                    }
                                }
                    except:
                        pass
                    
                    raise UserError(_("Authentication failed. JWT token may be expired. Please refresh your connection in OTO Shipping settings."))
                else:
                    error_msg = response.text
                    try:
                        error_data = response.json()
                        error_msg = error_data.get('message') or error_data.get('error') or error_msg
                    except:
                        pass
                    
                    raise UserError(_("Tryoto API Error (%s): %s") % (response.status_code, error_msg))
                
            except requests.exceptions.RequestException as e:
                raise UserError(_("Connection Error: %s") % str(e))
            except json.JSONDecodeError:
                raise UserError(_("Invalid response from Tryoto API"))
            except Exception as e:
                raise UserError(_("Unexpected error: %s") % str(e))

    def _log_tryoto_message(self, message_type, details):
        """Log message to chatter for Tryoto operations"""
        if message_type == 'success':
            icon = "✅"
            title = "Tryoto Order Created Successfully"
        elif message_type == 'error':
            icon = "❌"
            title = "Tryoto Order Creation Failed"
        elif message_type == 'warning':
            icon = "⚠️"
            title = "Tryoto Order Warning"
        else:
            icon = "ℹ️"
            title = "Tryoto Order Info"
        
        body = f"{icon} <strong>{title}</strong><br/>{details}"
        self.message_post(body=_(body))

    def action_create_tryoto_order(self):
        """Create order in Tryoto system using JWT authentication"""
        for order in self:
            if not order.partner_id:
                raise UserError(_("Customer is required to create Tryoto order."))
            
            # Check if order already exists in Tryoto
            if order.tryoto_order_id:
                raise UserError(_("This order has already been sent to Tryoto. Order ID: %s") % order.tryoto_order_id)
            
            # Get company and customer references first
            company = order.company_id
            customer = order.partner_id
            
            # Validate company information more thoroughly
            order._validate_company_info()
            
            # Additional validation for required sender fields
            if not company.phone:
                raise UserError(_("Company phone number is required for Tryoto integration. Please update your company information."))
            if not company.email:
                raise UserError(_("Company email is required for Tryoto integration. Please update your company information."))
            if not company.street:
                raise UserError(_("Company street address is required for Tryoto integration. Please update your company information."))
            
            # Get API configuration with JWT token
            config = self._get_oto_api_config()
            
            # Use the correct Tryoto API endpoint based on documentation
            url = f"{config['base_url']}/createOrder"
            
            # Get delivery amount and formatted dates
            delivery_amount = order._get_delivery_amount()
            order_date_str, delivery_date_str = order._format_order_dates()
            
            # Prepare the payload according to Tryoto API documentation
            
            # Build the order payload according to Tryoto API spec
            from datetime import datetime
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

            brand_id = int(self.env['ir.config_parameter'].sudo().get_param(
                'sdm_oto_shipping_integration.brand_id', 0
            ))
            if not brand_id:
                raise UserError(_("Brand ID not configured. Please set Brand ID in settings."))

            payload = {
                "orderId": f"{order.name}-{timestamp}",  # Use unique ID to avoid conflicts
                # "orderId": order.name,  # Use unique ID to avoid conflicts
                "createShipment": False,
                "payment_method": "paid" if order._get_payment_status() == "paid" else "unpaid",
                "amount": float(order.amount_total),
                "amount_due": float(order.amount_total - sum(order.invoice_ids.filtered(lambda inv: inv.payment_state == 'paid').mapped('amount_total'))),
                "brandId": brand_id,  # You may want to make this configurable
                # "brandId": 1233,  # You may want to make this configurable
                "customsValue": str(int(order.amount_total)),
                "customsCurrency": order.currency_id.name,
                "shippingAmount": float(delivery_amount),
                "subtotal": float(order.amount_untaxed),
                "currency": order.currency_id.name,
                "shippingNotes": "Handle with care",
                "packageSize": "small",
                "packageCount": 1,
                "packageWeight": 1,
                "boxWidth": 10,
                "boxLength": 10,
                "boxHeight": 10,
                "orderDate": order_date_str,
                "deliverySlotDate": delivery_date_str,
                "deliverySlotTo": "12pm",
                "deliverySlotFrom": "2:30pm",
                # Minimal sender structure - only essential fields
                "senderName": company.name or "Default Company",
                "senderMobile": company.phone or "1234567890",
                "senderEmail": company.email or "test@company.com",
                # Customer
                "customer": {
                    "name": customer.name,
                    "email": customer.email or "",
                    "mobile": customer.phone or customer.mobile or "",
                    "address": customer.contact_address or "",
                    "district": customer.street2 or "",
                    "city": customer.city or "",
                    "buildingNo": customer.street or "",
                    "street": customer.street or "",
                    "country": customer.country_id.code if customer.country_id else "",
                    "postcode": customer.zip or "",
                    "refID": str(customer.id),
                },
                # Order Lines
                "items": [
                    {
                        "productId": line.product_id.id,
                        "name": line.product_id.name,
                        "price": float(line.price_unit),
                        "rowTotal": float(line.price_subtotal),
                        "taxAmount": float(sum(line.tax_id.mapped("amount"))),
                        "quantity": int(line.product_uom_qty),
                        "sku": line.product_id.default_code or "",
                        "image": "",
                    }
                    for line in order.order_line
                    if not line.display_type and not line.is_delivery
                ],
            }

            # Use JWT token for authentication
            headers = {
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Authorization": f"Bearer {config['access_token']}",
                "User-Agent": "Odoo-Tryoto-Integration/1.0"
            }

            try:
                import logging
                _logger = logging.getLogger(__name__)
                _logger.info(f"Creating Tryoto order with JWT authentication")
                _logger.info(f"Payload: {json.dumps(payload, indent=2)}")
                
                response = requests.post(
                    url,
                    headers=headers,
                    data=json.dumps(payload),
                    timeout=30
                )
                
                _logger.info(f"Tryoto API response: {response.status_code} - {response.text}")
                
                if response.status_code in (200, 201):
                    result = response.json()
                    
                    # Store the Tryoto order ID for future updates
                    tryoto_order_id = result.get('id') or result.get('order_id') or result.get('reference')
                    order.tryoto_order_id = tryoto_order_id
                    
                    # Add success message to chatter
                    order.message_post(
                        body=_("Tryoto order created successfully. Order ID: %s") % tryoto_order_id
                    )
                    
                    # Show success notification
                    return {
                        'type': 'ir.actions.client',
                        'tag': 'display_notification',
                        'params': {
                            'title': _('Success'),
                            'message': _('Tryoto order created successfully: %s') % tryoto_order_id,
                            'type': 'success',
                            'sticky': False,
                        }
                    }
                elif response.status_code == 401:
                    # JWT token might be expired, try to refresh
                    try:
                        settings = self.env['res.config.settings'].create({})
                        new_jwt = settings._get_jwt_token()
                        if new_jwt != config['access_token']:
                            # Token was refreshed, try again
                            headers["Authorization"] = f"Bearer {new_jwt}"
                            response = requests.post(url, headers=headers, data=json.dumps(payload), timeout=30)
                            
                            if response.status_code in (200, 201):
                                result = response.json()
                                tryoto_order_id = result.get('id') or result.get('order_id') or result.get('reference')
                                order.tryoto_order_id = tryoto_order_id
                                order.message_post(body=_("Tryoto order created successfully. Order ID: %s") % tryoto_order_id)
                                
                                return {
                                    'type': 'ir.actions.client',
                                    'tag': 'display_notification',
                                    'params': {
                                        'title': _('Success'),
                                        'message': _('Tryoto order created successfully: %s') % tryoto_order_id,
                                        'type': 'success',
                                        'sticky': False,
                                    }
                                }
                    except:
                        pass
                    
                    raise UserError(_("Authentication failed. JWT token may be expired. Please refresh your connection in OTO Shipping settings."))
                else:
                    error_msg = response.text
                    try:
                        error_data = response.json()
                        error_msg = error_data.get('message') or error_data.get('error') or error_msg
                    except:
                        pass
                    
                    raise UserError(_("Tryoto API Error (%s): %s") % (response.status_code, error_msg))
                
            except requests.exceptions.RequestException as e:
                raise UserError(_("Connection Error: %s") % str(e))
            except json.JSONDecodeError:
                raise UserError(_("Invalid response from Tryoto API"))
            except Exception as e:
                raise UserError(_("Unexpected error: %s") % str(e))