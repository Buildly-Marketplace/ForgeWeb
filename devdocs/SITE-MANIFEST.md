# ForgeWeb Site Manifest

ForgeWeb can export the static publish directory as
`forgeweb.site-manifest/v1` JSON for read-only site intelligence in
ForgeMarketing.

```bash
python3 admin/site_manifest.py \
  --website-root ../docs \
  --base-url https://example.com \
  --site-id configured-site-id \
  --output /private/path/site-manifest.json
```

Omit `--output` to print JSON to standard output. The exporter uses only Python's
standard library and makes no network requests. It reads HTML, `robots.txt`, and
`sitemap.xml` from the explicit website root.

The manifest contains public-page metadata, headings, links, structured-data
types, indexability, word counts, and dates found in HTML metadata. It does not
invent link status or dates and must not include credentials, private routes,
local source paths, draft content, or build secrets in hosted output.

Generating a manifest never authorizes ForgeMarketing to edit or publish
content. Publishing remains a separate versioned, approval-gated contract.
