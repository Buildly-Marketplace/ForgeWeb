import json
from pathlib import Path
import tempfile
import unittest

from admin.site_manifest import CONTRACT_VERSION, export_site_manifest


class SiteManifestTests(unittest.TestCase):
    def test_exports_static_html_without_network_requests(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "articles").mkdir()
            (root / "robots.txt").write_text("User-agent: *\nAllow: /\n", encoding="utf-8")
            (root / "sitemap.xml").write_text("<urlset/>", encoding="utf-8")
            (root / "index.html").write_text(
                """<!doctype html><html><head>
                <title>Home</title><meta name="description" content="Home page">
                <link rel="canonical" href="https://example.test/">
                </head><body><h1>Home</h1><a href="/articles/post">Read post</a></body></html>""",
                encoding="utf-8",
            )
            (root / "articles" / "post.html").write_text(
                """<!doctype html><html><head><title>Post</title>
                <script type="application/ld+json">{"@type":"BlogPosting"}</script>
                <meta property="article:modified_time" content="2026-08-01T00:00:00Z">
                </head><body><h1>Post</h1><p>Useful article words.</p></body></html>""",
                encoding="utf-8",
            )

            manifest = export_site_manifest(
                website_root=root,
                base_url="https://example.test",
                site_id="example",
            )

            self.assertEqual(manifest["contract_version"], CONTRACT_VERSION)
            self.assertTrue(manifest["robots_txt_present"])
            self.assertEqual(len(manifest["sitemap_urls"]), 1)
            self.assertEqual(len(manifest["pages"]), 2)
            article = next(page for page in manifest["pages"] if page["kind"] == "article")
            self.assertEqual(article["structured_data_types"], ["BlogPosting"])
            self.assertEqual(article["updated_at"], "2026-08-01T00:00:00Z")
            home = next(page for page in manifest["pages"] if page["kind"] == "home")
            self.assertTrue(home["links"][0]["internal"])
            json.dumps(manifest)

    def test_rejects_missing_root_and_invalid_base_url(self):
        with self.assertRaises(ValueError):
            export_site_manifest(
                website_root="/definitely/missing",
                base_url="https://example.test",
                site_id="example",
            )
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                export_site_manifest(
                    website_root=directory,
                    base_url="not-a-url",
                    site_id="example",
                )


if __name__ == "__main__":
    unittest.main()
