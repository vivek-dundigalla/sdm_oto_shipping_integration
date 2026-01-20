from odoo import fields, models, _
from odoo.exceptions import UserError
import requests

class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    oto_api_username = fields.Char(string='OTO Username', config_parameter='sdm_oto_shipping_integration.oto_api_username')
    oto_api_password = fields.Char(string='OTO Password', config_parameter='sdm_oto_shipping_integration.oto_api_password')
    oto_api_base_url = fields.Char(string='OTO Base URL', config_parameter='sdm_oto_shipping_integration.oto_api_base_url', default='https://api.tryoto.com/rest/v2')
    oto_refresh_token = fields.Char(string='OTO Refresh Token', config_parameter='sdm_oto_shipping_integration.oto_refresh_token')
    oto_access_token = fields.Char(string='OTO Access Token', config_parameter='sdm_oto_shipping_integration.oto_access_token')
    oto_brand_id = fields.Char(string='OTO Brand ID', config_parameter='sdm_oto_shipping_integration.oto_brand_id', help='Your Tryoto Brand ID (required for creating orders)')
    oto_test_mode = fields.Boolean(string='Test Mode', config_parameter='sdm_oto_shipping_integration.oto_test_mode')
    oto_test_api_base_url = fields.Char(string='OTO Test Base URL', config_parameter='sdm_oto_shipping_integration.oto_test_api_base_url', default='https://staging-api.tryoto.com/rest/v2')
    oto_webhook_url = fields.Char(string='Webhook URL', compute='_compute_webhook_url', readonly=True)
    oto_webhook_secret = fields.Char(string='Webhook Secret', config_parameter='sdm_oto_shipping_integration.oto_webhook_secret')
    oto_webhook_auth_key = fields.Char(string='Webhook Auth Key', config_parameter='sdm_oto_shipping_integration.oto_webhook_auth_key')

    def _compute_webhook_url(self):
        """Compute the webhook URL for Tryoto"""
        for record in self:
            base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url')
            record.oto_webhook_url = f"{base_url}/tryoto/webhook"

    def action_generate_webhook_secret(self):
        """Generate a new webhook secret"""
        import secrets
        import string
        
        # Generate a secure random string
        alphabet = string.ascii_letters + string.digits
        secret = ''.join(secrets.choice(alphabet) for _ in range(32))
        
        self.env['ir.config_parameter'].sudo().set_param('sdm_oto_shipping_integration.oto_webhook_secret', secret)
        self.oto_webhook_secret = secret
        
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Webhook Secret Generated'),
                'message': _('New webhook secret has been generated successfully.'),
                'type': 'success',
                'sticky': False,
            }
        }

    def action_generate_webhook_auth_key(self):
        """Generate a new webhook auth key"""
        import secrets
        import string
        
        # Generate a secure random string
        alphabet = string.ascii_letters + string.digits
        key = ''.join(secrets.choice(alphabet) for _ in range(32))
        
        self.env['ir.config_parameter'].sudo().set_param('sdm_oto_shipping_integration.oto_webhook_auth_key', key)
        self.oto_webhook_auth_key = key
        
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Webhook Auth Key Generated'),
                'message': _('New webhook authorization key has been generated successfully.'),
                'type': 'success',
                'sticky': False,
            }
        }

    def action_register_webhook(self):
        """Register the webhook with Tryoto via API"""
        self.ensure_one()
        
        # Ensure we have a URL and keys
        if not self.oto_webhook_url:
            self._compute_webhook_url()
            
        if not self.oto_webhook_url:
            raise UserError(_("Could not determine Webhook URL."))
            
        if not self.oto_webhook_secret:
            self.action_generate_webhook_secret()
            
        if not self.oto_webhook_auth_key:
            self.action_generate_webhook_auth_key()
            
        # Get access token
        access_token = self._get_jwt_token()
        if not access_token:
            raise UserError(_("Could not authenticate with OTO. Please check your credentials."))
            
        # Prepare endpoint
        base_url = self.oto_api_base_url
        if self.oto_test_mode:
            base_url = self.oto_test_api_base_url
        
        api_url = f"{base_url.rstrip('/')}/webhook"
        
        # Prepare payload
        payload = {
            "method": "post",
            "url": self.oto_webhook_url,
            "secretKey": self.oto_webhook_secret,
            "authorizationKey": self.oto_webhook_auth_key,
            "webhookType": "orderStatus",
            "timestampFormat": "yyyy-MM-dd HH:mm:ss"
        }
        
        try:
            headers = {
                'Authorization': f'Bearer {access_token}',
                'Content-Type': 'application/json'
            }
            
            response = requests.post(api_url, json=payload, headers=headers, timeout=30)
            
            if response.status_code in (200, 201):
                data = response.json()
                if data.get('success'):
                    return {
                        'type': 'ir.actions.client',
                        'tag': 'display_notification',
                        'params': {
                            'title': _('Webhook Registered'),
                            'message': _('Webhook successfully registered with ID: %s') % data.get('id'),
                            'type': 'success',
                            'sticky': False,
                        }
                    }
                else:
                    raise UserError(_("Failed to register webhook: %s") % data.get('message', 'Unknown error'))
            else:
                raise UserError(_("Failed to register webhook. Status: %s. Response: %s") % (response.status_code, response.text))
                
        except Exception as e:
            raise UserError(_("Error registering webhook: %s") % str(e))

    def _get_jwt_token(self):
        """Get or refresh JWT token for Tryoto API"""
        config = self.env['ir.config_parameter'].sudo()
        
        base_url = config.get_param('sdm_oto_shipping_integration.oto_api_base_url', 'https://api.tryoto.com/rest/v2')
        test_mode = config.get_param('sdm_oto_shipping_integration.oto_test_mode', False)
        
        if test_mode:
            base_url = config.get_param('sdm_oto_shipping_integration.oto_test_api_base_url', 'https://staging-api.tryoto.com/rest/v2')
        
        username = config.get_param('sdm_oto_shipping_integration.oto_api_username')
        password = config.get_param('sdm_oto_shipping_integration.oto_api_password')
        refresh_token = config.get_param('sdm_oto_shipping_integration.oto_refresh_token')
        
        # Try to get JWT token using different methods
        jwt_endpoints = [
            '/auth/login',
            '/auth/token', 
            '/login',
            '/token',
            '/api/auth/login',
            '/api/token'
        ]
        
        for endpoint in jwt_endpoints:
            try:
                url = base_url.rstrip('/') + endpoint
                
                # Try different payload formats for JWT authentication
                payloads = []
                
                if username and password:
                    payloads.extend([
                        {"username": username, "password": password},
                        {"email": username, "password": password},
                        {"login": username, "password": password},
                        {"user": username, "password": password}
                    ])
                
                if refresh_token:
                    payloads.extend([
                        {"refresh_token": refresh_token},
                        {"refreshToken": refresh_token},
                        {"token": refresh_token}
                    ])
                
                for payload in payloads:
                    try:
                        response = requests.post(
                            url,
                            json=payload,
                            headers={'Content-Type': 'application/json'},
                            timeout=30
                        )
                        
                        if response.status_code in (200, 201):
                            data = response.json()
                            # Look for JWT token in different possible fields
                            jwt_token = (data.get('access_token') or 
                                       data.get('accessToken') or 
                                       data.get('token') or 
                                       data.get('jwt') or
                                       data.get('authToken'))
                            
                            if jwt_token:
                                # Save the JWT token
                                config.set_param('sdm_oto_shipping_integration.oto_access_token', jwt_token)
                                return jwt_token
                                
                    except Exception:
                        continue
                        
            except Exception:
                continue
        
        # If no JWT token could be obtained, return the existing access token
        return config.get_param('sdm_oto_shipping_integration.oto_access_token')

    def action_check_connection(self):
        self.ensure_one()
        
        base_url = self.oto_api_base_url
        if self.oto_test_mode:
            base_url = self.oto_test_api_base_url
        
        base_url = (base_url or 'https://api.tryoto.com/rest/v2').rstrip('/')
        
        # First, let's try a simple API health check or info endpoint
        try:
            # Try common health/info endpoints first
            health_endpoints = ['/health', '/info', '/status', '/ping', '/', '/api/info']
            
            for endpoint in health_endpoints:
                try:
                    url = base_url + endpoint
                    response = requests.get(url, timeout=10)
                    if response.status_code == 200:
                        # Base URL is reachable
                        break
                except:
                    continue
            else:
                # If no health endpoint works, continue with authentication
                pass
                
        except Exception:
            pass
        
        # If we have a refresh token, try to use it
        if self.oto_refresh_token:
            return self._try_refresh_token(base_url)
        
        # If we have username/password, try to authenticate
        elif self.oto_api_username and self.oto_api_password:
            return self._try_login_authentication(base_url)
        
        else:
            raise UserError(_("Please provide either a Refresh Token or Username/Password credentials."))
    
    def _try_refresh_token(self, base_url):
        """Try to authenticate using refresh token"""
        # More comprehensive list of possible refresh token endpoints and formats
        endpoints_to_try = [
            # Standard REST patterns
            ('/refreshToken', {'refreshToken': self.oto_refresh_token}),
            ('/refresh-token', {'refresh_token': self.oto_refresh_token}),
            ('/auth/refresh', {'refreshToken': self.oto_refresh_token}),
            ('/auth/refresh-token', {'refreshToken': self.oto_refresh_token}),
            ('/token/refresh', {'refreshToken': self.oto_refresh_token}),
            ('/api/refresh', {'refreshToken': self.oto_refresh_token}),
            ('/api/auth/refresh', {'refreshToken': self.oto_refresh_token}),
            # Alternative formats
            ('/refreshToken', {'refresh_token': self.oto_refresh_token}),
            ('/auth/refresh', {'refresh_token': self.oto_refresh_token}),
            # With additional parameters that might be expected
            ('/refreshToken', {
                'refreshToken': self.oto_refresh_token,
                'url': base_url,
                'grant_type': 'refresh_token'
            }),
            ('/auth/refresh', {
                'refreshToken': self.oto_refresh_token,
                'url': base_url
            }),
        ]
        
        last_error = None
        
        for endpoint, payload in endpoints_to_try:
            try:
                url = base_url + endpoint
                
                # Try both POST with JSON and form data
                for content_type, data_param in [
                    ('application/json', 'json'),
                    ('application/x-www-form-urlencoded', 'data')
                ]:
                    try:
                        headers = {'Content-Type': content_type}
                        kwargs = {data_param: payload, 'headers': headers, 'timeout': 30}
                        
                        response = requests.post(url, **kwargs)
                        
                        if response.status_code in (200, 201):
                            try:
                                data = response.json()
                                access_token = data.get('accessToken') or data.get('access_token') or data.get('token')
                                
                                if access_token:
                                    self.env['ir.config_parameter'].sudo().set_param('sdm_oto_shipping_integration.oto_access_token', access_token)
                                    
                                    return {
                                        'type': 'ir.actions.client',
                                        'tag': 'display_notification',
                                        'params': {
                                            'title': _('Connection Successful'),
                                            'message': _('Successfully connected using refresh token and retrieved Access Token.'),
                                            'type': 'success',
                                            'sticky': False,
                                        }
                                    }
                            except ValueError:
                                # Response is not JSON
                                last_error = _("Invalid JSON response from %s") % url
                                continue
                        else:
                            last_error = _("HTTP Error (%s) from %s: %s") % (response.status_code, url, response.text)
                            
                    except Exception as e:
                        last_error = _("Request error for %s: %s") % (url, str(e))
                        continue
                        
            except Exception as e:
                last_error = _("Connection error: %s") % str(e)
                continue
        
        # If refresh token failed, try login method
        if self.oto_api_username and self.oto_api_password:
            return self._try_login_authentication(base_url)
        else:
            raise UserError(_("Refresh token authentication failed. Last error: %s") % (last_error or "Unknown error"))
    
    def _try_login_authentication(self, base_url):
        """Try to authenticate using username/password"""
        login_endpoints = [
            # Standard login endpoints with different payload formats
            ('/login', {'username': self.oto_api_username, 'password': self.oto_api_password}),
            ('/auth/login', {'username': self.oto_api_username, 'password': self.oto_api_password}),
            ('/authenticate', {'username': self.oto_api_username, 'password': self.oto_api_password}),
            ('/api/login', {'username': self.oto_api_username, 'password': self.oto_api_password}),
            ('/api/auth/login', {'username': self.oto_api_username, 'password': self.oto_api_password}),
            # Email-based login
            ('/login', {'email': self.oto_api_username, 'password': self.oto_api_password}),
            ('/auth/login', {'email': self.oto_api_username, 'password': self.oto_api_password}),
            # With additional parameters
            ('/login', {
                'username': self.oto_api_username, 
                'password': self.oto_api_password,
                'url': base_url,
                'grant_type': 'password'
            }),
            ('/auth/login', {
                'email': self.oto_api_username, 
                'password': self.oto_api_password,
                'url': base_url
            }),
        ]
        
        last_error = None
        
        for endpoint, payload in login_endpoints:
            try:
                url = base_url + endpoint
                
                # Try both POST with JSON and form data
                for content_type, data_param in [
                    ('application/json', 'json'),
                    ('application/x-www-form-urlencoded', 'data')
                ]:
                    try:
                        headers = {'Content-Type': content_type}
                        kwargs = {data_param: payload, 'headers': headers, 'timeout': 30}
                        
                        response = requests.post(url, **kwargs)
                        
                        if response.status_code in (200, 201):
                            try:
                                data = response.json()
                                access_token = data.get('accessToken') or data.get('access_token') or data.get('token')
                                refresh_token = data.get('refreshToken') or data.get('refresh_token')
                                
                                if access_token:
                                    # Save both tokens
                                    self.env['ir.config_parameter'].sudo().set_param('sdm_oto_shipping_integration.oto_access_token', access_token)
                                    if refresh_token:
                                        self.env['ir.config_parameter'].sudo().set_param('sdm_oto_shipping_integration.oto_refresh_token', refresh_token)
                                        # Update the current record
                                        self.oto_refresh_token = refresh_token
                                    
                                    return {
                                        'type': 'ir.actions.client',
                                        'tag': 'display_notification',
                                        'params': {
                                            'title': _('Connection Successful'),
                                            'message': _('Successfully authenticated and retrieved tokens.'),
                                            'type': 'success',
                                            'sticky': False,
                                        }
                                    }
                            except ValueError:
                                # Response is not JSON
                                last_error = _("Invalid JSON response from %s") % url
                                continue
                        else:
                            last_error = _("HTTP Error (%s) from %s: %s") % (response.status_code, url, response.text)
                            
                    except Exception as e:
                        last_error = _("Request error for %s: %s") % (url, str(e))
                        continue
                        
            except Exception as e:
                last_error = _("Connection error: %s") % str(e)
                continue
        
        raise UserError(_("Authentication failed. Last error: %s") % (last_error or "Unknown error"))

    def action_refresh_tryoto_token(self):
        """Manually refresh the Tryoto access token"""
        try:
            # Use the existing connection test method which handles token refresh
            result = self.action_check_connection()
            return result
        except Exception as e:
            raise UserError(_("Failed to refresh token: %s") % str(e))
