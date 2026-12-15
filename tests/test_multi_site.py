"""Multi-site admin: site registry, per-site paths, and requests that stay on their own site."""

import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import HTTPServer
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADMIN = os.path.join(ROOT, "admin")
sys.path.insert(0, ADMIN)

import sites as fw_sites  # noqa: E402
from database import ForgeWebDB  # noqa: E402


def write(path, text=""):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def page(title):
    return f"<!DOCTYPE html><html><head><title>{title}</title></head><body></body></html>"


class Workspace(unittest.TestCase):
    """forge/sites/{alpha-web (docs/), beta-web (root)} plus a registry."""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.forge = os.path.join(self.tmp, "forge")
        self.alpha = os.path.join(self.forge, "sites", "alpha-web")
        self.beta = os.path.join(self.forge, "sites", "beta-web")
        write(os.path.join(self.alpha, "docs", "index.html"), page("Alpha home"))
        write(os.path.join(self.beta, "index.html"), page("Beta home"))
        self.registry = os.path.join(self.tmp, "lists", "fleet", "sites.json")
        self.entries = [
            {"id": "alpha", "name": "Alpha", "url": "https://alpha.example/", "local": self.alpha, "publish_dir": "docs"},
            {"id": "beta", "name": "Beta", "local": "../forge/sites/beta-web", "publish_dir": "."},
            {"id": "elsewhere", "name": "Other install", "local": os.path.join(self.tmp, "other")},
        ]
        self.save_registry()

    def save_registry(self):
        write(self.registry, json.dumps({"sites": self.entries}))
        os.utime(self.registry, ns=(0, self.__dict__.setdefault("_tick", 0)))
        self._tick += 10 ** 9

    def manager(self, **env):
        env.setdefault("FORGEWEB_SITES_FILE", self.registry)
        return fw_sites.SiteManager(self.forge, environ=env)


class RegistryTest(Workspace):
    def test_registry_names_and_paths(self):
        m = self.manager()
        self.assertTrue(m.multi)
        self.assertEqual([s.id for s in m.all()], ["alpha", "beta"])  # other installs' sites are left out
        a, b = m.get("alpha"), m.get("beta")
        self.assertEqual((a.repo_root, a.website_root), (self.alpha, os.path.join(self.alpha, "docs")))
        self.assertEqual((b.repo_root, b.website_root), (self.beta, self.beta))
        self.assertEqual(a.state_dir, os.path.join(self.forge, "sites-data", "alpha"))

    def test_unregistered_checkout_is_found(self):
        write(os.path.join(self.forge, "sites", "new.site", "docs", "index.html"))
        s = self.manager().get("new-site")
        self.assertTrue(s.website_root.endswith(os.path.join("new.site", "docs")))

    def test_registry_is_optional(self):
        m = self.manager(FORGEWEB_SITES_FILE="")
        self.assertEqual([s.id for s in m.all()], ["alpha-web", "beta-web"])

    def test_unreadable_registry_is_an_error_not_a_fallback(self):
        # Folder-name ids would point at different, empty saved state.
        missing = self.manager(FORGEWEB_SITES_FILE=os.path.join(self.tmp, "missing.json"))
        write(self.registry, "{broken")
        for m in (missing, self.manager()):
            with self.assertRaises(fw_sites.SiteError):
                m.all()

    def test_yaml_registry(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML not installed")
        path = os.path.join(self.tmp, "lists", "fleet", "sites.yaml")
        write(path, yaml.safe_dump({"sites": self.entries}))
        self.assertEqual([s.id for s in self.manager(FORGEWEB_SITES_FILE=path).all()], ["alpha", "beta"])

    def test_null_forgeweb_means_not_managed(self):
        self.entries[1]["forgeweb"] = None
        self.save_registry()
        self.assertEqual([s.id for s in self.manager().all()], ["alpha"])

    def test_two_sites_can_share_a_checkout(self):
        self.entries.append({"id": "alpha-shop", "local": self.alpha, "publish_dir": "docs/shop"})
        self.save_registry()
        m = self.manager()
        self.assertEqual(m.get("alpha-shop").website_root, os.path.join(self.alpha, "docs", "shop"))
        self.assertNotEqual(m.get("alpha-shop").state_dir, m.get("alpha").state_dir)

    def test_bad_entries_are_skipped(self):
        self.entries[0]["publish_dir"] = "../../.."
        self.entries[1]["id"] = "../beta"
        self.save_registry()
        self.assertEqual(self.manager().all(), [])

    def test_unknown_or_missing_site(self):
        for bad in (None, "", "nope", "../alpha"):
            with self.assertRaises(fw_sites.SiteError):
                self.manager().get(bad)

    def test_registry_edit_is_picked_up_and_database_stays_open(self):
        m = self.manager()
        site = m.prepare(m.get("alpha"))
        db = site.db
        self.entries[0]["name"] = "Alpha two"
        self.save_registry()
        self.assertEqual(m.get("alpha").name, "Alpha two")
        self.assertIs(m.get("alpha").db, db)

    def test_single_site_layout_unchanged(self):
        forge = os.path.join(self.tmp, "repo", "ForgeWeb")
        os.makedirs(forge)
        repo = os.path.dirname(forge)
        s = fw_sites.SiteManager(forge, environ={}).get()
        self.assertEqual((s.repo_root, s.website_root, s.state_dir),
                         (repo, os.path.join(repo, "docs"), os.path.join(forge, "admin")))
        s = fw_sites.SiteManager(forge, environ={"WEBSITE_ROOT": ".."}).get()
        self.assertEqual(s.website_root, repo)


class ImportStateTest(Workspace):
    def test_copies_once_and_leaves_the_old_copy_alone(self):
        old = os.path.join(self.alpha, "ForgeWeb")
        write(os.path.join(old, "admin", "site-config.json"), '{"site": {"name": "Old"}}')
        write(os.path.join(old, ".env"), "LOGO_PATH=logo.svg\n")
        db = ForgeWebDB(os.path.join(old, "admin", "forgeweb.db"))
        db.add_navigation_item("Home", "/")
        db.conn.execute("CREATE TABLE extra (x)")
        db.conn.commit()
        db.close()

        m = self.manager()
        site = m.get("alpha")
        self.assertEqual(sorted(fw_sites.import_state(site, old)), [".env", "forgeweb.db", "site-config.json"])
        self.assertEqual([n["title"] for n in site.db.get_navigation_items()], ["Home"])
        self.assertEqual(site.env(), {"LOGO_PATH": "logo.svg"})
        with sqlite3.connect(site.db_path) as conn:
            conn.execute("SELECT * FROM extra")  # tables ForgeWeb does not know are kept
        self.assertTrue(os.path.exists(os.path.join(old, "admin", "forgeweb.db")))

        site.db.add_navigation_item("New", "/new")
        self.assertEqual(fw_sites.import_state(site, old), [])  # never overwrites newer state
        self.assertEqual(len(site.db.get_navigation_items()), 2)
        site.close()


class ServerTest(Workspace):
    @classmethod
    def setUpClass(cls):
        try:
            spec = importlib.util.spec_from_file_location("forgeweb_file_api_ms", os.path.join(ADMIN, "file-api.py"))
            cls.api = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cls.api)
        except ImportError as e:
            raise unittest.SkipTest(f"admin dependencies missing: {e}")

    def setUp(self):
        super().setUp()
        class Handler(self.api.ForgeWebHandler):
            def log_message(self, *args):
                pass
        self.handler = self.api.ForgeWebHandler
        self.handler.sites = self.manager()
        self.handler.last_site_id = ""
        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=self._serve)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        patcher = mock.patch("builtins.print")
        patcher.start()
        self.addCleanup(patcher.stop)

    def _serve(self):
        self.server.serve_forever(poll_interval=0.01)
        for site in self.handler.sites._cache.values():  # sqlite: close on the thread that opened it
            site.close()

    def request(self, method, path, site=None, body=None):
        conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        headers = {"X-ForgeWeb-Site": site} if site else {}
        conn.request(method, path, json.dumps(body) if body is not None else None, headers)
        r = conn.getresponse()
        data = r.read().decode("utf-8")
        conn.close()
        return r.status, data

    def json(self, *args, **kw):
        status, data = self.request(*args, **kw)
        return status, json.loads(data)

    def test_picker_until_a_site_is_opened(self):
        status, html = self.request("GET", "/admin/")
        self.assertEqual(status, 200)
        self.assertIn("Choose a site", html)
        self.assertIn("/admin/?fw_site=beta", html)
        status, html = self.request("GET", "/admin/?fw_site=beta")
        self.assertIn('const FW_SITE = "beta"', html)
        self.assertIn('<option value="beta" selected>', html)
        self.assertIn("Beta home", self.request("GET", "/")[1])  # preview follows the opened site

    def test_unreadable_registry_is_reported(self):
        write(self.registry, "{broken")
        status, html = self.request("GET", "/admin/")
        self.assertEqual(status, 200)
        self.assertIn("could not be read", html)
        self.assertEqual(self.request("GET", "/api/sites")[0], 500)
        write(self.registry, '{"sites": []}')

    def test_every_admin_page_renders_for_a_site(self):
        for name in sorted(os.listdir(os.path.join(ADMIN, "templates"))):
            if name in ("base.html", "dashboard.html", "site-picker.html"):
                continue
            status, html = self.request("GET", f"/admin/{name}?fw_site=alpha")
            self.assertEqual(status, 200, name)
            self.assertIn('const FW_SITE = "alpha"', html, name)

    def test_writes_go_to_the_named_site_only(self):
        self.request("GET", "/admin/?fw_site=beta")  # another tab opened beta
        new = page("Edited")
        status, _ = self.json("POST", "/api/save-file", site="alpha", body={"path": "index.html", "content": new})
        self.assertEqual(status, 200)
        self.assertEqual(read(os.path.join(self.alpha, "docs", "index.html")), new)
        self.assertIn("Beta home", read(os.path.join(self.beta, "index.html")))

    def test_write_without_a_site_is_refused(self):
        self.request("GET", "/admin/?fw_site=beta")
        body = {"path": "index.html", "content": "x"}
        self.assertEqual(self.json("POST", "/api/save-file", body=body)[0], 400)
        self.assertEqual(self.json("POST", "/api/save-file", site="nope", body=body)[0], 404)
        self.assertIn("Beta home", read(os.path.join(self.beta, "index.html")))

    def test_config_database_and_branding_are_separate(self):
        self.json("POST", "/api/setup-site", site="alpha", body={"siteName": "Alpha Inc"})
        self.json("POST", "/api/navigation", site="alpha", body={"title": "Docs", "url": "/docs"})
        self.json("POST", "/api/branding", site="alpha", body={"colors": {"primary": "#123456"}})
        self.assertEqual(self.json("GET", "/api/site-config", site="alpha")[1]["config"]["site"]["name"], "Alpha Inc")
        self.assertEqual(self.json("GET", "/api/site-config", site="beta")[1]["config"], {})
        self.assertEqual(self.json("GET", "/api/navigation", site="beta")[1]["navigation"], [])
        self.assertEqual(self.json("GET", "/api/branding", site="alpha")[1]["colors"]["primary"], "#123456")
        self.assertNotEqual(self.json("GET", "/api/branding", site="beta")[1]["colors"]["primary"], "#123456")
        self.assertIn("#123456", read(os.path.join(self.alpha, "docs", "assets", "css", "custom.css")))
        self.assertFalse(os.path.exists(os.path.join(self.beta, "assets")))

    def test_browsing_creates_nothing_in_the_site_repo(self):
        before = sorted(os.walk(self.beta))
        for path in ("/admin/?fw_site=beta", "/admin/settings.html?fw_site=beta", "/"):
            self.request("GET", path)
        self.json("GET", "/api/list-html-files", site="beta")
        self.assertEqual(sorted(os.walk(self.beta)), before)

    def test_files_and_previews_stay_inside_the_site(self):
        write(os.path.join(self.beta, "ForgeWeb", "admin", "file-api.py"))
        write(os.path.join(self.beta, "ForgeWeb", "readme.html"), page("tool"))
        write(os.path.join(self.beta, ".env"), "SECRET=1")
        write(os.path.join(self.forge, "secret.html"), page("secret"))
        files = [f["filename"] for f in self.json("GET", "/api/list-html-files", site="beta")[1]["files"]]
        self.assertEqual(files, ["index.html"])
        self.request("GET", "/admin/?fw_site=beta")
        for path in ("/.env", "/ForgeWeb/readme.html", "/../../secret.html"):
            self.assertEqual(self.request("GET", path)[0], 404, path)
        self.assertEqual(self.json("GET", "/api/load-file?file=.env", site="beta")[0], 403)
        self.assertEqual(self.json("POST", "/api/save-file", site="beta",
                                   body={"path": ".git/config", "content": "x"})[0], 403)

    def test_admin_folder_secrets_are_not_served(self):
        for path in ("/admin/../.env", "/admin/css/../../.env", "/admin/forgeweb.db", "/admin/branding-config.json"):
            self.assertEqual(self.request("GET", path + "?fw_site=alpha")[0], 404, path)

    def test_git_runs_in_the_site_repo(self):
        for repo in (self.alpha, self.beta):
            subprocess.run(["git", "init", "-q", "-b", "main", repo], check=True)
            subprocess.run(["git", "-C", repo, "remote", "add", "origin", f"https://example.com/{os.path.basename(repo)}"],
                           check=True)
            subprocess.run(["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@example.com",
                            "commit", "-q", "--allow-empty", "-m", "init"], check=True)
        status, data = self.json("GET", "/api/github/status", site="beta")
        self.assertEqual((status, data["remote_url"]), (200, "https://example.com/beta-web"))

    def test_shared_settings_do_not_leak_into_a_site(self):
        os.makedirs(self.handler.sites.get("alpha").state_dir)
        write(os.path.join(self.handler.sites.get("alpha").state_dir, ".env"), "BRAND_PRIMARY_COLOR=#abcdef\n")
        with mock.patch.dict(os.environ, {"BRAND_PRIMARY_COLOR": "#000001"}):
            self.assertEqual(self.json("GET", "/api/branding", site="alpha")[1]["colors"]["primary"], "#abcdef")
            self.assertEqual(self.json("GET", "/api/branding", site="beta")[1]["colors"]["primary"], "#1b5fa3")


if __name__ == "__main__":
    unittest.main()
