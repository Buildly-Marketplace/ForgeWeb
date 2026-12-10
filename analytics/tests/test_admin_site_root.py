"""Admin site preview when WEBSITE_ROOT is the repo root (sites that publish from /).

Lives with the analytics tests because that is the suite CI runs.
"""

import importlib.util
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ADMIN = os.path.join(ROOT, "admin")


def load_file_api():
    sys.path.insert(0, ADMIN)
    spec = importlib.util.spec_from_file_location("forgeweb_file_api", os.path.join(ADMIN, "file-api.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["forgeweb_file_api"] = mod
    spec.loader.exec_module(mod)
    return mod


class SiteRootPreviewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.api = load_file_api()
        except ImportError as e:  # jinja2 etc. not installed
            raise unittest.SkipTest(f"admin dependencies missing: {e}")

    def setUp(self):
        # repo/            <- website root (publishes from /)
        #   index.html
        #   .git/config
        #   ForgeWeb/.env, ForgeWeb/admin/
        self.repo = tempfile.mkdtemp()
        for rel in ("index.html", "about/index.html", ".git/config", "ForgeWeb/.env", "ForgeWeb/admin/x.html"):
            path = os.path.join(self.repo, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write("<title>t</title>")
        self.h = self.api.ForgeWebHandler.__new__(self.api.ForgeWebHandler)
        self.h.admin_dir = os.path.join(self.repo, "ForgeWeb", "admin")
        self.h.website_root = self.repo

    def tearDown(self):
        shutil.rmtree(self.repo, ignore_errors=True)

    def private(self, rel):
        return self.h._is_private_site_path(os.path.join(self.repo, rel))

    def test_site_pages_are_public(self):
        self.assertFalse(self.private("index.html"))
        self.assertFalse(self.private("about/index.html"))

    def test_forgeweb_dotfiles_and_escapes_are_private(self):
        self.assertTrue(self.private("ForgeWeb/.env"))
        self.assertTrue(self.private("ForgeWeb/admin/x.html"))
        self.assertTrue(self.private(".git/config"))
        self.assertTrue(self.private("../outside.html"))

    def test_docs_root_layout_unaffected(self):
        # Default layout: website root is docs/, ForgeWeb sits beside it.
        docs = os.path.join(self.repo, "docs")
        os.makedirs(docs)
        self.h.website_root = docs
        self.assertFalse(self.h._is_private_site_path(os.path.join(docs, "index.html")))


if __name__ == "__main__":
    unittest.main()
