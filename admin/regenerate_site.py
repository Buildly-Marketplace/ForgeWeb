#!/usr/bin/env python3
"""
ForgeWeb Site Generator
Regenerates the docs/index.html site from templates with current branding settings
"""

import os
import sys
import json
import re
from datetime import datetime

# Get paths
script_dir = os.path.dirname(os.path.abspath(__file__))
forge_web_dir = os.path.dirname(script_dir)
repo_root = os.path.dirname(forge_web_dir)
docs_dir = os.path.join(repo_root, 'docs')
templates_dir = os.path.join(forge_web_dir, 'templates')

def load_branding():
    """Load branding configuration from JSON files"""
    branding = {
        'colors': {
            'primary': '#10b981',
            'secondary': '#059669',
            'accent': '#34d399',
            'dark': '#0a0a0a',
            'light': '#ecfdf5'
        },
        'typography': {
            'headingFont': 'Poppins',
            'bodyFont': 'Inter'
        },
        'brand': {
            'name': 'Devotion.Fit',
            'tagline': 'Personal Training & Fitness Coaching',
            'logo': 'assets/images/eileen-logo-badge.webp',
            'logoPng': 'assets/images/eileen-logo-badge.png',
            'favicon': 'assets/images/favicon.png'
        }
    }
    
    # Load from branding-config.json
    branding_config_path = os.path.join(script_dir, 'branding-config.json')
    if os.path.exists(branding_config_path):
        try:
            with open(branding_config_path, 'r', encoding='utf-8') as f:
                config = json.load(f)
                if 'colors' in config:
                    branding['colors'].update(config['colors'])
                if 'typography' in config:
                    branding['typography'].update(config['typography'])
                if 'brand' in config:
                    branding['brand'].update(config['brand'])
        except Exception as e:
            print(f"Warning: Could not load branding-config.json: {e}")
    
    # Load from site-config.json
    site_config_path = os.path.join(script_dir, 'site-config.json')
    if os.path.exists(site_config_path):
        try:
            with open(site_config_path, 'r', encoding='utf-8') as f:
                config = json.load(f)
                if 'site' in config:
                    branding['brand']['name'] = config['site'].get('name', branding['brand']['name'])
                    branding['brand']['tagline'] = config['site'].get('description', branding['brand']['tagline'])
        except Exception as e:
            print(f"Warning: Could not load site-config.json: {e}")
    
    return branding


def generate_tailwind_config(branding):
    """Generate Tailwind CSS config script"""
    colors = branding['colors']
    primary = colors['primary']
    
    # Generate brand color palette from primary
    # These are approximations based on the primary color
    config = f'''tailwind.config = {{
      theme: {{
        extend: {{
          colors: {{
            brand: {{
              50: '{colors.get("light", "#ecfdf5")}',
              100: '#d1fae5',
              200: '#a7f3d0',
              300: '#6ee7b7',
              400: '{colors.get("accent", "#34d399")}',
              500: '{primary}',
              600: '{colors.get("secondary", "#059669")}',
              700: '#047857',
              800: '#065f46',
              900: '#064e3b',
              950: '#022c22',
            }},
            dark: {{
              900: '{colors.get("dark", "#0a0a0a")}',
              800: '#171717',
              700: '#262626',
              600: '#404040',
            }}
          }},
          fontFamily: {{
            sans: ['{branding["typography"]["bodyFont"]}', 'system-ui', 'sans-serif'],
            display: ['{branding["typography"]["headingFont"]}', 'system-ui', 'sans-serif'],
          }},
        }},
      }},
    }}'''
    return config


def update_site_index(branding):
    """Update docs/index.html with current branding"""
    index_path = os.path.join(docs_dir, 'index.html')
    
    if not os.path.exists(index_path):
        print(f"Warning: {index_path} does not exist")
        return False
    
    with open(index_path, 'r', encoding='utf-8') as f:
        content = f.read()
    
    colors = branding['colors']
    primary = colors['primary']
    secondary = colors.get('secondary', '#059669')
    accent = colors.get('accent', '#34d399')
    dark = colors.get('dark', '#0a0a0a')
    light = colors.get('light', '#ecfdf5')
    
    # Update theme-color meta tag
    content = re.sub(
        r'<meta name="theme-color" content="[^"]*">',
        f'<meta name="theme-color" content="{primary}">',
        content
    )
    
    # Update Tailwind config colors
    # Brand 500 (primary)
    content = re.sub(
        r"500: '#[a-fA-F0-9]{6}'",
        f"500: '{primary}'",
        content
    )
    # Brand 600 (secondary)
    content = re.sub(
        r"600: '#[a-fA-F0-9]{6}'",
        f"600: '{secondary}'",
        content
    )
    # Brand 400 (accent)
    content = re.sub(
        r"400: '#[a-fA-F0-9]{6}'",
        f"400: '{accent}'",
        content
    )
    # Brand 50 (light)
    content = re.sub(
        r"50: '#[a-fA-F0-9]{6}'",
        f"50: '{light}'",
        content
    )
    
    # Update dark colors
    content = re.sub(
        r"900: '#0a0a0a'",
        f"900: '{dark}'",
        content
    )
    
    # Update scrollbar color
    content = re.sub(
        r"::-webkit-scrollbar-thumb \{ background: #[a-fA-F0-9]{6};",
        f"::-webkit-scrollbar-thumb {{ background: {primary};",
        content
    )
    
    # Update gradient-text
    content = re.sub(
        r"background: linear-gradient\(135deg, #[a-fA-F0-9]{6} 0%, #[a-fA-F0-9]{6} 50%, #[a-fA-F0-9]{6} 100%\);",
        f"background: linear-gradient(135deg, {primary} 0%, {accent} 50%, #6ee7b7 100%);",
        content
    )
    
    # Update font families
    heading_font = branding['typography']['headingFont']
    body_font = branding['typography']['bodyFont']
    
    content = re.sub(
        r"sans: \['[^']+', 'system-ui', 'sans-serif'\]",
        f"sans: ['{body_font}', 'system-ui', 'sans-serif']",
        content
    )
    content = re.sub(
        r"display: \['[^']+', 'system-ui', 'sans-serif'\]",
        f"display: ['{heading_font}', 'system-ui', 'sans-serif']",
        content
    )
    
    # Update Google Fonts link
    content = re.sub(
        r"href=\"https://fonts\.googleapis\.com/css2\?family=[^\"]+\"",
        f'href="https://fonts.googleapis.com/css2?family={body_font.replace(" ", "+")}:wght@300;400;500;600;700&family={heading_font.replace(" ", "+")}:wght@600;700;800&display=swap"',
        content
    )
    
    # Write back
    with open(index_path, 'w', encoding='utf-8') as f:
        f.write(content)
    
    return True


def update_site_config_js(branding):
    """Update the site-config.js file"""
    config_js_path = os.path.join(docs_dir, 'assets', 'js', 'site-config.js')
    
    os.makedirs(os.path.dirname(config_js_path), exist_ok=True)
    
    content = f'''// ===================================
// ForgeWeb Site Configuration
// Auto-generated from admin branding settings
// Last updated: {datetime.now().isoformat()}
// ===================================

const FORGEWEB_CONFIG = {{
  site: {{
    name: "{branding['brand']['name']}",
    tagline: "{branding['brand']['tagline']}",
  }},
  branding: {{
    colors: {{
      primary: "{branding['colors']['primary']}",
      secondary: "{branding['colors'].get('secondary', '#059669')}",
      accent: "{branding['colors'].get('accent', '#34d399')}",
      dark: "{branding['colors'].get('dark', '#0a0a0a')}",
      light: "{branding['colors'].get('light', '#ecfdf5')}"
    }}
  }},
  typography: {{
    headingFont: "{branding['typography']['headingFont']}",
    bodyFont: "{branding['typography']['bodyFont']}"
  }},
  assets: {{
    logo: "{branding['brand'].get('logo', 'assets/images/eileen-logo-badge.webp')}",
    logoPng: "{branding['brand'].get('logoPng', 'assets/images/eileen-logo-badge.png')}",
    favicon: "{branding['brand'].get('favicon', 'assets/images/favicon.png')}"
  }}
}};

// Export for use in other scripts
if (typeof module !== 'undefined' && module.exports) {{
  module.exports = FORGEWEB_CONFIG;
}}
'''
    
    with open(config_js_path, 'w', encoding='utf-8') as f:
        f.write(content)
    
    return True


def regenerate_site():
    """Main function to regenerate site with current branding"""
    print("🎨 ForgeWeb Site Generator")
    print("=" * 50)
    
    # Load branding
    print("\n📦 Loading branding configuration...")
    branding = load_branding()
    print(f"  ✓ Brand: {branding['brand']['name']}")
    print(f"  ✓ Primary color: {branding['colors']['primary']}")
    print(f"  ✓ Fonts: {branding['typography']['headingFont']} / {branding['typography']['bodyFont']}")
    
    # Update index.html
    print("\n📄 Updating docs/index.html...")
    if update_site_index(branding):
        print("  ✓ Site updated with branding")
    else:
        print("  ⚠️  Could not update site")
    
    # Update site-config.js
    print("\n📝 Updating site-config.js...")
    if update_site_config_js(branding):
        print("  ✓ Config JS updated")
    
    print("\n" + "=" * 50)
    print("✅ Site regenerated!")
    print("\nRefresh http://localhost:8000/ to see changes")


if __name__ == '__main__':
    regenerate_site()
