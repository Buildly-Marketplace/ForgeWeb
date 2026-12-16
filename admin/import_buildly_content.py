#!/usr/bin/env python3
"""
Import all Buildly website content into ForgeWeb database.

Scans all HTML pages and articles from the buildly-website root and registers
them in the ForgeWeb SQLite database so they're manageable via the admin UI.

Run from the ForgeWeb/admin directory:
    cd ForgeWeb/admin && python import_buildly_content.py [--site ID]
"""

import os
import re
import sys
import sqlite3
import json
from pathlib import Path
from datetime import datetime

from sites import site_from_args

# The site being imported: its published folder and its admin database
ADMIN_DIR = os.path.dirname(os.path.abspath(__file__))
FORGWEB_DIR = os.path.dirname(ADMIN_DIR)
SITE = site_from_args()
REPO_ROOT = SITE.repo_root
WEBSITE_ROOT = SITE.website_root
DB_PATH = SITE.db_path

# Pages to skip (not real content pages)
SKIP_PAGES = {
    'example-new-page.html',
}

# Page descriptions / friendly titles for known pages
PAGE_META = {
    'index.html':               ('Home', 'main'),
    'labs.html':                ('Buildly Labs', 'product'),
    'pricing.html':             ('Pricing', 'main'),
    'use-cases.html':           ('Use Cases', 'main'),
    'ecosystem.html':           ('Ecosystem Map', 'main'),
    'firstcityfoundry.html':    ('FirstCityFoundry — Media & Podcasts', 'community'),
    'startupgrind.html':        ('StartupGrind PDX — Community', 'community'),
    'developer.html':           ('For Developers', 'main'),
    'product-manager.html':     ('For Product Managers', 'main'),
    'rad-core.html':            ('RAD Core', 'product'),
    'rad-process.html':         ('RAD Process', 'product'),
    'cloud-native-hosting.html': ('Cloud Native Hosting', 'product'),
    'training.html':            ('Training', 'product'),
    'team.html':                ('Team', 'about'),
    'brand-guidelines.html':    ('Brand Guidelines', 'about'),
    'articles.html':            ('Articles', 'main'),
    'vlog.html':                ('Video Blog', 'main'),
    'demo.html':                ('Demo', 'main'),
    'admin.html':               ('Admin Info', 'internal'),
    'privacy.html':             ('Privacy Policy', 'legal'),
    'terms.html':               ('Terms of Service', 'legal'),
    'unsubscribe.html':         ('Unsubscribe', 'legal'),
    'migrating-legacy-systems.html': ('Migrating Legacy Systems', 'main'),
}


def extract_html_meta(file_path):
    """Extract title, description, and keywords from an HTML file."""
    title = None
    description = None
    excerpt = None
    try:
        with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
            content = f.read(4000)  # Read first 4KB for meta tags

        title_match = re.search(r'<title[^>]*>([^<]+)</title>', content, re.IGNORECASE)
        if title_match:
            raw = title_match.group(1).strip()
            # Strip " - Buildly" or " | Buildly" suffixes
            title = re.sub(r'\s*[-|]\s*Buildly.*$', '', raw).strip()

        desc_match = re.search(
            r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)',
            content, re.IGNORECASE
        )
        if not desc_match:
            desc_match = re.search(
                r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+name=["\']description["\']',
                content, re.IGNORECASE
            )
        if desc_match:
            description = desc_match.group(1).strip()[:300]

        # Try to get first paragraph as excerpt
        para_match = re.search(r'<p[^>]*>([^<]{40,400})', content, re.IGNORECASE)
        if para_match:
            excerpt = para_match.group(1).strip()[:250]

    except Exception as e:
        print(f"  Warning: could not parse {file_path}: {e}")

    return title, description, excerpt


def get_or_create_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def import_site_config(conn):
    """Insert Buildly site configuration."""
    configs = {
        'site_name': 'Buildly',
        'site_url': 'https://www.buildly.io',
        'site_description': 'A collaborative AI-native software ecosystem for independent builders, startups, and product teams.',
        'site_author': 'Greg Lind',
        'github_username': 'buildly-release-management',
        'github_repo': 'buildly-website',
        'site': json.dumps({
            'name': 'Buildly',
            'url': 'https://www.buildly.io',
            'description': 'A collaborative AI-native software ecosystem for independent builders, startups, and product teams.',
            'author': 'Greg Lind',
            'generator': 'ForgeWeb + Buildly',
        }),
        'branding': json.dumps({
            'primaryColor': '#1b5fa3',
            'secondaryColor': '#144a84',
            'accentColor': '#f9943b',
            'darkColor': '#1F2937',
            'lightColor': '#F3F4F6',
            'font': 'Inter',
            'logoPath': 'media/buildly-logo.svg',
        }),
        'github': json.dumps({
            'username': 'buildly-release-management',
            'repo': 'buildly-website',
            'pages_enabled': True,
        }),
    }

    cursor = conn.cursor()
    for key, value in configs.items():
        cursor.execute('''
            INSERT INTO site_config (key, value, updated_at)
            VALUES (?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = CURRENT_TIMESTAMP
        ''', (key, value))
    conn.commit()
    print(f"✓ Site configuration imported ({len(configs)} keys)")


def import_branding(conn):
    """Insert Buildly branding into the branding table."""
    cursor = conn.cursor()
    cursor.execute('DELETE FROM branding')
    cursor.execute('''
        INSERT INTO branding
            (primary_color, secondary_color, accent_color, dark_color, light_color,
             font_family, logo_path, favicon_path, custom_css)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (
        '#1b5fa3', '#144a84', '#f9943b', '#1F2937', '#F3F4F6',
        'Inter', 'media/buildly-logo.svg', 'media/buildly-logo.svg',
        ''
    ))
    conn.commit()
    print("✓ Branding configuration imported")


def import_pages(conn):
    """Scan root HTML files and insert into pages table."""
    cursor = conn.cursor()
    imported = 0
    skipped = 0

    for html_file in sorted(Path(WEBSITE_ROOT).glob('*.html')):
        filename = html_file.name

        if filename in SKIP_PAGES:
            skipped += 1
            continue

        # Skip hidden/dotfiles
        if filename.startswith('.'):
            continue

        slug = filename.replace('.html', '')
        file_path = filename  # relative to website root

        # Get friendly title
        meta_title, description, excerpt = extract_html_meta(str(html_file))
        if filename in PAGE_META:
            friendly_title = PAGE_META[filename][0]
        elif meta_title:
            friendly_title = meta_title
        else:
            friendly_title = slug.replace('-', ' ').title()

        template = PAGE_META.get(filename, (None, 'main'))[1] if filename in PAGE_META else 'main'

        cursor.execute('''
            INSERT INTO pages (title, slug, file_path, template, status, updated_at, published_at)
            VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
            ON CONFLICT(slug) DO UPDATE SET
                title = excluded.title,
                file_path = excluded.file_path,
                template = excluded.template,
                status = excluded.status,
                updated_at = CURRENT_TIMESTAMP
        ''', (friendly_title, slug, file_path, template, 'published'))
        imported += 1

    conn.commit()
    print(f"✓ Pages imported: {imported} (skipped {skipped})")
    return imported


def import_articles(conn):
    """Scan articles/ directory and insert into articles table."""
    cursor = conn.cursor()
    articles_dir = Path(WEBSITE_ROOT) / 'articles'

    if not articles_dir.exists():
        print("⚠️  articles/ directory not found, skipping")
        return 0

    imported = 0
    for html_file in sorted(articles_dir.glob('*.html')):
        filename = html_file.name
        if filename.startswith('.'):
            continue

        slug = filename.replace('.html', '')
        file_path = f'articles/{filename}'

        meta_title, description, excerpt = extract_html_meta(str(html_file))
        title = meta_title or slug.replace('-', ' ').title()

        # Infer category from slug keywords
        category = 'General'
        slug_lower = slug.lower()
        if any(k in slug_lower for k in ('ai-', '-ai', 'artificial', 'machine')):
            category = 'AI & Technology'
        elif any(k in slug_lower for k in ('startup', 'growth', 'founder', 'saas')):
            category = 'Startups'
        elif any(k in slug_lower for k in ('agile', 'devops', 'development', 'software')):
            category = 'Development'
        elif any(k in slug_lower for k in ('product', 'management', 'planning', 'release')):
            category = 'Product Management'
        elif any(k in slug_lower for k in ('marketing', 'content', 'digital', 'social')):
            category = 'Marketing'
        elif any(k in slug_lower for k in ('microservice', 'docker', 'container', 'cloud', 'database')):
            category = 'Infrastructure'
        elif any(k in slug_lower for k in ('ethical', 'future', 'community')):
            category = 'Thought Leadership'

        cursor.execute('''
            INSERT INTO articles
                (title, slug, file_path, category, tags, excerpt, author, status, updated_at, published_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
            ON CONFLICT(slug) DO UPDATE SET
                title = excluded.title,
                file_path = excluded.file_path,
                category = excluded.category,
                excerpt = excluded.excerpt,
                author = excluded.author,
                status = excluded.status,
                updated_at = CURRENT_TIMESTAMP
        ''', (title, slug, file_path, category, '', excerpt or description or '', 'Buildly Team', 'published'))
        imported += 1

    conn.commit()
    print(f"✓ Articles imported: {imported}")
    return imported


def import_navigation(conn):
    """Insert the Buildly main navigation structure."""
    cursor = conn.cursor()

    # Clear existing nav
    cursor.execute('DELETE FROM navigation')

    nav_items = [
        # (title, url, position, parent_id, is_active, open_new_tab, css_class)
        ('Home',          '/',                        0,  None, 1, 0, ''),
        ('Ecosystem',     '/ecosystem.html',          1,  None, 1, 0, ''),
        ('Labs',          'https://labs.buildly.io',  2,  None, 1, 1, ''),
        ('RAD Core',      '/rad-core.html',           3,  None, 1, 0, ''),
        ('Use Cases',     '/use-cases.html',          4,  None, 1, 0, ''),
        ('Pricing',       '/pricing.html',            5,  None, 1, 0, ''),
        ('Articles',      '/articles.html',           6,  None, 1, 0, ''),
        ('Team',          '/team.html',               7,  None, 1, 0, ''),
        ('Try for Free',  'https://labs.buildly.io',  8,  None, 1, 1, 'cta-button'),
    ]

    for item in nav_items:
        cursor.execute('''
            INSERT INTO navigation (title, url, position, parent_id, is_active, open_new_tab, css_class)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', item)

    conn.commit()
    print(f"✓ Navigation imported: {len(nav_items)} items")


def import_social_media(conn):
    """Insert Buildly social media accounts."""
    cursor = conn.cursor()
    cursor.execute('DELETE FROM social_media')

    accounts = [
        ('twitter',  '@buildlyio',   'https://twitter.com/buildlyio',              1),
        ('linkedin', 'buildly',       'https://linkedin.com/company/buildly',       1),
        ('github',   'buildly-io',    'https://github.com/buildly-io',              1),
        ('youtube',  'buildly',       'https://youtube.com/@buildly',               1),
    ]
    for platform, handle, url, enabled in accounts:
        cursor.execute('''
            INSERT INTO social_media (platform, handle, url, enabled)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(platform) DO UPDATE SET handle = excluded.handle, url = excluded.url
        ''', (platform, handle, url, enabled))

    conn.commit()
    print(f"✓ Social media accounts imported: {len(accounts)}")


def main():
    print(f"\nBuildly Content Import → ForgeWeb Database")
    print(f"Website root : {WEBSITE_ROOT}")
    print(f"Database     : {DB_PATH}\n")

    # Initialize DB (creates tables if needed)
    sys.path.insert(0, ADMIN_DIR)
    try:
        from database import ForgeWebDB
        db = ForgeWebDB(DB_PATH)
        conn = db.conn
    except Exception as e:
        print(f"⚠️  ForgeWebDB init failed ({e}), connecting directly")
        conn = get_or_create_connection()

    import_site_config(conn)
    import_branding(conn)
    import_pages(conn)
    import_articles(conn)
    import_navigation(conn)
    import_social_media(conn)

    # Summary
    cursor = conn.cursor()
    cursor.execute('SELECT COUNT(*) FROM pages')
    page_count = cursor.fetchone()[0]
    cursor.execute('SELECT COUNT(*) FROM articles')
    article_count = cursor.fetchone()[0]

    print(f"\n✅ Import complete!")
    print(f"   Pages   : {page_count}")
    print(f"   Articles: {article_count}")
    print(f"\nStart the ForgeWeb admin server:")
    print(f"   cd {FORGWEB_DIR}/admin && python file-api.py")
    print(f"   → http://localhost:8000/admin/\n")


if __name__ == '__main__':
    main()
