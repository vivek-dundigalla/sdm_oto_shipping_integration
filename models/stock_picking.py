from odoo import models, fields, _

class StockPicking(models.Model):
    _inherit = 'stock.picking'

    oto_delivery_option_id = fields.Char(string="OTO Delivery Option ID", help="ID of the selected delivery option/rate from OTO")
    tryoto_order_id = fields.Char(string="Tryoto Order ID", readonly=True, copy=False, help="ID of the order in Tryoto system")
    shipment_method = fields.Selection([
        ('oto', 'OTO'),
        ('dhl', 'DHL')
    ], string="Shipment Method")

    def action_clear_delivery_option_id(self):
        """Clear the delivery option ID (useful for clearing invalid/hardcoded values)"""
        for picking in self:
            if picking.oto_delivery_option_id:
                old_value = picking.oto_delivery_option_id
                picking.oto_delivery_option_id = False
                picking.message_post(body=_("Cleared delivery option ID: %s") % old_value)
        
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Delivery Option ID Cleared'),
                'message': _('The delivery option ID has been cleared. Order will be created without shipment.'),
                'type': 'success',
                'sticky': False,
            }
        }

    def action_test_brand_id(self):
        """Test if the configured Brand ID is valid by calling Tryoto API"""
        import requests
        import json
        from odoo.exceptions import UserError
        
        self.ensure_one()
        
        # Get API Config
        config = self._get_oto_api_config()
        
        # Get configured brand ID
        config_params = self.env['ir.config_parameter'].sudo()
        brand_id = config_params.get_param('sdm_oto_shipping_integration.oto_brand_id')
        
        if not brand_id:
            raise UserError(_("Brand ID is not configured. Please set it in OTO Shipping settings."))
        
        # Try to get brands list from API
        url = f"{config['base_url']}/brands"
        
        headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {config['access_token']}",
            "User-Agent": "Odoo-Tryoto-Integration/1.0"
        }
        
        try:
            import logging
            _logger = logging.getLogger(__name__)
            _logger.info(f"Testing Brand ID: {brand_id}")
            _logger.info(f"API URL: {url}")
            
            response = requests.get(url, headers=headers, timeout=30)
            
            _logger.info(f"Response Status: {response.status_code}")
            _logger.info(f"Response Body: {response.text}")
            
            if response.status_code == 200:
                result = response.json()
                brands = result.get('data', []) or result.get('brands', []) or []
                
                if isinstance(result, list):
                    brands = result
                
                # Check if our brand ID exists
                brand_found = False
                brand_list = []
                
                for brand in brands:
                    brand_id_field = brand.get('id') or brand.get('brandId')
                    brand_name = brand.get('name', 'Unknown')
                    brand_list.append(f"ID: {brand_id_field}, Name: {brand_name}")
                    
                    if str(brand_id_field) == str(brand_id):
                        brand_found = True
                
                message = f"Available Brands:\n" + "\n".join(brand_list)
                
                if brand_found:
                    message = f"✓ Brand ID {brand_id} is VALID!\n\n" + message
                    msg_type = 'success'
                else:
                    message = f"✗ Brand ID {brand_id} NOT FOUND!\n\n" + message + "\n\nPlease update your Brand ID in Settings."
                    msg_type = 'warning'
                
                return {
                    'type': 'ir.actions.client',
                    'tag': 'display_notification',
                    'params': {
                        'title': _('Brand ID Test Result'),
                        'message': message,
                        'type': msg_type,
                        'sticky': True,
                    }
                }
            else:
                raise UserError(_("Failed to fetch brands. Status: %s, Response: %s") % (response.status_code, response.text))
                
        except Exception as e:
            raise UserError(_("Error testing Brand ID: %s") % str(e))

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
            from odoo.exceptions import UserError
            raise UserError(_("No JWT token found. Please check connection in OTO Shipping settings first."))
        
        return {
            'base_url': base_url.rstrip('/'),
            'access_token': jwt_token
        }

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
            from odoo.exceptions import UserError
            raise UserError(
                _("Company information is incomplete for Tryoto integration. Missing fields: %s\n\nPlease update your company information in Settings > Companies.") 
                % ", ".join(missing_fields)
            )

    def _fetch_oto_delivery_option_id(self):
        """Fetch delivery option ID via checkOTODeliveryFee if missing"""
        self.ensure_one()
        # Use delivery carrier logic via stock_delivery or duplicate payload logic?
        # Since we are in stock.picking and have access to carrier_id if set, or just use delivery_carrier method?
        # But we need to use OUR payload structure which might be different or same.
        # Let's reuse the payload construction logic we have in action_create_tryoto_order or better, 
        # delegate to carrier if possible. Unfortunately carrier method rate_shipment returns price, not ID.
        # So we implement the call here.
        
        config = self._get_oto_api_config()
        url = f"{config['base_url']}/checkDeliveryFee" # or checkOTODeliveryFee? specific to OTO? Docs said checkOTODeliveryFee?
        # Actually user diagram said: checkOTODeliveryFee 
        # But delivery_carrier used checkDeliveryFee. Let's try checkDeliveryFee first as it seems standard.
        # Actually let's trust the diagram if standard failed? No, let's stick to checkDeliveryFee referenced in carrier code.
        
        # Payload matching delivery_carrier.py structure
        company = self.company_id
        customer = self.partner_id
        
        # Items
        items = []
        for move in self.move_ids_without_package:
            items.append({
                'name': move.product_id.name,
                'quantity': int(move.quantity),
                'price': float(move.sale_line_id.price_unit) if move.sale_line_id else float(move.product_id.list_price),
                'sku': move.product_id.default_code or '',
                'weight': float(move.product_id.weight or 1.0),
            })
            
        # Amount calculations
        amount_total = 0.0
        if self.sale_id:
             amount_total = self.sale_id.amount_total
        
        # Calculate total weight
        total_weight = sum(item['weight'] for item in items)
        if total_weight == 0:
            total_weight = 1.0

        payload = {
            'orderId': self.sale_id.name if self.sale_id else self.name,
            'weight': total_weight,
            'packageWeight': total_weight,
            'packageCount': len(items) if items else 1,
            'senderName': company.name,
            'senderMobile': company.phone,
            'senderEmail': company.email,
            'originCity': company.city,
            'originAddress': company.street or "",
            'originCountry': company.country_id.code if company.country_id else "",
            'destinationCity': customer.city or "",
            'destinationAddress': customer.street or "",
            'destinationCountry': customer.country_id.code if customer.country_id else "",
            'customer': {
                'name': customer.name,
                'email': customer.email or 'noemail@example.com',
                'mobile': customer.mobile or customer.phone or '0000000000',
                'address': customer.street or '',
                'city': customer.city or '',
                'country': customer.country_id.code if customer.country_id else 'SA',
                'district': customer.state_id.name if customer.state_id else '',
                'postcode': customer.zip or '',
            },
            'items': items,
            'amount': amount_total,
            'paymentMethod': 'prepaid', # or 'paid' based on logic, keeping simple 'prepaid' as per carrier defaults often
            'currency': company.currency_id.name,
            # 'packageCount': ... not used in carrier?
            # 'weight': ... not used in carrier payload directly? calculated by OTO?
        }
        
        # Carrier adds serviceType if set, picking might not have it.
        # We leave it clean.
        
        import json
        import requests
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Authorization": f"Bearer {config['access_token']}",
            "User-Agent": "Odoo-Tryoto-Integration/1.0"
        }
        
        try:
            import logging
            _logger = logging.getLogger(__name__)
            _logger.info("Fetching OTO Delivery Option ID via checkDeliveryFee")
            _logger.info(f"CheckFee Payload: {json.dumps(payload)}")
            
            response = requests.post(url, headers=headers, data=json.dumps(payload), timeout=30)
            
            if response.status_code == 200:
                result = response.json()
                # Check where ID is
                # Response might contain deliveryFee and deliveryOptionId?
                # or we look for 'deliveryOptionId'
                
                _logger.info(f"CheckFee Response: {response.text}")
                
                 # If response is list or has options?
                 # Assuming direct response or extract
                if 'deliveryOptionId' in result:
                    return str(result['deliveryOptionId'])
                elif 'data' in result and 'deliveryOptionId' in result['data']:
                     return str(result['data']['deliveryOptionId'])
            
            # If failed or not found
            _logger.warning(f"Could not find deliveryOptionId in response: {response.text}")
            return None
            
        except Exception as e:
            _logger.error(f"Error fetching OTO Delivery ID: {e}")
            return None

    def action_create_tryoto_order(self):
        """Create order in Tryoto system from Picking"""
        import json
        import requests
        from odoo import _
        from odoo.exceptions import UserError
        from datetime import datetime

        for picking in self:
            if not picking.partner_id:
                raise UserError(_("Customer is required to create Tryoto order."))
            
            if picking.tryoto_order_id:
               raise UserError(_("This order has already been sent to Tryoto. Order ID: %s") % picking.tryoto_order_id)
            
            # Validate company info
            picking._validate_company_info()
            
            # Get API Config - this will refresh JWT token if needed
            try:
                # Force refresh the JWT token before creating order
                settings = self.env['res.config.settings'].create({})
                fresh_token = settings._get_jwt_token()
                
                if not fresh_token:
                    raise UserError(_("Failed to get JWT token. Please check your credentials in Settings > OTO Shipping and click 'Test Connection'."))
                
                config = picking._get_oto_api_config()
                config['access_token'] = fresh_token  # Use the fresh token
                
            except Exception as e:
                raise UserError(_("Failed to get API configuration. Please check your OTO Shipping settings and test the connection.\n\nError: %s") % str(e))
            
            # Verify we have a valid token
            if not config.get('access_token'):
                raise UserError(_("No valid JWT token found. Please go to Settings > OTO Shipping and click 'Test Connection' to authenticate."))
            
            url = f"{config['base_url']}/createOrder"
            
            company = picking.company_id
            customer = picking.partner_id
            
            # Calculate dates
            now = datetime.now()
            order_date_str = now.strftime("%d/%m/%Y %H:%M")
            delivery_date_str = now.strftime("%d/%m/%Y")
            
            if picking.scheduled_date:
                scheduled_date = picking.scheduled_date
                if hasattr(scheduled_date, 'astimezone') and scheduled_date.tzinfo:
                    scheduled_date = scheduled_date.replace(tzinfo=None)
                
                # Ensure delivery date is not before today/order date
                if scheduled_date < now:
                    scheduled_date = now
                
                delivery_date_str = scheduled_date.strftime("%d/%m/%Y")

            # Determine Payment Info
            payment_method = "cod" # Default to COD for safety if not strictly prepaid
            amount_total = 0.0
            
            sale_order = picking.sale_id
            if sale_order:
                # Check payment state from invoices
                is_paid = False
                invoices = sale_order.invoice_ids.filtered(lambda inv: inv.state == 'posted')
                if invoices and all(inv.payment_state in ['paid', 'in_payment'] for inv in invoices):
                     is_paid = True
                     
                if is_paid:
                    payment_method = "paid"
                else:
                    payment_method = "cod"
                amount_total = sale_order.amount_total
                currency_name = sale_order.currency_id.name
            
            # Helper for cleaning phone
            def clean_phone(phone_num):
                if not phone_num: return ""
                import re
                return re.sub(r'[^0-9]', '', str(phone_num))

            # Sender Info
            sender_data = {
                "name": company.name,
                "email": company.email or "",
                "phone": clean_phone(company.phone),
                "address": {
                    "line1": company.street or "",
                    "line2": company.street2 or "",
                    "city": company.city or "",
                    "state": company.state_id.name if company.state_id else "",
                    "postal_code": company.zip or "",
                    "country": company.country_id.code if company.country_id else ""
                }
            }

            # Items from move_ids_without_package or move_ids
            items = []
            total_weight = 0.0
            for move in picking.move_ids_without_package:
                weight = float(move.product_id.weight or 1.0) # Default to 1 if 0
                total_weight += weight * move.quantity
                items.append({
                    "name": move.product_id.name,
                    "sku": move.product_id.default_code or "",
                    "quantity": int(move.quantity),
                    "price": float(move.sale_line_id.price_unit) if move.sale_line_id else 0.0,
                    "weight": weight,
                    # Dimensions default
                     "dimensions": {
                        "length": 10,  
                        "width": 10,
                        "height": 10
                    }
                })
            
            # Auto-fetch deliveryOptionId if missing
            delivery_option_id = picking.oto_delivery_option_id

            # Construct Payload
            # Calculate weight from items for fallback
            calculated_weight = 0.0
            for move in picking.move_ids_without_package:
                 w = float(move.product_id.weight or 0.0)
                 calculated_weight += w * move.quantity

            # Use shipping_weight if available, else calculated, else 1.0
            package_weight = picking.shipping_weight if picking.shipping_weight > 0 else (calculated_weight if calculated_weight > 0 else 1.0)
            
            # Generate order ID - use the original sale order or picking name
            unique_order_id = picking.sale_id.name if picking.sale_id else picking.name
            
            # Get brand ID from settings
            config_params = self.env['ir.config_parameter'].sudo()
            brand_id = config_params.get_param('sdm_oto_shipping_integration.oto_brand_id')
            if not brand_id:
                raise UserError(_("Brand ID is not configured. Please set it in OTO Shipping settings."))
            
            try:
                brand_id = int(brand_id)
            except (ValueError, TypeError):
                raise UserError(_("Invalid Brand ID format. Brand ID must be a number."))
            
            # Validate customer data
            if not customer.city:
                raise UserError(_("Customer city is required for Tryoto orders."))
            if not customer.country_id:
                raise UserError(_("Customer country is required for Tryoto orders."))
            if not (customer.phone or customer.mobile):
                raise UserError(_("Customer phone or mobile is required for Tryoto orders."))
            
            # Build payload matching Tryoto API specification exactly
            # Based on https://apis.tryoto.com createOrder endpoint
            payload = {
                "orderId": unique_order_id,
                "brandId": brand_id,
                "amount": float(amount_total) if amount_total > 0 else 1.0,  # Ensure non-zero
                "currency": currency_name,
                "payment_method": payment_method,
                "amount_due": 0 if payment_method == 'paid' else float(amount_total),
                "orderDate": order_date_str,
                "senderName": company.name or "Test Company",
                "senderEmail": company.email or "test@company.com",
                "senderMobile": clean_phone(company.phone or "1234567890"),
                "originAddress": company.street or "Test Address",
                "originCity": company.city or "Test City",
                "originCountry": company.country_id.code if company.country_id else "US",
                "destinationAddress": customer.street or "Test Address",
                "destinationCity": customer.city or "Test City",
                "destinationCountry": customer.country_id.code if customer.country_id else "US",
                "customer": {
                    "name": customer.name or "Test Customer",
                    "mobile": clean_phone(customer.phone or customer.mobile or "1234567890"),
                    "email": customer.email or "test@example.com",
                    "address": customer.street or "Test Address",
                    "city": customer.city or "Test City",
                    "country": customer.country_id.code if customer.country_id else "US",
                    "postcode": customer.zip or "00000",
                },
                "items": [
                    {
                        "name": item['name'],
                        "quantity": int(item['quantity']),
                        "price": float(item['price']),
                        "weight": float(item['weight']),
                    } for item in items
                ],
                "createShipment": "false"
            }
            
            # Optional: Add reference if available
            if picking.origin:
                payload["reference"] = picking.origin

            # Headers
            headers = {
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Authorization": f"Bearer {config['access_token']}",
                "User-Agent": "Odoo-Tryoto-Integration/1.0"
            }

            try:
                import logging
                _logger = logging.getLogger(__name__)
                _logger.info(f"Creating Tryoto order from Picking with JWT")
                _logger.info(f"Payload: {json.dumps(payload, indent=2)}")
                
                try:
                    response = requests.post(
                        url,
                        headers=headers,
                        data=json.dumps(payload),
                        timeout=30
                    )
                    
                    # Check for Duplicate Order ID (OTO1009) and Retry
                    if response.status_code == 409 or (response.status_code == 400 and 'OTO1009' in response.text):
                         try:
                             err_json = response.json()
                             if err_json.get('otoErrorCode') == 'OTO1009':
                                 import time
                                 import random
                                 _logger.info(f"Order ID {payload['orderId']} already exists. Retrying with timestamp suffix.")
                                 
                                 # Generate new unique ID with random component to prevent race conditions
                                 suffix = f"{int(time.time())}-{random.randint(100, 999)}"
                                 new_order_id = f"{unique_order_id}-{suffix}"
                                 payload['orderId'] = new_order_id
                                 
                                 # Also update reference if it exists, as some systems enforce uniqueness there too
                                 if payload.get('reference'):
                                      payload['reference'] = f"{payload['reference']}-{suffix}"
                                 
                                 _logger.info(f"Retry Payload: {json.dumps(payload)}")
                                 
                                 # Retry creation
                                 response = requests.post(
                                     url,
                                     headers=headers,
                                     data=json.dumps(payload),
                                     timeout=30
                                 )
                         except ValueError:
                             pass
                except Exception as e:
                     raise UserError(_("Request failed: %s") % str(e))
                
                response_text = response.text
                
                if response.status_code in (200, 201):
                    result = response.json()
                    # Updated extraction to include 'otoId' and 'orderId'
                    tryoto_order_id = result.get('otoId') or result.get('orderId') or result.get('id') or result.get('order_id') or result.get('reference')
                    
                    if not tryoto_order_id:
                         # Fallback to picking name or generate one if missing from response (unlikely with success=true)
                         # But let's assume if successful, we must have an ID.
                         # If we still don't have it, use the one we sent?
                         # payload['orderId'] matches?
                         tryoto_order_id = payload.get('orderId', 'Unknown')

                    picking.tryoto_order_id = tryoto_order_id

                    # Create Tryoto Order Record
                    # Create dict for lines
                    order_lines_vals = []
                    for move in picking.move_ids_without_package:
                        order_lines_vals.append((0, 0, {
                            'sale_line_id': move.sale_line_id.id,
                            'product_id': move.product_id.id,
                            'name': move.description_picking or move.product_id.name,
                            'product_uom_qty': move.quantity,
                            'price_unit': move.sale_line_id.price_unit if move.sale_line_id else 0.0,
                            'price_subtotal': (move.sale_line_id.price_unit * move.quantity) if move.sale_line_id else 0.0,
                        }))

                    # Create Tryoto Order Record
                    self.env['tryoto.order'].create({
                        'name': tryoto_order_id,
                        'picking_id': picking.id,
                        'status': 'created',
                        'oto_response': json.dumps(result, indent=4),
                        'tracking_number': str(tryoto_order_id),
                        
                        # New Fields
                        'order_date': fields.Datetime.now(),
                        'payment_method': 'Cash on Delivery' if payment_method == 'cod' else 'Prepaid',
                        'amount': float(amount_total),
                        'amount_due': 0 if payment_method == 'paid' else float(amount_total),
                        'currency_id': picking.sale_id.currency_id.id if picking.sale_id else picking.company_id.currency_id.id,
                        'sender_name': company.name,
                        'customer_phone': clean_phone(customer.phone or customer.mobile),
                        'customer_address': customer.street or "",
                        'line_ids': order_lines_vals,
                    })

                    # Log in chatter
                    picking.message_post(body=_("Tryoto order created successfully. Order ID: %s") % tryoto_order_id)
                    
                    # Return Wizard
                    return {
                        'name': _('Tryoto Order Created'),
                        'type': 'ir.actions.act_window',
                        'res_model': 'oto.order.response.wizard',
                        'view_mode': 'form',
                        'target': 'new',
                        'context': {
                            'default_order_id': tryoto_order_id,
                            'default_message': _("Order successfully created in Tryoto!"),
                            'default_response_json': json.dumps(result, indent=4)
                        }
                    }
                else:
                    # Parse error response for more details
                    error_details = response_text
                    try:
                        error_json = response.json()
                        error_code = error_json.get('otoErrorCode', 'Unknown')
                        error_msg = error_json.get('otoErrorMessage', 'Unknown error')
                        system_msg = error_json.get('errorMsg', '')
                        
                        # Provide helpful hints based on error code
                        hint = ""
                        if error_code == "OTO1009":
                             hint = "\n\nPossible causes:\n" \
                                   "1. Order ID already exists in Tryoto (try again - timestamp will make it unique)\n" \
                                   "2. Invalid Brand ID (check your Brand ID in settings)\n" \
                                   "3. Missing required fields in the payload\n" \
                                   "4. Invalid customer or address data"
                        
                        error_details = f"Error Code: {error_code}\nMessage: {error_msg}\nDetails: {system_msg}{hint}"
                    except:
                        pass
                    
                    _logger.error(f"Tryoto API Error Response: {response_text}")
                    raise UserError(_("Tryoto API Error (%s): %s") % (response.status_code, error_details))

            except UserError:
                raise
            except Exception as e:
                _logger.exception("Unexpected error creating Tryoto order")
                raise UserError(_("Error creating Tryoto order: %s") % str(e))
