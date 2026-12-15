#!/usr/bin/env python3
"""
ForgeWeb Local Server
Enhanced server for the admin interface with site generation and preview capabilities.
"""

import json
import os
import sys
import shutil
import subprocess
import re
from http.server import HTTPServer, SimpleHTTPRequestHandler, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs, unquote
from datetime import datetime
import threading
import argparse
from pathlib import Path
import zipfile
import xml.etree.ElementTree as ET
from jinja2 import Environment, FileSystemLoader, TemplateNotFound

from sites import SiteError, SiteManager, is_forgeweb_install

try:
    import analytics_api
except Exception as e:
    analytics_api = None
    print(f"⚠️  Analytics module unavailable: {e}")

try:
    import requests
except ImportError:
    requests = None
    print("⚠️  requests library not installed. GitHub integration will be limited.")

try:
    from dotenv import load_dotenv
    # Load environment variables from .env file
    env_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), '.env')
    if os.path.exists(env_path):
        load_dotenv(env_path)
        print(f"✓ Loaded environment variables from {env_path}")
except ImportError:
    load_dotenv = None
    print("⚠️  python-dotenv not installed. Using system environment variables only.")

SITE_PARAM = 'fw_site'
SITE_HEADER = 'X-ForgeWeb-Site'


class ForgeWebHandler(BaseHTTPRequestHandler):
    # Shared by all requests; built on first use so .env is loaded first.
    sites = None
    last_site_id = ''  # last site opened in the browser; page views and previews only

    def __init__(self, *args, **kwargs):
        self.admin_dir = os.path.dirname(os.path.abspath(__file__))
        # ForgeWeb directory (parent of admin/)
        forge_web_dir = os.path.dirname(self.admin_dir)
        # GitHub Pages repo root (parent of ForgeWeb/)
        
        # Initialize Jinja2 template environment
        template_dir = os.path.join(self.admin_dir, 'templates')
        self.jinja_env = Environment(
            loader=FileSystemLoader(template_dir),
            autoescape=True,
            trim_blocks=True,
            lstrip_blocks=True
        )
        if ForgeWebHandler.sites is None:
            ForgeWebHandler.sites = SiteManager(forge_web_dir)
        self.site = None
        super().__init__(*args, **kwargs)

    # ── Site selection ─────────────────────────────────────

    def _use_site(self, site):
        """Point this request at one site: content, database, config and git."""
        self.site = self.sites.prepare(site)
        self.state_dir = site.state_dir
        self.website_root = site.website_root
        self.db = site.db
        if site.single:
            # Create the docs/ layout GitHub Pages expects if it is missing.
            for sub in (('articles',), ('assets', 'css'), ('assets', 'images')):
                os.makedirs(os.path.join(self.website_root, *sub), exist_ok=True)
            self._initialize_repo()

    def _requested_site_id(self):
        """The site this request is for.

        Admin pages send the header with every API call and put the parameter on their
        links, so a page always works on the site it was opened for. The last opened site
        only fills in for page views and previews (their images and CSS carry neither); it
        is never used for writes, because another tab may have changed it.
        """
        site_id = (self.headers.get(SITE_HEADER) or '').strip()
        if site_id or self.path.startswith('/api/'):
            return site_id
        param = parse_qs(urlparse(self.path).query).get(SITE_PARAM)
        if param:
            return param[0]
        return ForgeWebHandler.last_site_id if self.command == 'GET' else ''

    def _select_site(self):
        """Choose the site for this request. Returns False when a reply was already sent."""
        if not self.sites.multi:
            self._use_site(self.sites.get())
            return True
        site_id = self._requested_site_id()
        try:
            self._use_site(self.sites.get(site_id))
        except SiteError as e:
            if self.path.startswith('/api/') or self.command != 'GET':
                self.send_json_error(404 if site_id else 400, str(e))
            else:
                self.serve_site_picker()
            return False
        if not self.path.startswith('/api/'):
            ForgeWebHandler.last_site_id = site_id
        return True

    def serve_site_picker(self):
        sites, error = [], ''
        try:
            sites = self.sites.all()
        except SiteError as e:
            error = str(e)
        self.render_template('site-picker.html', sites=sites, error=error, sites_dir=self.sites.sites_dir)

    def handle_sites_list(self):
        """GET /api/sites — the managed sites (works before one is selected)."""
        try:
            sites = self.sites.all()
        except SiteError as e:
            self.send_json_error(500, str(e))
            return
        self.send_json_response({
            'multi': self.sites.multi,
            'sites': [{'id': s.id, 'name': s.name, 'url': s.url, 'website_root': s.website_root,
                       'has_homepage': os.path.isfile(os.path.join(s.website_root, 'index.html'))}
                      for s in sites],
        })

    def _initialize_repo(self):
        """Initialize GitHub Pages repository with .gitignore"""
        repo_root = self.site.repo_root
        gitignore_path = os.path.join(repo_root, '.gitignore')
        
        if not os.path.exists(gitignore_path):
            gitignore_content = """# ForgeWeb GitHub Pages Repository
# Only the docs/ folder gets deployed to GitHub Pages

# ForgeWeb admin tools (not deployed)
ForgeWeb/

# Database and config (local only)
*.db
*.sqlite
*.sqlite3
admin/

# Python
__pycache__/
*.py[cod]
*$py.class
*.so
venv/
env/
.venv/
.env
.env.local

# OS Files
.DS_Store
Thumbs.db
*.swp
*.swo
*~

# Editor files
.vscode/
.idea/
*.sublime-project
*.sublime-workspace

# Temporary files
*.tmp
*.bak
*.cache
.pytest_cache/
*.log
"""
            with open(gitignore_path, 'w') as f:
                f.write(gitignore_content)
            print(f"✓ Created .gitignore in repository root")
            print(f"  └─ ForgeWeb/ and admin files will not be committed")
    
    def load_branding_config(self):
        """Load branding configuration from site-config.json and branding-config.json"""
        branding = {
            'primaryColor': '#1b5fa3',
            'secondaryColor': '#144a84',
            'accentColor': '#f9943b',
            'darkColor': '#1F2937',
            'lightColor': '#F3F4F6',
            'font': 'Inter'
        }
        
        # Load from site-config.json
        site_config_path = os.path.join(self.state_dir, 'site-config.json')
        if os.path.exists(site_config_path):
            try:
                with open(site_config_path, 'r', encoding='utf-8') as f:
                    site_config = json.load(f)
                    if 'branding' in site_config:
                        branding.update(site_config['branding'])
            except Exception as e:
                print(f"Warning: Could not load site-config.json: {e}")
        
        # Load from branding-config.json (takes precedence)
        branding_config_path = os.path.join(self.state_dir, 'branding-config.json')
        if os.path.exists(branding_config_path):
            try:
                with open(branding_config_path, 'r', encoding='utf-8') as f:
                    branding_config = json.load(f)
                    if 'colors' in branding_config:
                        colors = branding_config['colors']
                        if 'primary' in colors:
                            branding['primaryColor'] = colors['primary']
                        if 'secondary' in colors:
                            branding['secondaryColor'] = colors['secondary']
                    if 'typography' in branding_config:
                        typography = branding_config['typography']
                        if 'headingFont' in typography:
                            branding['font'] = typography['headingFont']
            except Exception as e:
                print(f"Warning: Could not load branding-config.json: {e}")
        
        return branding
    
    def get_config_value(self, key, default=None):
        """Get configuration value from environment or config file"""
        # The site's own .env, then (single-site installs) the process environment.
        # With several sites, shared variables such as LOGO_PATH would leak between them.
        env_value = self.site.env().get(key)
        if env_value is None and self.site.single:
            env_value = os.getenv(key)
        if env_value is not None:
            return env_value
        
        # Then check site config
        config_path = os.path.join(self.state_dir, 'site-config.json')
        if os.path.exists(config_path):
            try:
                with open(config_path, 'r') as f:
                    config = json.load(f)
                    return config.get(key.lower(), default)
            except:
                pass
        
        return default

    def do_GET(self):
        """Handle GET requests for both admin and preview"""
        parsed_path = urlparse(self.path)

        if parsed_path.path == '/api/sites':
            self.handle_sites_list()
            return
        # Shared admin assets (css, js, images) do not depend on a site
        if parsed_path.path.startswith(('/admin/css/', '/admin/js/')):
            self.serve_admin_file(parsed_path.path)
            return
        if self.sites.multi and parsed_path.path == '/admin/sites.html':
            self.serve_site_picker()
            return
        if not self._select_site():
            return

        # Handle /admin redirect (without trailing slash)
        if self.path == '/admin':
            self.send_response(301)
            self.send_header('Location', '/admin/')
            self.end_headers()
            return
        
        if self.path.startswith('/admin/'):
            # Serve admin files
            self.serve_admin_file(parsed_path.path)
        elif self.path.startswith('/preview/'):
            # Serve preview of generated site
            preview_path = parsed_path.path.replace('/preview/', '')
            self.serve_preview_file(preview_path)
        elif self.path.startswith('/api/analytics/'):
            self.handle_analytics_get(parsed_path)
        elif self.path.startswith('/api/'):
            # Handle API requests
            self.handle_api_get_request()
        else:
            # Serve generated site files (main website)
            self.serve_site_file(parsed_path.path)

    def do_POST(self):
        """Handle POST requests for API endpoints"""
        if not self._select_site():
            return
        if self.path == '/api/github/commit':
            self.handle_github_commit()
        elif self.path == '/api/github/push':
            self.handle_github_push()
        elif self.path == '/api/save-file':
            self.handle_save_file()
        elif self.path == '/api/create-preview':
            self.handle_create_preview()
        elif self.path == '/api/upload':
            self.handle_upload()
        elif self.path == '/api/ai-generate':
            self.handle_ai_generate()
        elif self.path == '/api/setup-site' or self.path == '/api/site-setup':
            self.handle_setup_site()
        elif self.path == '/api/design-system':
            self.handle_design_system()
        elif self.path == '/api/branding':
            self.handle_branding_request()
        elif self.path == '/api/social-accounts':
            self.handle_social_accounts()
        elif self.path == '/api/settings':
            self.handle_settings()
        elif self.path == '/api/menu/import-seed':
            self.handle_menu_import_seed()
        elif self.path == '/api/menu/next-dish-asset-id':
            self.handle_menu_next_dish_asset_id()
        elif self.path == '/api/import-html':
            self.handle_html_import()
        elif self.path == '/api/navigation':
            self.handle_navigation_add()
        elif self.path.startswith('/api/navigation/'):
            self.handle_navigation_update()
        elif self.path.startswith('/api/analytics/'):
            self.handle_analytics_post()
        elif self.path.startswith('/api/'):
            self.handle_api_request()
        else:
            self.send_error(404, "API endpoint not found")
    
    def do_PUT(self):
        """Handle PUT requests for updates"""
        if not self._select_site():
            return
        if self.path.startswith('/api/navigation/'):
            self.handle_navigation_update()
        else:
            self.send_error(404, "API endpoint not found")
    
    def do_DELETE(self):
        """Handle DELETE requests"""
        if not self._select_site():
            return
        if self.path.startswith('/api/navigation/'):
            self.handle_navigation_delete()
        else:
            self.send_error(404, "API endpoint not found")

    def render_template(self, template_name, **context):
        """Render a Jinja2 template with context"""
        try:
            template = self.jinja_env.get_template(template_name)
            html = template.render(**context)
            
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(html.encode('utf-8'))
            return True
        except TemplateNotFound:
            self.send_error(404, f"Template not found: {template_name}")
            return False
        except Exception as e:
            self.send_error(500, f"Template error: {str(e)}")
            return False
    
    def serve_admin_file(self, path):
        """Serve admin interface files with template support"""
        # Remove /admin/ prefix
        file_path = path[7:] if path.startswith('/admin/') else path
        
        if not file_path or file_path == '/':
            file_path = 'index.html'
        
        # Map URLs to template files - ALL admin pages use templates now
        template_pages = {
            'index.html': 'dashboard.html',
            'site-setup.html': 'site-setup.html',
            'design-chooser.html': 'design-chooser.html',
            'branding-manager.html': 'branding-manager.html',
            'navigation-manager.html': 'navigation-manager.html',
            'page-editor.html': 'page-editor.html',
            'editor.html': 'editor.html',
            'articles-manager.html': 'articles-manager.html',
            'menu-manager.html': 'menu-manager.html',
            'html-import.html': 'html-import.html',
            'media-library.html': 'media-library.html',
            'settings.html': 'settings.html',
            'social.html': 'social.html',
            'deploy.html': 'deploy.html',
            'analytics.html': 'analytics.html'
        }
        
        if file_path in template_pages:
            # Use template rendering
            context = self.get_template_context()
            context['current_page'] = file_path.replace('.html', '')
            
            if self.render_template(template_pages[file_path], **context):
                return
        
        if file_path == 'site-config.json':
            full_path = os.path.join(self.state_dir, file_path)
        else:
            # Fall back to serving static files (CSS, JS, images, etc.)
            full_path = os.path.realpath(os.path.join(self.admin_dir, file_path))
            rel = os.path.relpath(full_path, os.path.realpath(self.admin_dir))
            # Never the .env beside admin/, the database or saved config (they hold tokens)
            if rel.startswith('..') or rel.endswith(('.db', '.json')) or '/.' in f'/{rel}':
                self.send_error(404, f"Admin file not found: {file_path}")
                return

        if os.path.exists(full_path) and os.path.isfile(full_path):
            self.serve_file(full_path)
        else:
            self.send_error(404, f"Admin file not found: {file_path}")
    
    def get_template_context(self):
        """Get common context for all templates"""
        context = {
            'site_name': 'ForgeWeb',
            'version': '2.0',
            'current_year': datetime.now().year,
            'page_count': 0,
            'article_count': 0,
            'nav_count': 0,
            'branding': {},
            'multi_site': self.sites.multi,
            'site_id': '' if self.site.single else self.site.id,
            'site_root': self.website_root,
            'sites': self.sites.all() if self.sites.multi else [],
        }
        if self.sites.multi:
            context['site_name'] = self.site.name
            context['site_url'] = self.site.url

        # Add site config and counts if available
        if self.db:
            # Load common site settings
            site_name = self.db.get_site_config('site_name')
            if site_name:
                context['site_name'] = site_name
            
            site_config = self.db.get_site_config('site')
            if isinstance(site_config, dict):
                context['site_name'] = site_config.get('name', context['site_name'])
                context['site_url'] = site_config.get('url', '')
            
            site_url = self.db.get_site_config('site_url')
            if site_url:
                context['site_url'] = site_url
            
            # Load branding for templates
            try:
                branding_data = self.db.get_site_config('branding')
                if isinstance(branding_data, dict):
                    context['branding'] = {
                        'primary_color': branding_data.get('primaryColor', ''),
                        'secondary_color': branding_data.get('secondaryColor', ''),
                        'accent_color': branding_data.get('accentColor', ''),
                    }
            except Exception:
                pass
            
            # Load counts for dashboard
            try:
                pages = self.db.get_all_pages()
                context['page_count'] = len(pages) if pages else 0
            except Exception:
                pass
            try:
                articles = self.db.get_all_articles()
                context['article_count'] = len(articles) if articles else 0
            except Exception:
                pass
            try:
                nav_items = self.db.get_navigation_items(active_only=False)
                context['nav_count'] = len(nav_items) if nav_items else 0
            except Exception:
                pass
        
        return context

    def _forge_dir(self):
        return os.path.realpath(os.path.dirname(self.admin_dir))

    def _is_private_site_path(self, full_path):
        """True for files a site preview must never serve.

        When the repo root is published, the root also holds .git and maybe a copy of
        ForgeWeb (its .env carries tokens), so refuse any ForgeWeb install, any dotfile or
        dot-directory, and anything that resolves outside the website root.
        """
        real = os.path.realpath(full_path)
        root = os.path.realpath(self.website_root)
        if real != root and not real.startswith(root + os.sep):
            return True
        forge = self._forge_dir()
        # In multi-site mode the site itself is inside ForgeWeb (sites/<checkout>).
        if not (root + os.sep).startswith(forge + os.sep) and (real + os.sep).startswith(forge + os.sep):
            return True
        folder = root
        for part in os.path.relpath(real, root).split(os.sep):
            if part in ('', '.'):
                continue
            folder = os.path.join(folder, part)
            if part.startswith('.') or is_forgeweb_install(folder):
                return True
        return False

    def serve_site_file(self, path):
        """Serve generated site files, mapping directory requests to index.html"""
        if not path or path == '/':
            path = 'index.html'
        elif path.startswith('/'):
            path = path[1:]

        # If path ends with '/', treat as directory and append 'index.html'
        if path.endswith('/') or (os.path.isdir(os.path.join(self.website_root, path))):
            path = os.path.join(path, 'index.html')

        full_path = os.path.join(self.website_root, path)

        if self._is_private_site_path(full_path):
            self.send_error(404, f"Page not found: {path}")
            return
        if os.path.exists(full_path) and os.path.isfile(full_path):
            self.serve_file(full_path)
        else:
            # Try to serve 404.html if it exists
            error_404_path = os.path.join(self.website_root, '404.html')
            if os.path.exists(error_404_path):
                self.send_response(404)
                self.serve_file(error_404_path, send_response=False)
            else:
                self.send_error(404, f"Page not found: {path}")

    def serve_preview_file(self, path):
        """Serve preview files (same as site files but with different URL structure)"""
        self.serve_site_file(path)

    def serve_file(self, file_path, send_response=True):
        """Serve a file with appropriate headers"""
        try:
            # Determine content type
            content_type = self.get_content_type(file_path)
            
            if send_response:
                self.send_response(200)
            self.send_header('Content-Type', content_type)
            self.send_header('Cache-Control', 'no-cache')
            self.end_headers()
            
            with open(file_path, 'rb') as f:
                self.wfile.write(f.read())
                
        except Exception as e:
            print(f"Error serving file {file_path}: {e}")
            if send_response:
                self.send_error(500, "Internal server error")

    def get_content_type(self, file_path):
        """Get content type based on file extension"""
        ext = os.path.splitext(file_path)[1].lower()
        content_types = {
            '.html': 'text/html',
            '.css': 'text/css',
            '.js': 'application/javascript',
            '.json': 'application/json',
            '.png': 'image/png',
            '.jpg': 'image/jpeg',
            '.jpeg': 'image/jpeg',
            '.gif': 'image/gif',
            '.svg': 'image/svg+xml',
            '.ico': 'image/x-icon',
            '.txt': 'text/plain',
            '.xml': 'application/xml',
        }
        return content_types.get(ext, 'application/octet-stream')

    def handle_create_preview(self):
        """Handle preview creation - writes temp HTML to a preview file"""
        try:
            content_length = int(self.headers['Content-Length'])
            post_data = self.rfile.read(content_length)
            data = json.loads(post_data.decode('utf-8'))

            content = data.get('content', '')
            filename = data.get('filename', 'preview.html')

            # Write to a temp preview file in the website root
            preview_dir = os.path.join(self.website_root, '_preview')
            os.makedirs(preview_dir, exist_ok=True)
            preview_file = os.path.join(preview_dir, 'index.html')

            with open(preview_file, 'w', encoding='utf-8') as f:
                f.write(content)

            self.send_json_response({
                'success': True,
                'previewFile': '_preview/index.html'
            })
        except Exception as e:
            print(f'Preview error: {e}')
            self.send_json_error(500, str(e))

    # ── File Upload ────────────────────────────────────────

    def handle_upload(self):
        """Handle multipart file upload to assets/uploads/"""
        import cgi
        import io
        try:
            content_type = self.headers.get('Content-Type', '')
            if 'multipart/form-data' not in content_type:
                self.send_json_error(400, 'Expected multipart/form-data')
                return

            content_length = int(self.headers['Content-Length'])
            body = self.rfile.read(content_length)

            # Parse multipart data
            boundary = content_type.split('boundary=')[-1].encode()
            environ = {
                'REQUEST_METHOD': 'POST',
                'CONTENT_TYPE': content_type,
                'CONTENT_LENGTH': str(content_length),
            }
            fs = cgi.FieldStorage(
                fp=io.BytesIO(body),
                environ=environ,
                keep_blank_values=True,
            )

            file_item = fs['file'] if 'file' in fs else None
            if file_item is None or not file_item.filename:
                self.send_json_error(400, 'No file provided')
                return

            target_dir_field = fs['target_dir'] if 'target_dir' in fs else None
            target_dir = target_dir_field.value if target_dir_field is not None else 'assets/uploads'
            target_dir = self.clean_path((target_dir or 'assets/uploads').strip())
            if not target_dir:
                target_dir = 'assets/uploads'
            if target_dir.startswith('assets/') is False:
                self.send_json_error(400, 'Uploads must stay inside assets/')
                return

            # Sanitize filename
            original = os.path.basename(file_item.filename)
            safe_name = original.replace(' ', '_')
            for ch in ['..', '/', '\\', '\x00']:
                safe_name = safe_name.replace(ch, '')

            # Allowed extensions
            allowed_ext = {'.png', '.jpg', '.jpeg', '.gif', '.svg', '.webp',
                           '.ico', '.mp3', '.mp4', '.pdf', '.css', '.js', '.woff', '.woff2'}
            ext = os.path.splitext(safe_name)[1].lower()
            if ext not in allowed_ext:
                self.send_json_error(400, f'File type {ext} not allowed')
                return

            upload_dir = os.path.join(self.website_root, target_dir)
            os.makedirs(upload_dir, exist_ok=True)

            dest = os.path.join(upload_dir, safe_name)
            # Avoid overwriting — append timestamp if exists
            if os.path.exists(dest):
                stem, extension = os.path.splitext(safe_name)
                safe_name = f"{stem}_{int(datetime.now().timestamp())}{extension}"
                dest = os.path.join(upload_dir, safe_name)

            file_data = file_item.file.read()
            with open(dest, 'wb') as f:
                f.write(file_data)

            rel_path = f'{target_dir}/{safe_name}'

            # Track in database
            if self.db:
                try:
                    mime = self.guess_type_for_ext(ext)
                    self.db.execute(
                        'INSERT INTO media (filename, file_path, mime_type, file_size) VALUES (?, ?, ?, ?)',
                        (safe_name, rel_path, mime, len(file_data))
                    )
                except Exception:
                    pass

            self.send_json_response({
                'success': True,
                'filename': safe_name,
                'path': rel_path,
                'url': f'/{rel_path}',
                'size': len(file_data)
            })
            print(f"✓ Uploaded: {rel_path} ({len(file_data)} bytes)")

        except Exception as e:
            print(f"✗ Upload error: {e}")
            self.send_json_error(500, str(e))

    def guess_type_for_ext(self, ext):
        types = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
                 '.gif': 'image/gif', '.svg': 'image/svg+xml', '.webp': 'image/webp',
                 '.ico': 'image/x-icon', '.mp3': 'audio/mpeg', '.mp4': 'video/mp4',
                 '.pdf': 'application/pdf', '.css': 'text/css', '.js': 'application/javascript',
                 '.woff': 'font/woff', '.woff2': 'font/woff2'}
        return types.get(ext, 'application/octet-stream')

    # ── AI Generation ──────────────────────────────────────

    def _get_ai_provider_config(self):
        """Read AI provider config from the settings stored in localStorage-style JSON or DB."""
        config = {'providers': {}, 'active': None}
        if self.db:
            try:
                row = self.db.get_site_config('ai_providers')
                if row:
                    config['providers'] = row
                    for name, prov in row.items():
                        if prov.get('enabled'):
                            config['active'] = name
                            break
            except Exception:
                pass
        return config

    def handle_ai_generate(self):
        """Proxy prompt to configured AI provider and return result."""
        try:
            content_length = int(self.headers['Content-Length'])
            data = json.loads(self.rfile.read(content_length).decode('utf-8'))

            prompt = data.get('prompt', '')
            context_html = data.get('context', '')
            provider = data.get('provider', 'ollama')
            endpoint = data.get('endpoint', '')
            model = data.get('model', '')
            api_key = data.get('apiKey', '')

            if not prompt:
                self.send_json_error(400, 'Missing prompt')
                return

            system_msg = (
                "You are an expert web developer assistant embedded in a page editor. "
                "The user is editing an HTML page. Return ONLY the HTML code they asked for, "
                "no markdown fences, no explanations — just the raw HTML snippet. "
                "Use the same CSS framework/classes present in the current page."
            )
            if context_html:
                system_msg += f"\n\nCurrent page HTML (truncated):\n{context_html[:3000]}"

            result = None

            if provider == 'ollama':
                ep = endpoint or 'http://localhost:11434'
                mdl = model or 'llama3'
                result = self._call_ollama(ep, mdl, system_msg, prompt)
            elif provider == 'openai':
                ep = endpoint or 'https://api.openai.com/v1'
                mdl = model or 'gpt-3.5-turbo'
                if not api_key:
                    self.send_json_error(400, 'OpenAI API key not configured')
                    return
                result = self._call_openai(ep, mdl, api_key, system_msg, prompt)
            elif provider == 'gemini':
                mdl = model or 'gemini-pro'
                if not api_key:
                    self.send_json_error(400, 'Gemini API key not configured')
                    return
                result = self._call_gemini(api_key, mdl, system_msg, prompt)
            else:
                self.send_json_error(400, f'Unknown provider: {provider}')
                return

            if result is None:
                self.send_json_error(502, 'AI provider returned no response')
                return

            self.send_json_response({'success': True, 'code': result})

        except Exception as e:
            print(f"AI generate error: {e}")
            self.send_json_error(500, str(e))

    def _call_ollama(self, endpoint, model, system_msg, prompt):
        """Call Ollama /api/chat endpoint."""
        import urllib.request
        url = f"{endpoint.rstrip('/')}/api/chat"
        payload = json.dumps({
            'model': model,
            'messages': [
                {'role': 'system', 'content': system_msg},
                {'role': 'user', 'content': prompt}
            ],
            'stream': False
        }).encode()
        req = urllib.request.Request(url, data=payload, headers={'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                body = json.loads(resp.read().decode())
                return body.get('message', {}).get('content', '')
        except Exception as e:
            print(f"Ollama error: {e}")
            return None

    def _call_openai(self, endpoint, model, api_key, system_msg, prompt):
        """Call OpenAI-compatible /chat/completions endpoint."""
        import urllib.request
        url = f"{endpoint.rstrip('/')}/chat/completions"
        payload = json.dumps({
            'model': model,
            'messages': [
                {'role': 'system', 'content': system_msg},
                {'role': 'user', 'content': prompt}
            ],
            'temperature': 0.7
        }).encode()
        req = urllib.request.Request(url, data=payload, headers={
            'Content-Type': 'application/json',
            'Authorization': f'Bearer {api_key}'
        })
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                body = json.loads(resp.read().decode())
                return body['choices'][0]['message']['content']
        except Exception as e:
            print(f"OpenAI error: {e}")
            return None

    def _call_gemini(self, api_key, model, system_msg, prompt):
        """Call Google Gemini generateContent endpoint."""
        import urllib.request
        url = f"https://generativelanguage.googleapis.com/v1/models/{model}:generateContent?key={api_key}"
        payload = json.dumps({
            'contents': [{'parts': [{'text': f"{system_msg}\n\n{prompt}"}]}]
        }).encode()
        req = urllib.request.Request(url, data=payload, headers={'Content-Type': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                body = json.loads(resp.read().decode())
                return body['candidates'][0]['content']['parts'][0]['text']
        except Exception as e:
            print(f"Gemini error: {e}")
            return None

    def handle_save_file(self):
        """Handle file save requests"""
        try:
            content_length = int(self.headers['Content-Length'])
            post_data = self.rfile.read(content_length)
            data = json.loads(post_data.decode('utf-8'))
            
            file_path = data.get('path') or data.get('file')
            file_content = data.get('content')
            
            if not file_path or file_content is None:
                self.send_json_error(400, "Missing path or content")
                return
            
            # Clean and validate path
            clean_path = self.clean_path(file_path)
            full_path = os.path.join(self.website_root, clean_path)
            if self._is_private_site_path(full_path):
                self.send_json_error(403, "Invalid file path")
                return

            # Ensure directory exists
            dir_path = os.path.dirname(full_path)
            if not os.path.exists(dir_path):
                os.makedirs(dir_path, exist_ok=True)
            
            if clean_path.lower().endswith(('.html', '.htm')):
                file_content = self.with_analytics(file_content)

            # Write file
            with open(full_path, 'w', encoding='utf-8') as f:
                f.write(file_content)
            
            response = {
                'success': True,
                'message': f'File saved to {clean_path}',
                'path': clean_path,
                'size': len(file_content)
            }
            
            self.send_json_response(response)
            print(f"✓ Saved: {clean_path} ({len(file_content)} bytes)")
            
        except Exception as e:
            print(f"✗ Save error: {e}")
            self.send_json_error(500, str(e))

    def handle_setup_site(self):
        """Handle site setup requests"""
        try:
            content_length = int(self.headers['Content-Length'])
            post_data = self.rfile.read(content_length)
            data = json.loads(post_data.decode('utf-8'))
            
            # Handle both action-based and direct data formats
            action = data.get('action')
            site_data = data.get('data', data)  # Use data directly if no action
            
            if action == 'update-config' or not action:
                result = self.update_site_config(site_data)
            elif action == 'generate-site':
                result = self.generate_site_files(site_data)
            elif action == 'create-github-repo':
                result = self.create_github_repo(site_data)
            else:
                # Handle direct site configuration without action
                result = self.update_site_config(site_data)
                
            self.send_json_response(result)
            
        except Exception as e:
            print(f"✗ Setup error: {e}")
            self.send_json_error(500, str(e))

    def handle_design_system(self):
        """Handle design system configuration"""
        try:
            content_length = int(self.headers['Content-Length'])
            post_data = self.rfile.read(content_length)
            data = json.loads(post_data.decode('utf-8'))
            
            system_name = data.get('system', 'tailwind')
            cdn_urls = data.get('cdn_urls', [])
            body_classes = data.get('body_classes', '')
            custom_css = data.get('custom_css', '')
            
            # Save to database if available
            if self.db:
                self.db.set_design_config(system_name, cdn_urls, body_classes, custom_css)
            
            # Also save to JSON for backward compatibility
            config_path = os.path.join(self.state_dir, 'site-config.json')
            config = {}
            if os.path.exists(config_path):
                with open(config_path, 'r') as f:
                    config = json.load(f)
            
            config['design'] = {
                'system': system_name,
                'cdn_urls': cdn_urls,
                'custom_css': custom_css,
                'body_classes': body_classes
            }
            
            with open(config_path, 'w') as f:
                json.dump(config, f, indent=2)
            
            response = {
                'success': True,
                'message': f'Design system set to {system_name}',
                'design': config['design']
            }
            
            self.send_json_response(response)
            print(f"✓ Design system configured: {system_name}")
            
        except Exception as e:
            print(f"✗ Design system error: {e}")
            self.send_json_error(500, str(e))

    def handle_api_get_request(self):
        """Handle GET API requests"""
        try:
            if self.path == '/api/github/status':
                self.handle_github_status()
                return
            elif self.path == '/api/github/log':
                self.handle_github_log()
                return
            elif self.path == '/api/navigation':
                # Get all navigation items
                if not self.db:
                    self.send_json_error(500, 'Database not available')
                    return
                
                nav_items = self.db.get_navigation_items(active_only=False)
                self.send_json_response({'navigation': nav_items})
            elif self.path == '/api/articles-list':
                # Get all articles
                if not self.db:
                    self.send_json_error(500, 'Database not available')
                    return
                articles = self.db.get_all_articles()
                self.send_json_response({'articles': articles})
            elif self.path == '/api/branding':
                branding_config = self.load_branding_config()
                self.send_json_response(branding_config)
            elif self.path == '/api/design-system':
                # Return design system configuration
                config_path = os.path.join(self.state_dir, 'site-config.json')
                design_config = {}
                if os.path.exists(config_path):
                    with open(config_path, 'r') as f:
                        config = json.load(f)
                        design_config = config.get('design', {})
                
                # Also try to get from database
                if self.db and not design_config:
                    db_config = self.db.get_design_config()
                    if db_config:
                        design_config = db_config
                
                self.send_json_response({'design': design_config})
            elif self.path == '/api/site-status':
                # Check if user has created their homepage
                homepage_path = os.path.join(self.website_root, 'index.html')
                has_homepage = os.path.exists(homepage_path)
                self.send_json_response({
                    'status': 'running',
                    'admin_url': '/admin/',
                    'website_root': self.website_root,
                    'site': self.site.id,
                    'has_homepage': has_homepage
                })
            elif self.path == '/api/preview-url':
                self.send_json_response({'preview_url': f'http://localhost:{self.server.server_port}/'})
            elif self.path.startswith('/api/load-file?'):
                # Load a file from the website directory
                parsed = urlparse(self.path)
                params = parse_qs(parsed.query)
                filename = params.get('file', [''])[0]
                
                if not filename:
                    self.send_json_error(400, 'Missing file parameter')
                    return
                
                # Security: prevent directory traversal
                if '..' in filename or filename.startswith('/'):
                    self.send_json_error(403, 'Invalid file path')
                    return
                
                file_path = os.path.join(self.website_root, filename)
                
                if self._is_private_site_path(file_path):
                    self.send_json_error(403, 'Invalid file path')
                    return

                if os.path.exists(file_path) and os.path.isfile(file_path):
                    with open(file_path, 'r', encoding='utf-8') as f:
                        content = f.read()
                    self.send_json_response({'content': content, 'filename': filename})
                else:
                    self.send_json_error(404, f'File not found: {filename}')
            elif self.path == '/api/list-html-files':
                # List all HTML files in the website directory
                files = []
                
                if os.path.exists(self.website_root):
                    for root, dirs, filenames in os.walk(self.website_root):
                        # Skip copies of ForgeWeb (inside the root when the site publishes
                        # from /), hidden folders such as .git, and build/vendor folders.
                        dirs[:] = [
                            d for d in dirs
                            if not d.startswith('.')
                            and d not in ('node_modules', '__pycache__')
                            and not is_forgeweb_install(os.path.join(root, d))
                        ]
                        for filename in filenames:
                            if filename.endswith('.html'):
                                # Get relative path from website root
                                full_path = os.path.join(root, filename)
                                rel_path = os.path.relpath(full_path, self.website_root)
                                
                                # Try to extract page title from HTML
                                description = rel_path
                                try:
                                    with open(full_path, 'r', encoding='utf-8') as f:
                                        content = f.read(2000)  # Read first 2000 chars
                                        import re
                                        title_match = re.search(r'<title[^>]*>([^<]+)</title>', content, re.IGNORECASE)
                                        if title_match:
                                            description = title_match.group(1).strip()
                                except:
                                    pass
                                
                                files.append({
                                    'filename': rel_path,
                                    'description': description
                                })
                
                self.send_json_response({'files': files})
            elif self.path == '/api/site-config' or self.path == '/api/site-setup-data':
                # Load site configuration from database only
                site_config = {}
                
                if self.db:
                    # Load from database
                    site_data = self.db.get_site_config('site')
                    github_data = self.db.get_site_config('github')
                    content_data = self.db.get_site_config('content')
                    
                    if site_data:
                        site_config['site'] = site_data
                    if github_data:
                        site_config['github'] = github_data
                    if content_data:
                        site_config['content'] = content_data
                
                # Return config (empty if nothing in database)
                self.send_json_response({'config': site_config})
            
            elif self.path == '/api/social-accounts':
                # Return social media accounts configuration
                social_config = self.load_social_accounts()
                self.send_json_response(social_config)
            
            elif self.path == '/api/settings':
                # Return app settings
                settings = self.load_settings()
                self.send_json_response(settings)

            elif self.path == '/api/menu/next-dish-asset-id':
                self.handle_menu_next_dish_asset_id()
            
            elif self.path == '/api/media':
                # List uploaded media files
                media_dir = os.path.join(self.website_root, 'assets', 'uploads')
                files = []
                if os.path.isdir(media_dir):
                    for fname in sorted(os.listdir(media_dir)):
                        fpath = os.path.join(media_dir, fname)
                        if os.path.isfile(fpath):
                            files.append({
                                'filename': fname,
                                'path': f'assets/uploads/{fname}',
                                'url': f'/assets/uploads/{fname}',
                                'size': os.path.getsize(fpath)
                            })
                self.send_json_response({'files': files})
            
            elif self.path == '/api/ai-status':
                # Return configured AI providers and their status
                self.send_json_response(self._get_ai_provider_config())
            
            else:
                endpoint = self.path.replace('/api/', '')
                self.send_json_error(404, f"API endpoint not found: {endpoint}")
                
        except Exception as e:
            self.send_json_error(500, str(e))

    def handle_api_request(self):
        """Handle other API requests"""
        try:
            # Parse the API endpoint
            endpoint = self.path.replace('/api/', '')
            
            if endpoint == 'site-status':
                self.send_json_response({'status': 'running', 'admin_url': '/admin/'})
            elif endpoint == 'preview-url':
                self.send_json_response({'preview_url': f'http://localhost:{self.server.server_port}/'})
            else:
                self.send_json_error(404, f"API endpoint not found: {endpoint}")
                
        except Exception as e:
            self.send_json_error(500, str(e))

    def update_site_config(self, site_data):
        """Update site configuration"""
        config_path = os.path.join(self.state_dir, 'site-config.json')
        
        # Load existing config
        if os.path.exists(config_path):
            with open(config_path, 'r') as f:
                config = json.load(f)
        else:
            config = {}
        
        # Update config with new data
        config.update({
            'site': {
                'name': site_data.get('siteName', 'My Website'),
                'url': f"https://{site_data.get('githubUsername', 'username')}.github.io/{site_data.get('githubRepo', 'repository')}",
                'description': site_data.get('siteDescription', 'A website built with ForgeWeb'),
                'author': site_data.get('siteAuthor', 'Website Owner'),
                'generator': 'ForgeWeb v1.0.0',
                'support_url': 'https://docs.buildly.io/forgeweb'
            },
            'github': {
                'username': site_data.get('githubUsername', ''),
                'repo': site_data.get('githubRepo', ''),  # Changed from 'repository' to 'repo'
                'pages_enabled': True
            },
            'content': {
                'site_type': site_data.get('siteType', 'blog'),
                'include_about': site_data.get('includeAbout', True),
                'include_contact': site_data.get('includeContact', True),
                'include_blog': site_data.get('includeBlog', True),
                'include_portfolio': site_data.get('includePortfolio', False),
                'include_services': site_data.get('includeServices', False),
                'include_sample_content': site_data.get('includeSampleContent', True)
            }
        })
        
        # Also save to database if available
        if self.db:
            self.db.set_site_config('site', config['site'])
            self.db.set_site_config('github', config['github'])
            self.db.set_site_config('content', config['content'])
            print("✓ Site configuration saved to database")
        
        # Save updated config
        with open(config_path, 'w') as f:
            json.dump(config, f, indent=2)
        
        return {'success': True, 'message': 'Site configuration updated'}

    def generate_site_files(self, site_data):
        """Generate site files based on configuration"""
        try:
            # Load templates
            template_dir = os.path.join(os.path.dirname(self.admin_dir), 'templates')
            base_template_path = os.path.join(template_dir, 'base.html')
            
            if not os.path.exists(base_template_path):
                return {'success': False, 'error': 'Base template not found'}
            
            with open(base_template_path, 'r', encoding='utf-8') as f:
                base_template = f.read()
            
            # Initialize static assets (CSS/JS) - THIS IS KEY!
            self.initialize_static_assets()
            
            # Generate pages based on configuration
            pages_generated = []
            
            # Always generate home page
            home_content = self.load_content_template('home-content.html')
            home_page = self.generate_page(base_template, 'Home', home_content, site_data)
            self.write_page('index.html', home_page)
            pages_generated.append('index.html')
            
            # Generate optional pages
            if site_data.get('includeAbout', True):
                about_content = self.load_content_template('about-content.html')
                about_page = self.generate_page(base_template, 'About', about_content, site_data)
                self.write_page('about.html', about_page)
                pages_generated.append('about.html')
            
            if site_data.get('includeContact', True):
                contact_content = self.load_content_template('contact-content.html')
                contact_page = self.generate_page(base_template, 'Contact', contact_content, site_data)
                self.write_page('contact.html', contact_page)
                pages_generated.append('contact.html')
            
            # Create navigation items in database based on selected pages
            if self.db:
                self.create_navigation_from_site_config(site_data)
            
            return {
                'success': True, 
                'message': f'Generated {len(pages_generated)} pages with shared CSS/JS',
                'pages': pages_generated,
                'note': 'Static assets (CSS/JS) created - update branding to affect all pages'
            }
            
        except Exception as e:
            return {'success': False, 'error': str(e)}

    def load_content_template(self, template_name):
        """Load content template"""
        template_path = os.path.join(self.website_root, 'templates', template_name)
        if os.path.exists(template_path):
            with open(template_path, 'r', encoding='utf-8') as f:
                return f.read()
        return f"<h1>Content for {template_name}</h1><p>Template not found, but page generated successfully.</p>"

    def generate_page(self, base_template, title, content, site_data):
        """Generate a complete page from template and content"""
        # Load branding configuration
        branding = self.load_branding_config()
        
        # Replace all template variables
        replacements = {
            '{{TITLE}}': title,
            '{{SITE_TITLE}}': title,
            '{{SITE_NAME}}': site_data.get('siteName', 'My Website'),
            '{{CONTENT}}': content,
            '{{DESCRIPTION}}': site_data.get('siteDescription', 'A website built with ForgeWeb'),
            '{{SITE_DESCRIPTION}}': site_data.get('siteDescription', 'A website built with ForgeWeb'),
            '{{SITE_AUTHOR}}': site_data.get('siteAuthor', 'Website Owner'),
            '{{SITE_URL}}': site_data.get('siteUrl', 'https://example.com'),
            '{{BRAND_PRIMARY_COLOR}}': branding.get('primaryColor', '#1b5fa3'),
            '{{BRAND_SECONDARY_COLOR}}': branding.get('secondaryColor', '#144a84'),
            '{{BRAND_ACCENT_COLOR}}': branding.get('accentColor', '#f9943b'),
            '{{BRAND_FONT}}': branding.get('font', 'Inter'),
            '{{TAILWIND_CDN_URL}}': 'https://cdn.tailwindcss.com',
            '{{CUSTOM_CSS_PATH}}': 'assets/css/custom.css',
            '{{NAV_LINKS}}': self.generate_nav_links(site_data),
            '{{MOBILE_NAV_LINKS}}': self.generate_nav_links(site_data),
            '{{CURRENT_YEAR}}': str(datetime.now().year)
        }
        
        page = base_template
        for placeholder, value in replacements.items():
            page = page.replace(placeholder, value)
        
        # Handle conditional blocks {{#LOGO_PATH}}...{{/LOGO_PATH}}
        import re
        logo_path = site_data.get('logoPath', '')
        if logo_path:
            page = page.replace('{{#LOGO_PATH}}', '').replace('{{/LOGO_PATH}}', '')
            page = page.replace('{{LOGO_PATH}}', logo_path)
        else:
            page = re.sub(r'\{\{#LOGO_PATH\}\}.*?\{\{/LOGO_PATH\}\}', '', page, flags=re.DOTALL)
        
        return page

    def write_page(self, filename, content):
        """Write page content to file"""
        page_path = os.path.join(self.website_root, filename)
        content = self.with_analytics(content)
        with open(page_path, 'w', encoding='utf-8') as f:
            f.write(content)

    def create_github_repo(self, site_data):
        """Create GitHub repository (placeholder)"""
        # This would require GitHub API integration
        return {
            'success': True, 
            'message': 'GitHub repository creation not yet implemented',
            'note': 'Please create repository manually at GitHub.com'
        }

    def run_site_generator(self, site_data):
        """Run the site generator to create files"""
        from datetime import datetime
        
        # Basic site generator implementation
        files_created = []
        
        # Generate index.html
        index_content = self.generate_basic_page(
            title=site_data.get('siteName', 'My Website'),
            description=site_data.get('siteDescription', 'Welcome to my website'),
            content=f"""
            <div class="text-center py-16">
                <h1 class="text-4xl font-bold text-gray-900 mb-4">{site_data.get('siteName', 'My Website')}</h1>
                <p class="text-xl text-gray-600 mb-8">{site_data.get('siteDescription', 'Welcome to my website')}</p>
                <div class="space-x-4">
                    {"<a href='about.html' class='bg-blue-600 text-white px-6 py-3 rounded-lg'>About</a>" if site_data.get('includeAbout') else ""}
                    {"<a href='contact.html' class='bg-green-600 text-white px-6 py-3 rounded-lg'>Contact</a>" if site_data.get('includeContact') else ""}
                </div>
            </div>
            """,
            site_data=site_data
        )
        
        self.write_file('index.html', index_content)
        files_created.append('index.html')
        
        # Generate additional pages based on configuration
        if site_data.get('includeAbout'):
            about_content = self.generate_about_page(site_data)
            self.write_file('about.html', about_content)
            files_created.append('about.html')
            
        if site_data.get('includeContact'):
            contact_content = self.generate_contact_page(site_data)
            self.write_file('contact.html', contact_content)
            files_created.append('contact.html')
            
        # Generate robots.txt and sitemap.xml
        self.write_file('robots.txt', self.generate_robots_txt(site_data))
        self.write_file('sitemap.xml', self.generate_sitemap(site_data, files_created))
        files_created.extend(['robots.txt', 'sitemap.xml'])
        
        return files_created

    def generate_basic_page(self, title, description, content, site_data):
        """Generate a basic HTML page using template"""
        template_path = os.path.join(self.website_root, 'templates', 'base.html')
        
        if os.path.exists(template_path):
            with open(template_path, 'r', encoding='utf-8') as f:
                template_content = f.read()
        else:
            # Fallback basic template
            template_content = self.get_fallback_template()
        
        # Load branding configuration
        branding = self.load_branding_config()
        
        # Prepare template variables
        template_vars = {
            'SITE_TITLE': title,
            'SITE_NAME': site_data.get('siteName', 'My Website'),
            'SITE_DESCRIPTION': description,
            'SITE_AUTHOR': site_data.get('siteAuthor', 'Website Owner'),
            'SITE_URL': f"https://{site_data.get('githubUsername', 'username')}.github.io/{site_data.get('githubRepo', 'repository')}",
            'CURRENT_YEAR': str(datetime.now().year),
            'CONTENT': content,
            'NAV_LINKS': self.generate_nav_links(site_data),
            'LOGO_PATH': self.get_config_value('LOGO_PATH', 'assets/images/logo.png'),
            'TAILWIND_CDN_URL': self.get_config_value('TAILWIND_CDN_URL', 'https://cdn.tailwindcss.com'),
            'CUSTOM_CSS_PATH': self.get_config_value('CUSTOM_CSS_PATH', 'assets/css/custom.css'),
            'BRAND_PRIMARY_COLOR': branding.get('primaryColor', '#1b5fa3'),
            'BRAND_SECONDARY_COLOR': branding.get('secondaryColor', '#144a84'),
            'BRAND_ACCENT_COLOR': branding.get('accentColor', '#f9943b'),
            'BRAND_FONT': branding.get('font', 'Inter'),
            'FAVICON_PATH': '/favicon.ico'
        }
        
        # Replace template variables
        for key, value in template_vars.items():
            # Handle conditional blocks {{#VARIABLE}}...{{/VARIABLE}}
            if value:
                # Show content between conditional tags
                template_content = template_content.replace(f'{{{{#{key}}}}}', '')
                template_content = template_content.replace(f'{{{{/{key}}}}}', '')
            else:
                # Remove content between conditional tags
                import re
                pattern = f'{{{{#{key}}}}}.*?{{{{/{key}}}}}'
                template_content = re.sub(pattern, '', template_content, flags=re.DOTALL)
            
            # Replace simple variables
            template_content = template_content.replace(f'{{{{{key}}}}}', str(value))
        
        return self.with_analytics(template_content)
    
    def get_fallback_template(self):
        """Basic fallback template if base.html is not found"""
        return """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{{SITE_TITLE}}</title>
    <meta name="description" content="{{SITE_DESCRIPTION}}">
    <script src="{{TAILWIND_CDN_URL}}"></script>
    <script>
        tailwind.config = {
            theme: {
                extend: {
                    colors: {
                        primary: '{{BRAND_PRIMARY_COLOR}}',
                        secondary: '{{BRAND_SECONDARY_COLOR}}',
                        accent: '{{BRAND_ACCENT_COLOR}}'
                    }
                }
            }
        }
    </script>
</head>
<body class="bg-gray-50">
    <nav class="bg-white shadow-sm">
        <div class="max-w-6xl mx-auto px-4 py-4">
            <div class="flex justify-between items-center">
                <h1 class="text-xl font-bold text-primary">{{SITE_NAME}}</h1>
                <div class="space-x-4">{{NAV_LINKS}}</div>
            </div>
        </div>
    </nav>
    <main class="max-w-6xl mx-auto px-4 py-8">{{CONTENT}}</main>
    <footer class="bg-gray-800 text-white py-8 mt-16">
        <div class="max-w-6xl mx-auto px-4 text-center">
            <p>&copy; {{CURRENT_YEAR}} {{SITE_AUTHOR}}. Created with ForgeWeb.</p>
        </div>
    </footer>
</body>
</html>"""
    
    def generate_nav_links(self, site_data):
        """Generate navigation links based on site configuration"""
        links = []
        
        if site_data.get('includeAbout'):
            links.append('<a href="about.html" class="nav-link">About</a>')
        if site_data.get('includeContact'):
            links.append('<a href="contact.html" class="nav-link">Contact</a>')
        if site_data.get('includeBlog'):
            links.append('<a href="blog.html" class="nav-link">Blog</a>')
        if site_data.get('includePortfolio'):
            links.append('<a href="portfolio.html" class="nav-link">Portfolio</a>')
        if site_data.get('includeServices'):
            links.append('<a href="services.html" class="nav-link">Services</a>')
        
        return '\n                    '.join(links)

    def generate_about_page(self, site_data):
        """Generate about page"""
        content = f"""
        <div class="max-w-4xl mx-auto">
            <h1 class="text-4xl font-bold text-gray-900 mb-8">About {site_data.get('siteName', 'Us')}</h1>
            <div class="prose prose-lg">
                <p>Welcome to {site_data.get('siteName', 'our website')}. {site_data.get('siteDescription', 'This is our story.')}</p>
                <p>We're passionate about creating great experiences and building meaningful connections with our community.</p>
                <p>This website was created with ForgeWeb, an AI-powered static site generator by Buildly.</p>
            </div>
        </div>
        """
        return self.generate_basic_page(f"About - {site_data.get('siteName', 'My Website')}", f"Learn more about {site_data.get('siteName', 'us')}", content, site_data)

    def generate_contact_page(self, site_data):
        """Generate contact page"""
        content = f"""
        <div class="max-w-4xl mx-auto">
            <h1 class="text-4xl font-bold text-gray-900 mb-8">Contact Us</h1>
            <div class="grid grid-cols-1 lg:grid-cols-2 gap-12">
                <div>
                    <h2 class="text-2xl font-bold mb-4">Get in touch</h2>
                    <form class="space-y-4">
                        <div>
                            <label class="block text-sm font-medium mb-2">Name</label>
                            <input type="text" class="w-full px-3 py-2 border rounded-md" required>
                        </div>
                        <div>
                            <label class="block text-sm font-medium mb-2">Email</label>
                            <input type="email" class="w-full px-3 py-2 border rounded-md" required>
                        </div>
                        <div>
                            <label class="block text-sm font-medium mb-2">Message</label>
                            <textarea class="w-full px-3 py-2 border rounded-md" rows="4" required></textarea>
                        </div>
                        <button type="submit" class="bg-blue-600 text-white px-6 py-2 rounded-md hover:bg-blue-700">
                            Send Message
                        </button>
                    </form>
                </div>
                <div>
                    <h2 class="text-2xl font-bold mb-4">Contact Information</h2>
                    <div class="space-y-2">
                        <p><strong>Email:</strong> hello@{site_data.get('githubRepo', 'website')}.com</p>
                        <p><strong>Website:</strong> {site_data.get('siteName', 'My Website')}</p>
                    </div>
                </div>
            </div>
        </div>
        """
        return self.generate_basic_page(f"Contact - {site_data.get('siteName', 'My Website')}", f"Contact {site_data.get('siteName', 'us')}", content, site_data)

    def generate_robots_txt(self, site_data):
        """Generate robots.txt"""
        site_url = f"https://{site_data.get('githubUsername', 'username')}.github.io/{site_data.get('githubRepo', 'repository')}"
        return f"""User-agent: *
Allow: /

Sitemap: {site_url}/sitemap.xml"""

    def generate_sitemap(self, site_data, files):
        """Generate sitemap.xml"""
        site_url = f"https://{site_data.get('githubUsername', 'username')}.github.io/{site_data.get('githubRepo', 'repository')}"
        urls = []
        
        for file in files:
            if file.endswith('.html'):
                if file == 'index.html':
                    url = site_url
                else:
                    url = f"{site_url}/{file}"
                urls.append(f"  <url><loc>{url}</loc><changefreq>weekly</changefreq></url>")
        
        return f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
{chr(10).join(urls)}
</urlset>"""

    def handle_branding_request(self):
        """Handle branding configuration requests"""
        try:
            if self.command == 'GET':
                # Return current branding settings
                branding_config = self.load_branding_config()
                self.send_json_response(branding_config)
            
            elif self.command == 'POST':
                # Save new branding settings
                content_length = int(self.headers['Content-Length'])
                post_data = self.rfile.read(content_length)
                branding_data = json.loads(post_data.decode('utf-8'))
                
                result = self.save_branding_config(branding_data)
                self.send_json_response(result)
            
            else:
                self.send_json_error(405, "Method not allowed")
                
        except Exception as e:
            print(f"✗ Branding request error: {e}")
            self.send_json_error(500, str(e))

    def load_branding_config(self):
        """Load current branding configuration"""
        try:
            # Check for branding config file
            branding_path = os.path.join(self.state_dir, 'branding-config.json')
            if os.path.exists(branding_path):
                with open(branding_path, 'r') as f:
                    return json.load(f)
            
            # Return default branding configuration
            return {
                'colors': {
                    'primary': self.get_config_value('BRAND_PRIMARY_COLOR', '#1b5fa3'),
                    'secondary': self.get_config_value('BRAND_SECONDARY_COLOR', '#144a84'),
                    'accent': self.get_config_value('BRAND_ACCENT_COLOR', '#f9943b')
                },
                'typography': {
                    'fontFamily': 'system',
                    'customFontUrl': '',
                    'borderRadius': 'md'
                },
                'assets': {
                    'logoPath': self.get_config_value('LOGO_PATH', ''),
                    'logoAltText': 'Company Logo',
                    'faviconPath': '/favicon.ico'
                },
                'customCSS': ''
            }
            
        except Exception as e:
            print(f"Error loading branding config: {e}")
            return {'error': str(e)}

    def save_branding_config(self, branding_data):
        """Save branding configuration and update static assets"""
        try:
            branding_path = os.path.join(self.state_dir, 'branding-config.json')
            
            # Save branding configuration to JSON file
            with open(branding_path, 'w', encoding='utf-8') as f:
                json.dump(branding_data, f, indent=2)
            
            # Also update site-config.json branding section
            site_config_path = os.path.join(self.state_dir, 'site-config.json')
            if os.path.exists(site_config_path):
                with open(site_config_path, 'r', encoding='utf-8') as f:
                    site_config = json.load(f)
                
                # Update branding section
                site_config['branding'] = self.convert_branding_format(branding_data)
                
                with open(site_config_path, 'w', encoding='utf-8') as f:
                    json.dump(site_config, f, indent=2)
            
            # Save to database if available
            if self.db:
                self.db.set_site_config('branding', branding_data)
                print("✓ Branding saved to database")
            
            # UPDATE STATIC ASSETS - This is the key part!
            self.update_static_assets(branding_data)
            
            return {
                'success': True,
                'message': 'Branding updated! All pages will now use the new branding.',
                'note': 'CSS and JS files updated - changes apply to all pages'
            }
            
        except Exception as e:
            print(f"Error saving branding config: {e}")
            return {'success': False, 'error': str(e)}
    
    def convert_branding_format(self, branding_data):
        """Convert branding-config.json format to site-config.json format"""
        colors = branding_data.get('colors', {})
        typography = branding_data.get('typography', {})
        
        return {
            'primaryColor': colors.get('primary', '#1b5fa3'),
            'secondaryColor': colors.get('secondary', '#144a84'),
            'accentColor': colors.get('accent', '#f9943b'),
            'darkColor': colors.get('dark', '#1F2937'),
            'lightColor': colors.get('light', '#F3F4F6'),
            'font': typography.get('headingFont', 'Inter')
        }
    
    def update_static_assets(self, branding_data):
        """Update CSS and JS files in docs/assets with new branding"""
        # Ensure assets directories exist
        css_dir = os.path.join(self.website_root, 'assets', 'css')
        js_dir = os.path.join(self.website_root, 'assets', 'js')
        os.makedirs(css_dir, exist_ok=True)
        os.makedirs(js_dir, exist_ok=True)
        
        # Update custom.css with new branding
        css_content = self.generate_custom_css(branding_data)
        css_path = os.path.join(css_dir, 'custom.css')
        with open(css_path, 'w', encoding='utf-8') as f:
            f.write(css_content)
        print(f"✓ Updated {css_path}")
        
        # Copy site.js (navigation and utilities)
        source_js = os.path.join(os.path.dirname(self.admin_dir), 'assets', 'js', 'site.js')
        if os.path.exists(source_js):
            dest_js = os.path.join(js_dir, 'site.js')
            shutil.copy2(source_js, dest_js)
            print(f"✓ Copied {dest_js}")
        
        # Update site-config.js with navigation and social data
        self.generate_site_config_js()
        
        return True
    
    
    def build_navigation_from_config(self, site_config):
        """Build navigation array from site-config.json"""
        navigation = []
        navigation.append({'title': 'Home', 'url': 'index.html'})
        
        content_config = site_config.get('content', {})
        if content_config.get('include_about'):
            navigation.append({'title': 'About', 'url': 'about.html'})
        if content_config.get('include_services'):
            navigation.append({'title': 'Services', 'url': 'services.html'})
        if content_config.get('include_portfolio'):
            navigation.append({'title': 'Portfolio', 'url': 'portfolio.html'})
        if content_config.get('include_blog'):
            navigation.append({'title': 'Blog', 'url': 'blog.html'})
        if content_config.get('include_contact'):
            navigation.append({'title': 'Contact', 'url': 'contact.html'})
        
        return navigation
    
    def generate_site_config_js(self):
        """Generate site-config.js with navigation and social media data"""
        try:
            # Load site configuration
            site_config_path = os.path.join(self.state_dir, 'site-config.json')
            if not os.path.exists(site_config_path):
                return
            
            with open(site_config_path, 'r', encoding='utf-8') as f:
                site_config = json.load(f)
            
            # Build navigation array - try database first
            navigation = []
            if self.db:
                db_nav_items = self.db.get_navigation_items(active_only=True)
                if db_nav_items:
                    # Use database navigation
                    for item in db_nav_items:
                        nav_item = {
                            'title': item['title'],
                            'url': item['url']
                        }
                        if item.get('open_new_tab'):
                            nav_item['target'] = '_blank'
                        if item.get('css_class'):
                            nav_item['class'] = item['css_class']
                        navigation.append(nav_item)
                else:
                    # Fall back to config-based navigation
                    navigation = self.build_navigation_from_config(site_config)
            else:
                # No database, use config
                navigation = self.build_navigation_from_config(site_config)
            
            # Get social media configuration
            social_config = site_config.get('social', {})
            social = {
                'twitter': social_config.get('platforms', {}).get('twitter', {}).get('handle', ''),
                'linkedin': social_config.get('platforms', {}).get('linkedin', {}).get('handle', ''),
                'facebook': social_config.get('platforms', {}).get('facebook', {}).get('handle', ''),
                'github': social_config.get('platforms', {}).get('github', {}).get('handle', '')
            }
            
            # Generate JavaScript file
            js_content = f"""/**
 * Site Configuration
 * Auto-generated from site-config.json
 * This file is loaded by all pages to provide navigation and social media links
 */

const SITE_CONFIG = {{
    siteName: {json.dumps(site_config.get('site', {}).get('name', 'My Website'))},
    siteUrl: {json.dumps(site_config.get('site', {}).get('url', ''))},
    description: {json.dumps(site_config.get('site', {}).get('description', ''))},
    navigation: {json.dumps(navigation, indent=4)},
    social: {json.dumps(social, indent=4)},
    currentYear: new Date().getFullYear()
}};

/**
 * Initialize navigation on page load
 */
function initNavigation() {{
    const currentPage = window.location.pathname.split('/').pop() || 'index.html';
    
    // Update active state in navigation
    SITE_CONFIG.navigation.forEach(item => {{
        item.active = item.url === currentPage;
    }});
}}

/**
 * Toggle mobile menu
 */
function toggleMobileMenu() {{
    const menu = document.getElementById('mobile-menu');
    if (menu) {{
        menu.classList.toggle('hidden');
    }}
}}

/**
 * Build navigation HTML from SITE_CONFIG and inject into the page.
 * Targets elements with id="site-nav" or the first <nav> on the page.
 */
function injectNavigation() {{
    const nav = SITE_CONFIG.navigation;
    if (!nav || nav.length === 0) return;

    const container = document.getElementById('site-nav')
                   || document.querySelector('nav ul')
                   || document.querySelector('nav');
    if (!container) return;

    const currentPage = window.location.pathname.split('/').pop() || 'index.html';
    const isList = container.tagName === 'UL';

    const links = nav.map(item => {{
        const isActive = item.url === currentPage;
        const target = item.target ? ` target="${{item.target}}"` : '';
        const cls = (item['class'] || '') + (isActive ? ' active' : '');
        const a = `<a href="${{item.url}}" class="nav-link${{cls ? ' ' + cls.trim() : ''}}"${{target}}>${{item.title}}</a>`;
        return isList ? `<li>${{a}}</li>` : a;
    }}).join('\\n');

    container.innerHTML = links;
}}

/**
 * Initialize page
 */
document.addEventListener('DOMContentLoaded', () => {{
    initNavigation();
    injectNavigation();
    
    // Update copyright year if element exists
    const yearElement = document.getElementById('current-year');
    if (yearElement) {{
        yearElement.textContent = SITE_CONFIG.currentYear;
    }}
}});
"""
            
            # Save to docs/assets/js/
            js_dir = os.path.join(self.website_root, 'assets', 'js')
            os.makedirs(js_dir, exist_ok=True)
            js_path = os.path.join(js_dir, 'site-config.js')
            
            with open(js_path, 'w', encoding='utf-8') as f:
                f.write(js_content)
            
            print(f"✓ Generated {js_path}")
            return True
            
        except Exception as e:
            print(f"Error generating site-config.js: {e}")
            return False
    
    def initialize_static_assets(self):
        """Initialize static CSS and JS files for the website"""
        try:
            # Load current branding
            branding = self.load_branding_config()
            
            # Create assets directories
            css_dir = os.path.join(self.website_root, 'assets', 'css')
            js_dir = os.path.join(self.website_root, 'assets', 'js')
            img_dir = os.path.join(self.website_root, 'assets', 'images')
            os.makedirs(css_dir, exist_ok=True)
            os.makedirs(js_dir, exist_ok=True)
            os.makedirs(img_dir, exist_ok=True)
            
            # Generate custom.css with current branding
            css_content = self.generate_custom_css({
                'colors': {
                    'primary': branding.get('primaryColor', '#1b5fa3'),
                    'secondary': branding.get('secondaryColor', '#144a84'),
                    'accent': branding.get('accentColor', '#f9943b')
                },
                'typography': {
                    'fontFamily': 'system',
                    'borderRadius': 'md'
                },
                'customCSS': ''
            })
            
            css_path = os.path.join(css_dir, 'custom.css')
            with open(css_path, 'w', encoding='utf-8') as f:
                f.write(css_content)
            print(f"✓ Created {css_path}")
            
            # Copy or create site.js
            source_js = os.path.join(os.path.dirname(self.admin_dir), 'assets', 'js', 'site.js')
            dest_js = os.path.join(js_dir, 'site.js')
            if os.path.exists(source_js):
                shutil.copy2(source_js, dest_js)
                print(f"✓ Copied {dest_js}")
            else:
                # Create basic site.js if source doesn't exist
                basic_js = """// Site utilities
function toggleMobileMenu() {
    const menu = document.getElementById('mobile-menu');
    if (menu) menu.classList.toggle('hidden');
}
document.addEventListener('DOMContentLoaded', () => {
    const yearEl = document.getElementById('current-year');
    if (yearEl) yearEl.textContent = new Date().getFullYear();
});
"""
                with open(dest_js, 'w', encoding='utf-8') as f:
                    f.write(basic_js)
                print(f"✓ Created {dest_js}")
            
            # Generate site-config.js with navigation
            self.generate_site_config_js()

            # First-party analytics beacon (for pages that load it by src)
            if analytics_api:
                analytics_api.copy_beacon(self.website_root)
            
            print("✓ Static assets initialized")
            return True
            
        except Exception as e:
            print(f"Error initializing static assets: {e}")
            return False

    def generate_custom_css(self, branding_data):
        """Generate custom CSS with branding variables"""
        colors = branding_data.get('colors', {})
        typography = branding_data.get('typography', {})
        custom_css = branding_data.get('customCSS', '')
        
        css_content = f"""/* ForgeWeb Custom Styles - Auto-generated */
:root {{
    /* Brand colors */
    --brand-primary: {colors.get('primary', '#1b5fa3')};
    --brand-secondary: {colors.get('secondary', '#144a84')};
    --brand-accent: {colors.get('accent', '#f9943b')};
    
    /* Additional brand variables */
    --brand-text: #1f2937;
    --brand-bg: #f9fafb;
    --brand-border: #e5e7eb;
}}

/* Typography */
{self.get_font_css(typography)}

/* Custom button styles */
.btn-brand {{
    background-color: var(--brand-primary);
    color: white;
    padding: 0.75rem 1.5rem;
    border-radius: {self.get_border_radius(typography.get('borderRadius', 'md'))};
    font-weight: 500;
    transition: background-color 0.2s;
}}

.btn-brand:hover {{
    background-color: var(--brand-secondary);
}}

.btn-brand-outline {{
    border: 2px solid var(--brand-primary);
    color: var(--brand-primary);
    padding: 0.75rem 1.5rem;
    border-radius: {self.get_border_radius(typography.get('borderRadius', 'md'))};
    font-weight: 500;
    background: transparent;
    transition: all 0.2s;
}}

.btn-brand-outline:hover {{
    background-color: var(--brand-primary);
    color: white;
}}

/* Navigation enhancements */
.nav-link {{
    color: #374151;
    transition: color 0.2s;
}}

.nav-link:hover {{
    color: var(--brand-primary);
}}

.nav-link.active {{
    color: var(--brand-primary);
}}

/* Card hover effects */
.card-hover {{
    transition: transform 0.3s ease, box-shadow 0.3s ease;
}}

.card-hover:hover {{
    transform: translateY(-4px);
    box-shadow: 0 20px 40px rgba(0,0,0,0.1);
}}

/* Custom CSS from user */
{custom_css}
"""
        return css_content

    def get_font_css(self, typography):
        """Generate font CSS based on typography settings"""
        font_family = typography.get('fontFamily', 'system')
        custom_url = typography.get('customFontUrl', '')
        
        if font_family == 'custom' and custom_url:
            return f"""@import url('{custom_url}');
body {{ font-family: 'Custom Font', system-ui, sans-serif; }}"""
        elif font_family == 'inter':
            return """@import url('https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700&display=swap');
body { font-family: 'Inter', system-ui, sans-serif; }"""
        elif font_family == 'roboto':
            return """@import url('https://fonts.googleapis.com/css2?family=Roboto:wght@300;400;500;700&display=swap');
body { font-family: 'Roboto', system-ui, sans-serif; }"""
        elif font_family == 'opensans':
            return """@import url('https://fonts.googleapis.com/css2?family=Open+Sans:wght@300;400;500;600;700&display=swap');
body { font-family: 'Open Sans', system-ui, sans-serif; }"""
        elif font_family == 'lato':
            return """@import url('https://fonts.googleapis.com/css2?family=Lato:wght@300;400;700&display=swap');
body { font-family: 'Lato', system-ui, sans-serif; }"""
        elif font_family == 'montserrat':
            return """@import url('https://fonts.googleapis.com/css2?family=Montserrat:wght@300;400;500;600;700&display=swap');
body { font-family: 'Montserrat', system-ui, sans-serif; }"""
        else:
            return """body { font-family: system-ui, -apple-system, sans-serif; }"""

    def get_border_radius(self, radius_setting):
        """Convert border radius setting to CSS value"""
        radius_map = {
            'none': '0px',
            'sm': '4px',
            'md': '8px',
            'lg': '12px',
            'xl': '16px',
            'full': '50%'
        }
        return radius_map.get(radius_setting, '8px')

    def update_env_variables(self, branding_data):
        """Update environment variables with branding data"""
        try:
            colors = branding_data.get('colors', {})
            # Update in-memory configuration (for current session)
            if colors.get('primary'):
                os.environ['BRAND_PRIMARY_COLOR'] = colors['primary']
            if colors.get('secondary'):
                os.environ['BRAND_SECONDARY_COLOR'] = colors['secondary']
            if colors.get('accent'):
                os.environ['BRAND_ACCENT_COLOR'] = colors['accent']
        except Exception as e:
            print(f"Warning: Could not update environment variables: {e}")
    
    # Navigation API handlers
    def handle_navigation_add(self):
        """Handle POST /api/navigation - Add new navigation item"""
        try:
            if not self.db:
                self.send_json_error(500, 'Database not available')
                return
            
            # Read request body
            content_length = int(self.headers.get('Content-Length', 0))
            post_data = self.rfile.read(content_length)
            data = json.loads(post_data.decode('utf-8'))
            
            # Extract parameters
            title = data.get('title', '').strip()
            url = data.get('url', '').strip()
            position = data.get('position', 0)
            parent_id = data.get('parent_id')
            is_active = data.get('is_active', True)
            open_new_tab = data.get('open_new_tab', False)
            css_class = data.get('css_class', '')
            
            # Validate required fields
            if not title or not url:
                self.send_json_error(400, 'Title and URL are required')
                return
            
            # Add to database
            nav_id = self.db.add_navigation_item(
                title=title,
                url=url,
                position=position,
                parent_id=parent_id,
                is_active=is_active,
                open_new_tab=open_new_tab,
                css_class=css_class
            )
            
            # Regenerate site-config.js
            self.generate_site_config_js()
            
            self.send_json_response({
                'success': True,
                'id': nav_id,
                'message': 'Navigation item added successfully'
            })
            
        except Exception as e:
            print(f"Error adding navigation item: {e}")
            self.send_json_error(500, str(e))
    
    def handle_navigation_update(self):
        """Handle PUT/POST /api/navigation/:id - Update navigation item"""
        try:
            if not self.db:
                self.send_json_error(500, 'Database not available')
                return
            
            # Extract ID from path
            nav_id = self.path.split('/')[-1]
            try:
                nav_id = int(nav_id)
            except ValueError:
                self.send_json_error(400, 'Invalid navigation ID')
                return
            
            # Read request body
            content_length = int(self.headers.get('Content-Length', 0))
            post_data = self.rfile.read(content_length)
            data = json.loads(post_data.decode('utf-8'))
            
            # Update in database (only provided fields)
            success = self.db.update_navigation_item(
                nav_id=nav_id,
                title=data.get('title'),
                url=data.get('url'),
                position=data.get('position'),
                parent_id=data.get('parent_id'),
                is_active=data.get('is_active'),
                open_new_tab=data.get('open_new_tab'),
                css_class=data.get('css_class')
            )
            
            if not success:
                self.send_json_error(404, 'Navigation item not found')
                return
            
            # Regenerate site-config.js
            self.generate_site_config_js()
            
            self.send_json_response({
                'success': True,
                'message': 'Navigation item updated successfully'
            })
            
        except Exception as e:
            print(f"Error updating navigation item: {e}")
            self.send_json_error(500, str(e))
    
    def handle_navigation_delete(self):
        """Handle DELETE /api/navigation/:id - Delete navigation item"""
        try:
            if not self.db:
                self.send_json_error(500, 'Database not available')
                return
            
            # Extract ID from path
            nav_id = self.path.split('/')[-1]
            try:
                nav_id = int(nav_id)
            except ValueError:
                self.send_json_error(400, 'Invalid navigation ID')
                return
            
            # Delete from database
            success = self.db.delete_navigation_item(nav_id)
            
            if not success:
                self.send_json_error(404, 'Navigation item not found')
                return
            
            # Regenerate site-config.js
            self.generate_site_config_js()
            
            self.send_json_response({
                'success': True,
                'message': 'Navigation item deleted successfully'
            })
            
        except Exception as e:
            print(f"Error deleting navigation item: {e}")
            self.send_json_error(500, str(e))


    def handle_social_accounts(self):
        """Handle social media accounts save/update"""
        try:
            content_length = int(self.headers.get('Content-Length', 0))
            post_data = self.rfile.read(content_length)
            accounts_data = json.loads(post_data.decode('utf-8'))
            
            # Save to site-config.json
            site_config_path = os.path.join(self.state_dir, 'site-config.json')
            site_config = {}
            if os.path.exists(site_config_path):
                with open(site_config_path, 'r') as f:
                    site_config = json.load(f)
            
            site_config['social'] = accounts_data
            
            with open(site_config_path, 'w') as f:
                json.dump(site_config, f, indent=2)
            
            # Also save to database if available
            if self.db:
                self.db.set_site_config('social', accounts_data)
            
            self.send_json_response({
                'success': True,
                'message': 'Social media accounts saved successfully'
            })
            
        except Exception as e:
            print(f"Error saving social accounts: {e}")
            self.send_json_error(500, str(e))
    
    def handle_settings(self):
        """Handle app settings save/update"""
        try:
            content_length = int(self.headers.get('Content-Length', 0))
            post_data = self.rfile.read(content_length)
            settings_data = json.loads(post_data.decode('utf-8'))
            
            # Save to site-config.json
            site_config_path = os.path.join(self.state_dir, 'site-config.json')
            site_config = {}
            if os.path.exists(site_config_path):
                with open(site_config_path, 'r') as f:
                    site_config = json.load(f)
            
            # Merge settings into config
            site_config['settings'] = settings_data
            
            with open(site_config_path, 'w') as f:
                json.dump(site_config, f, indent=2)
            
            # Also save to database if available
            if self.db:
                # Save each setting category to database
                for category, values in settings_data.items():
                    for key, value in values.items():
                        self.db.set_setting(category, key, value)
            
            self.send_json_response({
                'success': True,
                'message': 'Settings saved successfully'
            })
            
        except Exception as e:
            print(f"Error saving settings: {e}")
            self.send_json_error(500, str(e))

    def handle_menu_import_seed(self):
        """Import XLSX seed data into docs/assets/data/menu-content.json"""
        try:
            content_length = int(self.headers.get('Content-Length', 0))
            body = json.loads(self.rfile.read(content_length).decode('utf-8')) if content_length else {}
            seed_file = (body.get('seed_file') or 'washoku_plus_100_meals_seed.xlsx').strip()

            if '..' in seed_file or seed_file.startswith('/'):
                self.send_json_error(400, 'Invalid seed file path')
                return

            repo_root = self.site.repo_root
            candidates = [
                os.path.join(repo_root, seed_file),
                os.path.join(self.website_root, seed_file),
                os.path.join(self.website_root, 'assets', 'uploads', os.path.basename(seed_file)),
            ]

            xlsx_path = next((p for p in candidates if os.path.exists(p) and os.path.isfile(p)), None)
            if not xlsx_path:
                self.send_json_error(404, f'Seed file not found: {seed_file}')
                return

            payload = self.build_menu_content_from_xlsx(xlsx_path)
            out_path = os.path.join(self.website_root, 'assets', 'data', 'menu-content.json')
            os.makedirs(os.path.dirname(out_path), exist_ok=True)
            with open(out_path, 'w', encoding='utf-8') as f:
                json.dump(payload, f, indent=2)

            self.send_json_response({
                'success': True,
                'message': 'Menu seed imported successfully',
                'path': 'assets/data/menu-content.json',
                'meal_count': len(payload.get('meals', [])),
                'category_count': len(payload.get('categories', []))
            })
        except Exception as e:
            print(f"Error importing menu seed: {e}")
            self.send_json_error(500, str(e))

    def handle_menu_next_dish_asset_id(self):
        """Return the next available meal-cat asset id based on dish-map.json."""
        try:
            dish_map_path = os.path.join(self.website_root, 'assets', 'data', 'dish-map.json')
            assets = []
            if os.path.exists(dish_map_path):
                with open(dish_map_path, 'r', encoding='utf-8') as f:
                    payload = json.load(f)
                    if isinstance(payload, dict):
                        assets = payload.get('assets') or []

            max_num = 0
            for asset in assets:
                asset_id = (asset or {}).get('id', '') if isinstance(asset, dict) else ''
                match = re.match(r'^meal-cat-(\d+)$', asset_id)
                if match:
                    max_num = max(max_num, int(match.group(1)))

            next_num = max_num + 1
            next_id = f'meal-cat-{next_num:02d}'
            next_path = f'assets/images/dishes/{next_id}.png'

            self.send_json_response({
                'success': True,
                'next_id': next_id,
                'next_path': next_path,
                'next_number': next_num
            })
        except Exception as e:
            print(f"Error generating next dish asset id: {e}")
            self.send_json_error(500, str(e))

    def slugify_text(self, value):
        text = (value or '').strip().lower()
        text = re.sub(r'[^a-z0-9]+', '-', text)
        return text.strip('-') or 'uncategorized'

    def infer_menu_category(self, meal_name, meal_type, cuisine):
        """Infer a visual-friendly category from meal text."""
        text = f"{meal_name or ''} {meal_type or ''} {cuisine or ''}".lower()

        rules = [
            ('bowls', ['bowl', 'rice bowl', 'grain bowl']),
            ('wraps-and-rolls', ['wrap', 'burrito', 'roll', 'hand roll']),
            ('soups-and-noodles', ['soup', 'broth', 'ramen', 'udon', 'noodle']),
            ('salads', ['salad']),
            ('sandwiches', ['sandwich', 'toastie', 'toast']),
            ('burgers', ['burger', 'slider']),
            ('pizza', ['pizza', 'flatbread']),
            ('sushi-and-rice', ['sushi', 'onigiri', 'nigiri', 'maki']),
            ('plates-and-bento', ['plate', 'bento', 'platter'])
        ]

        for category_id, keywords in rules:
            if any(keyword in text for keyword in keywords):
                return category_id

        return 'global-favorites'

    def build_menu_content_from_xlsx(self, xlsx_path):
        """Convert XLSX meal seed into menu-content payload."""
        ns = {'a': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
        rel_ns = '{http://schemas.openxmlformats.org/package/2006/relationships}'

        with zipfile.ZipFile(xlsx_path) as archive:
            workbook = ET.fromstring(archive.read('xl/workbook.xml'))
            rels = ET.fromstring(archive.read('xl/_rels/workbook.xml.rels'))
            rel_map = {r.attrib['Id']: r.attrib['Target'] for r in rels.findall(f'{rel_ns}Relationship')}

            sheets = {}
            for sheet in workbook.findall('a:sheets/a:sheet', ns):
                rel_id = sheet.attrib.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id')
                target = rel_map[rel_id].lstrip('/')
                if not target.startswith('xl/'):
                    target = f"xl/{target}"
                sheets[sheet.attrib['name']] = target

            shared_strings = []
            if 'xl/sharedStrings.xml' in archive.namelist():
                root = ET.fromstring(archive.read('xl/sharedStrings.xml'))
                for si in root.findall('a:si', ns):
                    parts = [text_node.text or '' for text_node in si.findall('.//a:t', ns)]
                    shared_strings.append(''.join(parts))

            def cell_value(cell):
                cell_type = cell.attrib.get('t')
                raw_node = cell.find('a:v', ns)
                if raw_node is None:
                    inline_node = cell.find('a:is/a:t', ns)
                    return (inline_node.text if inline_node is not None else '').strip()
                raw = (raw_node.text or '').strip()
                if cell_type == 's':
                    try:
                        return shared_strings[int(raw)].strip()
                    except Exception:
                        return raw
                return raw

            meals_sheet_path = sheets.get('Meals')
            if not meals_sheet_path:
                raise ValueError('Meals sheet not found in workbook')

            sheet_root = ET.fromstring(archive.read(meals_sheet_path))
            rows = sheet_root.findall('a:sheetData/a:row', ns)

            headers = []
            meals = []

            def to_int(value):
                try:
                    return int(float(value))
                except Exception:
                    return None

            for row_index, row in enumerate(rows):
                values = [cell_value(cell) for cell in row.findall('a:c', ns)]
                if row_index == 0:
                    headers = values
                    continue
                if not values or not values[0]:
                    continue

                while len(values) < len(headers):
                    values.append('')

                raw = dict(zip(headers, values))
                cuisine = raw.get('cuisine') or 'General'
                meal_name = raw.get('name') or ''
                meal_type = raw.get('meal_type') or ''
                category_id = self.infer_menu_category(meal_name, meal_type, cuisine)

                meals.append({
                    'id': raw.get('id') or self.slugify_text(raw.get('name') or ''),
                    'name': meal_name or 'Untitled meal',
                    'category': category_id,
                    'cuisine': cuisine,
                    'mealType': meal_type or 'Any',
                    'isVegetarian': raw.get('is_vegetarian') == '1',
                    'isPescatarian': raw.get('is_pescatarian') == '1',
                    'protein': raw.get('protein_component') or '',
                    'plants': [x.strip() for x in (raw.get('plant_components') or '').split(',') if x.strip()],
                    'smartStarch': raw.get('smart_starch') or '',
                    'flavor': raw.get('flavor_or_sauce') or '',
                    'prepMinutes': to_int(raw.get('prep_time_min') or ''),
                    'estimatedCalories': to_int(raw.get('estimated_calories') or ''),
                    'estimatedProteinG': to_int(raw.get('estimated_protein_g') or ''),
                    'allergens': [x.strip() for x in (raw.get('common_allergens') or '').split(',') if x.strip()],
                    'wheatWarning': raw.get('wheat_warning') or '',
                    'nutWarning': raw.get('nut_warning') or '',
                    'alternatives': raw.get('suggested_alternatives') or '',
                    'tags': [x.strip() for x in (raw.get('tags') or '').split(',') if x.strip()],
                    'mapsSearchTerms': [x.strip() for x in (raw.get('apple_maps_search_terms') or '').split(',') if x.strip()],
                    'portionNote': raw.get('portion_note') or '',
                    'image': ''
                })

            category_counts = {}
            for meal in meals:
                category_counts[meal['category']] = category_counts.get(meal['category'], 0) + 1

            categories = []
            for category_id, count in sorted(category_counts.items(), key=lambda item: item[0]):
                title_map = {
                    'bowls': 'Bowls',
                    'wraps-and-rolls': 'Wraps & Rolls',
                    'soups-and-noodles': 'Soups & Noodles',
                    'salads': 'Salads',
                    'sandwiches': 'Sandwiches',
                    'burgers': 'Burgers',
                    'pizza': 'Pizza',
                    'sushi-and-rice': 'Sushi & Rice',
                    'plates-and-bento': 'Plates & Bento',
                    'global-favorites': 'Global Favorites'
                }
                title = title_map.get(category_id, ' '.join(token.capitalize() for token in category_id.split('-')))
                categories.append({
                    'id': category_id,
                    'name': title,
                    'description': f'{title} meal ideas',
                    'image': '',
                    'mealCount': count
                })

            return {
                'version': '1.0.0',
                'seed': {
                    'source': os.path.basename(xlsx_path),
                    'importedAt': datetime.utcnow().replace(microsecond=0).isoformat() + 'Z',
                    'mealCount': len(meals)
                },
                'categories': categories,
                'meals': meals,
                'sproutSayings': [
                    'One balanced meal can reset your whole day.',
                    'Keep it simple: protein, plants, smart starch, and flavor.',
                    'Good meals are repeatable, not perfect.',
                    'Choose one color to add to your plate today.',
                    'Small prep today makes tomorrow easier.',
                    'Consistency beats intensity every time.',
                    'A calm meal plan is still a strong plan.',
                    'When in doubt, build a bowl and breathe.',
                    'Progress is made of tiny meal decisions.',
                    'You do not need novelty; you need rhythm.',
                    'Let your plate do one kind thing for future-you.',
                    'Satisfaction matters. Build meals you can sustain.'
                ],
                'welcomeMessages': [
                    'Welcome back. Let us build one balanced meal together.',
                    'Hi, I am Sprout. Want a quick meal idea for today?',
                    'Great to see you. Ready for a calm, protein-forward plan?',
                    'Welcome in. We can keep this simple and tasty.',
                    'Your next good meal is only four parts away.'
                ]
            }
    
    def load_social_accounts(self):
        """Load social media accounts from config"""
        try:
            # Try database first
            if self.db:
                social_data = self.db.get_site_config('social')
                if social_data:
                    return social_data
            
            # Fallback to file
            site_config_path = os.path.join(self.state_dir, 'site-config.json')
            if os.path.exists(site_config_path):
                with open(site_config_path, 'r') as f:
                    site_config = json.load(f)
                    return site_config.get('social', {})
            
            # Return empty structure
            return {
                'linkedin': {'company': '', 'personal': '', 'template': ''},
                'bluesky': {'handle': '', 'display': '', 'template': ''},
                'mastodon': {'instance': '', 'username': '', 'template': ''}
            }
        except Exception as e:
            print(f"Error loading social accounts: {e}")
            return {}
    
    def load_settings(self):
        """Load app settings from database or config file"""
        try:
            settings = {}
            
            # Try database first
            if self.db:
                # Load settings by category
                for category in ['aiProviders', 'content', 'social']:
                    category_settings = self.db.get_site_config(f'settings_{category}')
                    if category_settings:
                        settings[category] = category_settings
            
            # Fallback to file
            if not settings:
                site_config_path = os.path.join(self.state_dir, 'site-config.json')
                if os.path.exists(site_config_path):
                    with open(site_config_path, 'r') as f:
                        site_config = json.load(f)
                        settings = site_config.get('settings', {})
            
            return settings
        except Exception as e:
            print(f"Error loading settings: {e}")
            return {}

    def handle_html_import(self):
        """Handle HTML import requests"""
        try:
            # Placeholder for HTML import functionality
            self.send_json_response({
                'success': False,
                'message': 'HTML import functionality coming soon'
            })
        except Exception as e:
            self.send_json_error(500, str(e))

    def create_github_repo(self, site_data):
        """Create GitHub repository (requires requests library)"""
        if not requests:
            return {'success': False, 'error': 'requests library not available'}
        
        github_token = site_data.get('githubToken')
        if not github_token:
            return {'success': False, 'error': 'No GitHub token provided'}
        
        try:
            # Create repository via GitHub API
            headers = {
                'Authorization': f'token {github_token}',
                'Accept': 'application/vnd.github.v3+json'
            }
            
            repo_data = {
                'name': site_data.get('githubRepo'),
                'description': site_data.get('siteDescription', 'Website created with ForgeWeb'),
                'homepage': f"https://{site_data.get('githubUsername')}.github.io/{site_data.get('githubRepo')}",
                'private': False,
                'has_pages': True
            }
            
            response = requests.post(
                'https://api.github.com/user/repos',
                headers=headers,
                json=repo_data
            )
            
            if response.status_code == 201:
                return {'success': True, 'message': 'GitHub repository created successfully'}
            else:
                return {'success': False, 'error': f'GitHub API error: {response.status_code}'}
                
        except Exception as e:
            return {'success': False, 'error': f'GitHub creation failed: {str(e)}'}

    def write_file(self, path, content):
        """Write file to website root"""
        full_path = os.path.join(self.website_root, path)
        dir_path = os.path.dirname(full_path)
        
        if not os.path.exists(dir_path):
            os.makedirs(dir_path, exist_ok=True)
        
        with open(full_path, 'w', encoding='utf-8') as f:
            f.write(content)

    def clean_path(self, path):
        """Clean and validate file path"""
        clean_path = path.replace('../', '')
        if clean_path.startswith('/'):
            clean_path = clean_path[1:]
        return clean_path

    # ── GitHub Pages Deploy ────────────────────────────────

    def _get_repo_root(self):
        """Get the git repository root directory"""
        return self.site.repo_root

    def _run_git(self, args, check=True):
        """Run a git command in the repo root and return the result"""
        repo_root = self._get_repo_root()
        result = subprocess.run(
            ['git'] + args,
            cwd=repo_root,
            capture_output=True,
            text=True,
            timeout=30
        )
        if check and result.returncode != 0:
            raise RuntimeError(result.stderr.strip() or f"git {args[0]} failed")
        return result

    def handle_github_status(self):
        """GET /api/github/status — changed files, current branch, remote info"""
        try:
            # Current branch
            branch_result = self._run_git(['rev-parse', '--abbrev-ref', 'HEAD'])
            branch = branch_result.stdout.strip()

            # Porcelain status (machine-readable)
            status_result = self._run_git(['status', '--porcelain'], check=False)
            lines = [l for l in status_result.stdout.strip().split('\n') if l]
            changed_files = []
            for line in lines:
                status_code = line[:2].strip()
                filepath = line[3:]
                changed_files.append({'status': status_code, 'path': filepath})

            # Remote URL
            remote_result = self._run_git(['remote', 'get-url', 'origin'], check=False)
            remote_url = remote_result.stdout.strip() if remote_result.returncode == 0 else ''

            # Unpushed commits
            unpushed_result = self._run_git(
                ['log', f'origin/{branch}..HEAD', '--oneline'],
                check=False
            )
            unpushed = [l for l in unpushed_result.stdout.strip().split('\n') if l] if unpushed_result.returncode == 0 else []

            self.send_json_response({
                'branch': branch,
                'remote_url': remote_url,
                'changed_files': changed_files,
                'unpushed_commits': unpushed,
                'clean': len(changed_files) == 0
            })
        except Exception as e:
            self.send_json_error(500, str(e))

    def handle_github_commit(self):
        """POST /api/github/commit — stage all and commit with a message"""
        try:
            content_length = int(self.headers.get('Content-Length', 0))
            body = json.loads(self.rfile.read(content_length).decode('utf-8')) if content_length else {}
            message = body.get('message', '').strip()
            if not message:
                self.send_json_error(400, 'Commit message is required')
                return

            # Stage all changes
            self._run_git(['add', '-A'])

            # Check there is something to commit
            status = self._run_git(['status', '--porcelain'], check=False)
            staged = [l for l in status.stdout.strip().split('\n') if l]
            if not staged:
                self.send_json_error(400, 'Nothing to commit — working tree clean')
                return

            # Commit
            self._run_git(['commit', '-m', message])

            # Get the new commit hash
            hash_result = self._run_git(['rev-parse', '--short', 'HEAD'])
            commit_hash = hash_result.stdout.strip()

            self.send_json_response({
                'success': True,
                'commit': commit_hash,
                'message': message,
                'files_committed': len(staged)
            })
        except Exception as e:
            self.send_json_error(500, str(e))

    def handle_github_push(self):
        """POST /api/github/push — push current branch to origin"""
        try:
            branch_result = self._run_git(['rev-parse', '--abbrev-ref', 'HEAD'])
            branch = branch_result.stdout.strip()

            self._run_git(['push', 'origin', branch])

            self.send_json_response({
                'success': True,
                'branch': branch,
                'message': f'Pushed to origin/{branch}'
            })
        except Exception as e:
            self.send_json_error(500, str(e))

    def handle_github_log(self):
        """GET /api/github/log — recent commit history"""
        try:
            log_result = self._run_git([
                'log', '--oneline', '--format=%H|%h|%s|%an|%ar', '-20'
            ], check=False)
            commits = []
            for line in log_result.stdout.strip().split('\n'):
                if '|' not in line:
                    continue
                parts = line.split('|', 4)
                if len(parts) == 5:
                    commits.append({
                        'hash': parts[0],
                        'short_hash': parts[1],
                        'message': parts[2],
                        'author': parts[3],
                        'date': parts[4]
                    })
            self.send_json_response({'commits': commits})
        except Exception as e:
            self.send_json_error(500, str(e))

    # ------------------------------------------------------------------
    # First-party analytics (see devdocs/ANALYTICS.md)
    # ------------------------------------------------------------------
    def with_analytics(self, page_html):
        """Inject/refresh/remove the analytics beacon in a built page per current settings."""
        if not analytics_api:
            return page_html
        try:
            return analytics_api.inject(page_html, analytics_api.load_settings(self.state_dir))
        except Exception as e:
            print(f"⚠️  Analytics injection skipped: {e}")
            return page_html

    def _analytics_json(self, status, data):
        """JSON reply without ForgeWeb's usual wildcard CORS: stats stay readable only by the admin."""
        body = json.dumps(data).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def _same_origin(self):
        """Reject cross-site requests (a page on another site posting to localhost)."""
        origin = self.headers.get('Origin')
        if not origin:
            return True
        host = urlparse(origin).netloc
        return host == self.headers.get('Host', '')

    def handle_analytics_get(self, parsed_path):
        if not analytics_api:
            self._analytics_json(500, {'error': 'Analytics module not available'})
            return
        if not self._same_origin():
            self._analytics_json(403, {'error': 'cross-origin request refused'})
            return
        settings = analytics_api.load_settings(self.state_dir)
        query = parse_qs(parsed_path.query)
        if parsed_path.path == '/api/analytics/config':
            self._analytics_json(200, analytics_api.public_settings(settings))
        elif parsed_path.path == '/api/analytics/stats':
            try:
                days = int((query.get('days') or ['28'])[0])
                site = (query.get('site') or [None])[0]
                self._analytics_json(200, analytics_api.stats(settings, days=days, site=site))
            except analytics_api.StatsError as e:
                self._analytics_json(e.status if 400 <= e.status < 600 else 502, {'error': str(e)})
            except ValueError as e:
                self._analytics_json(400, {'error': str(e)})
        else:
            self._analytics_json(404, {'error': 'Analytics endpoint not found'})

    def handle_analytics_post(self):
        if not analytics_api:
            self._analytics_json(500, {'error': 'Analytics module not available'})
            return
        if not self._same_origin():
            self._analytics_json(403, {'error': 'cross-origin request refused'})
            return
        try:
            length = int(self.headers.get('Content-Length') or 0)
            data = json.loads(self.rfile.read(length).decode('utf-8') or '{}') if length else {}
            if self.path == '/api/analytics/config':
                saved = analytics_api.save_settings(self.state_dir, data)
                self._analytics_json(200, {'success': True, 'settings': analytics_api.public_settings(saved)})
            elif self.path == '/api/analytics/seed-sample':
                site, n = analytics_api.seed_sample(analytics_api.load_settings(self.state_dir))
                self._analytics_json(200, {'success': True, 'site': site, 'views': n})
            else:
                self._analytics_json(404, {'error': 'Analytics endpoint not found'})
        except ValueError as e:
            self._analytics_json(400, {'error': str(e)})
        except Exception as e:
            self._analytics_json(500, {'error': str(e)})

    def send_json_response(self, data):
        """Send JSON response"""
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.end_headers()
        self.wfile.write(json.dumps(data).encode('utf-8'))

    def send_json_error(self, status_code, message):
        """Send JSON error response"""
        self.send_response(status_code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.end_headers()
        error_data = {'error': message, 'status': status_code}
        self.wfile.write(json.dumps(error_data).encode('utf-8'))

    def do_OPTIONS(self):
        """Handle CORS preflight requests"""
        self.send_response(200)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.end_headers()

def start_forgeweb_server(port=8000, host='localhost'):
    """Start the ForgeWeb server"""
    try:
        server = HTTPServer((host, port), ForgeWebHandler)
        server.server_port = port  # Store port for handlers to access
        
        sites = ForgeWebHandler.sites = SiteManager()
        if sites.multi:
            listing = '\n'.join(f'   {s.id:<22} {s.website_root}' for s in sites.all())
            layout = f"""📂 Sites in {sites.sites_dir}:
{listing or '   (none yet: clone a site repo into this folder)'}"""
        else:
            site = sites.get()
            layout = f"""📂 Directory Structure:
   Repository Root:     {site.repo_root}/
   ➡️  Your pages save to: {site.website_root}/
   ➡️  ForgeWeb excluded via .gitignore"""

        print(f"""
🚀 ForgeWeb Server Running!

{layout}

🌐 Admin Dashboard:
   http://{host}:{port}/admin/
   
💡 First Steps:
   1. Open the admin dashboard above
   2. Choose a design system (auto-prompts)
   3. Your homepage will be auto-generated
   4. Then preview at: http://{host}:{port}/
   
📚 Documentation:
   • Quick Start: ForgeWeb/QUICK-START.md
   • Setup Guide: ForgeWeb/SETUP-REPO.md
   
Press Ctrl+C to stop the server.
        """)
        
        server.serve_forever()
        
    except KeyboardInterrupt:
        print("\n👋 ForgeWeb server stopped.")
    except Exception as e:
        print(f"❌ Server error: {e}")

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='ForgeWeb Local Server')
    parser.add_argument('--port', type=int, default=int(os.getenv('PORT') or 8000),
                        help='Port number (default: PORT from .env, or 8000)')
    parser.add_argument('--host', default='localhost', help='Host address (default: localhost)')
    
    args = parser.parse_args()
    start_forgeweb_server(args.port, args.host)