#!/usr/bin/env python3
"""Which site(s) this ForgeWeb install manages, and where each one's files live.

Two layouts:

single site   ForgeWeb sits inside the site's repo (``site/ForgeWeb``). The site is the
              parent folder and admin state stays in ``admin/``. This is the default when
              there is no sites folder.

multi-site    Site checkouts live in ``ForgeWeb/sites/<checkout>/``. Every path (content,
              database, config, git commands) is resolved per site. Admin state for a site
              is kept in ``ForgeWeb/sites-data/<site id>/``. Both folders are gitignored.

In multi-site mode each folder in the sites folder is a site. A registry file can add names,
URLs and publish folders, and is the same list other tools can read (see devdocs/MULTI-SITE.md):

    sites:
      - id: example
        name: Example
        url: https://www.example.com/
        local: /path/to/ForgeWeb/sites/example-website   # or relative to the registry's parent folder
        publish_dir: docs                                # "." when the repo root is published
        forgeweb: ../..                                  # null = not managed with ForgeWeb

Settings (environment or ForgeWeb/.env):
    FORGEWEB_SITES_DIR    sites folder (default: ForgeWeb/sites)
    FORGEWEB_SITES_FILE   registry file, YAML or JSON (default: ForgeWeb/sites.yaml if present)
    FORGEWEB_DATA_DIR     per-site admin state (default: ForgeWeb/sites-data)

Command line:
    python3 admin/sites.py list
    python3 admin/sites.py import-state --site ID --from path/to/old/ForgeWeb [--replace]
"""

import argparse
import json
import os
import re
import shutil
import sqlite3
import sys

ADMIN_DIR = os.path.dirname(os.path.abspath(__file__))
FORGE_DIR = os.path.dirname(ADMIN_DIR)
SITE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
STATE_FILES = ("site-config.json", "branding-config.json", "store_items.json", "news_articles.json")
DB_NAME = "forgeweb.db"


class SiteError(Exception):
    """Raised when a site cannot be identified."""


class Site:
    """One website: its repo, its published folder and its admin state."""

    def __init__(self, id, name, repo_root, website_root, state_dir, url="", single=False):
        self.id = id
        self.name = name
        self.repo_root = repo_root
        self.website_root = website_root
        self.state_dir = state_dir
        self.url = url
        self.single = single
        self._db = None

    @property
    def db_path(self):
        return os.path.join(self.state_dir, DB_NAME)

    @property
    def db(self):
        """The site's database, opened on first use (None if it cannot be opened)."""
        if self._db is None:
            try:
                from database import ForgeWebDB
                self._db = ForgeWebDB(self.db_path)
            except Exception as e:
                print(f"⚠️  Database for site '{self.id}' unavailable: {e}")
        return self._db

    def env(self):
        """Settings from the site's own .env (multi-site only)."""
        path = os.path.join(self.state_dir, ".env")
        if self.single or not os.path.isfile(path):
            return {}
        return read_env(path)

    def close(self):
        if self._db is not None:
            self._db.close()
            self._db = None


def read_env(path):
    """KEY=value pairs from a .env file. Values are never put into os.environ."""
    values = {}
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip("'\"")
    return values


def load_registry(path):
    """Site entries from a YAML or JSON registry."""
    with open(path, "r", encoding="utf-8") as f:
        text = f.read()
    if path.endswith(".json"):
        data = json.loads(text)
    else:
        try:
            import yaml
        except ImportError:
            raise SiteError(f"PyYAML is needed to read {path} (pip install pyyaml), or use a .json registry")
        data = yaml.safe_load(text)
    entries = data.get("sites") if isinstance(data, dict) else data
    return [e for e in (entries or []) if isinstance(e, dict) and e.get("id")]


def is_forgeweb_install(path):
    """True for a folder that holds a copy of ForgeWeb."""
    return os.path.isfile(os.path.join(path, "admin", "file-api.py"))


def guess_publish_dir(repo_root):
    return "docs" if os.path.isdir(os.path.join(repo_root, "docs")) else "."


def _inside(path, folder):
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def _publish_root(repo_root, publish_dir):
    root = os.path.realpath(os.path.join(repo_root, publish_dir or "."))
    if not _inside(root, repo_root):
        raise SiteError(f"publish_dir {publish_dir!r} is outside {repo_root}")
    return root


class SiteManager:
    """Finds the managed sites. The folder and registry are re-read on every lookup,
    so a new checkout or a registry edit shows up without a restart."""

    def __init__(self, forge_dir=FORGE_DIR, environ=None):
        env = os.environ if environ is None else environ
        self.forge_dir = os.path.abspath(forge_dir)
        self.admin_dir = os.path.join(self.forge_dir, "admin")
        self.sites_dir = self._path(env.get("FORGEWEB_SITES_DIR"), "sites")
        self.data_dir = self._path(env.get("FORGEWEB_DATA_DIR"), "sites-data")
        self.registry_file = self._path(env.get("FORGEWEB_SITES_FILE"), "sites.yaml")
        self._registry_required = bool((env.get("FORGEWEB_SITES_FILE") or "").strip())
        self._website_root_env = (env.get("WEBSITE_ROOT") or "").strip()
        self._cache = {}
        self._registry, self._registry_stamp = [], None

    def _path(self, value, default):
        value = os.path.expanduser((value or "").strip() or default)
        return os.path.normpath(os.path.join(self.forge_dir, value))

    @property
    def multi(self):
        return os.path.isdir(self.sites_dir)

    # -- single-site layout -------------------------------------------------
    def _single_site(self):
        repo_root = os.path.dirname(self.forge_dir)
        # WEBSITE_ROOT=.. in ForgeWeb/.env manages content in the repo root;
        # GitHub Pages branch deploys otherwise expect it in docs/.
        website_root = (os.path.abspath(os.path.join(self.forge_dir, self._website_root_env))
                        if self._website_root_env else os.path.join(repo_root, "docs"))
        return Site("site", os.path.basename(repo_root), repo_root, website_root, self.admin_dir, single=True)

    # -- multi-site layout --------------------------------------------------
    def _multi_sites(self):
        folders = {}
        for name in sorted(os.listdir(self.sites_dir)):
            path = os.path.join(self.sites_dir, name)
            if not name.startswith(".") and os.path.isdir(path):
                folders[os.path.realpath(path)] = name

        sites, claimed = [], set()
        for entry in self._registry_entries():
            if not entry.get("local"):
                continue
            base = os.path.dirname(os.path.dirname(os.path.abspath(self.registry_file)))
            local = os.path.realpath(os.path.join(base, os.path.expanduser(str(entry["local"]))))
            if local not in folders:
                continue  # another install's site
            claimed.add(local)
            if "forgeweb" in entry and entry["forgeweb"] is None:
                continue  # explicitly not managed with ForgeWeb
            self._add(sites, str(entry["id"]), str(entry.get("name") or entry["id"]), local,
                      entry.get("publish_dir") or guess_publish_dir(local), entry.get("url") or "")
        for local, name in folders.items():
            if local not in claimed:
                self._add(sites, re.sub(r"[^A-Za-z0-9_-]+", "-", name).strip("-_"), name, local,
                          guess_publish_dir(local), "")
        return sites

    def _registry_entries(self):
        """Registry entries; [] when there is no registry.

        A registry that exists or is configured but cannot be read is an error. Falling back
        to folder names would give sites other ids, and so other (empty) saved state.
        """
        if not self._registry_required and not os.path.isfile(self.registry_file):
            return []
        try:
            stamp = os.stat(self.registry_file).st_mtime_ns
            if self._registry_stamp != stamp:
                self._registry, self._registry_stamp = load_registry(self.registry_file), stamp
            return self._registry
        except SiteError:
            raise
        except Exception as e:
            raise SiteError(f"Site registry {self.registry_file} could not be read: {e}")

    def _add(self, sites, site_id, name, repo_root, publish_dir, url):
        if not SITE_ID_RE.match(site_id):
            print(f"⚠️  Skipping site with invalid id {site_id!r}")
            return
        if any(s.id.lower() == site_id.lower() for s in sites):
            print(f"⚠️  Skipping second site with id {site_id!r} ({repo_root})")
            return
        try:
            website_root = _publish_root(repo_root, publish_dir)
        except SiteError as e:
            print(f"⚠️  Skipping site {site_id!r}: {e}")
            return
        sites.append(Site(site_id, name, repo_root, website_root,
                          os.path.join(self.data_dir, site_id), url=url))

    # -- public API ---------------------------------------------------------
    def all(self):
        found = self._multi_sites() if self.multi else [self._single_site()]
        current = {}
        for site in found:
            old = self._cache.get(site.id)
            same = old and (old.repo_root, old.website_root, old.state_dir) == (
                site.repo_root, site.website_root, site.state_dir)
            if same:
                old.name, old.url = site.name, site.url
                site = old  # keeps the open database
            elif old:
                old.close()
            current[site.id] = site
        for site_id, old in self._cache.items():
            if site_id not in current:
                old.close()
        self._cache = current
        return list(current.values())

    def get(self, site_id=None):
        """The site with this id. The id is optional when there is only one layout option."""
        sites = self.all()
        if not self.multi:
            return sites[0]
        if not site_id:
            raise SiteError("No site selected. Sites: " + ", ".join(s.id for s in sites))
        for site in sites:
            if site.id == site_id:
                return site
        raise SiteError(f"Unknown site '{site_id}'. Sites: " + ", ".join(s.id for s in sites))

    def prepare(self, site):
        """Create the site's state folder. Nothing is created in the site's repo."""
        if not site.single:
            os.makedirs(site.state_dir, exist_ok=True)
        return site


def load_env_file():
    """ForgeWeb/.env for command line use; real environment variables win."""
    env = dict(os.environ)
    path = os.path.join(FORGE_DIR, ".env")
    if os.path.isfile(path):
        for key, value in read_env(path).items():
            env.setdefault(key, value)
    return env


def site_from_args(argv=None):
    """Site for a helper script: ``--site ID`` or FORGEWEB_SITE. Exits with a message if unclear."""
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--site", default=None)
    args, _ = parser.parse_known_args(argv)
    env = load_env_file()
    manager = SiteManager(environ=env)
    try:
        return manager.prepare(manager.get(args.site or env.get("FORGEWEB_SITE")))
    except SiteError as e:
        sys.exit(f"{e}\nUse --site ID.")


def import_state(site, old_forgeweb, replace=False):
    """Copy a site's admin state from a ForgeWeb copy that was embedded in its repo.

    The old copy is only read. Existing files are kept unless ``replace`` is set.
    Returns the names copied.
    """
    old_admin = os.path.join(os.path.abspath(os.path.expanduser(old_forgeweb)), "admin")
    if not os.path.isdir(old_admin):
        raise SiteError(f"{old_forgeweb} is not a ForgeWeb folder")
    os.makedirs(site.state_dir, exist_ok=True)
    pairs = [(os.path.join(old_admin, name), name) for name in STATE_FILES + (DB_NAME,)]
    pairs.append((os.path.join(os.path.dirname(old_admin), ".env"), ".env"))
    copied = []
    for src, name in pairs:
        dest = os.path.join(site.state_dir, name)
        if not os.path.isfile(src) or (os.path.exists(dest) and not replace):
            continue
        if name == DB_NAME:
            site.close()
            if os.path.exists(dest):
                os.remove(dest)
            # backup() gives a consistent copy even if the old admin is running
            source, target = sqlite3.connect(src), sqlite3.connect(dest)
            try:
                source.backup(target)
            finally:
                source.close()
                target.close()
        else:
            shutil.copy2(src, dest)
        if name == ".env":
            os.chmod(dest, 0o600)
        copied.append(name)
    return copied


def main(argv=None):
    parser = argparse.ArgumentParser(description="Sites managed by this ForgeWeb install")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="list the sites")
    imp = sub.add_parser("import-state", help="copy admin state from an embedded ForgeWeb copy")
    imp.add_argument("--site", required=True)
    imp.add_argument("--from", dest="source", required=True)
    imp.add_argument("--replace", action="store_true", help="overwrite state this install already has")
    args = parser.parse_args(argv)
    manager = SiteManager(environ=load_env_file())
    try:
        if args.cmd == "list":
            for site in manager.all():
                print(f"{site.id:<20} {site.name:<28} {site.website_root}")
            return 0
        site = manager.get(args.site)
        copied = import_state(site, args.source, args.replace)
        print(f"{site.id}: " + (", ".join(copied) if copied else "nothing to copy"))
        return 0
    except SiteError as e:
        print(e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
