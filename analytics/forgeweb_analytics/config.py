"""Collector configuration.

A JSON file (default `analytics.json`, or the path in FW_ANALYTICS_CONFIG):

    {
      "storage": "jsonl:./analytics-data",
      "stats_token": "<long random string>",
      "sites": {
        "buildly": {"origins": ["https://www.buildly.io", "https://buildly.io"]},
        "demo":    {"origins": ["*"]}
      },
      "stats_cors_origins": ["http://localhost:8000"],
      "trust_proxy": false
    }

Environment variables override the file: FW_ANALYTICS_STORAGE, FW_ANALYTICS_TOKEN,
FW_ANALYTICS_SITES (JSON, same shape as "sites").
"""

import json
import os
from dataclasses import dataclass, field


@dataclass
class Config:
    storage: str = "jsonl:analytics-data"
    stats_token: str = ""
    sites: dict = field(default_factory=dict)
    stats_cors_origins: list = field(default_factory=list)
    trust_proxy: bool = False

    @property
    def all_origins(self):
        out = set()
        for spec in self.sites.values():
            out.update((spec or {}).get("origins", []))
        return out


def _normalize_sites(sites):
    """Accept {"id": {"origins": [...]}} or [{"id": ..., "origins": [...]}]."""
    if isinstance(sites, list):
        sites = {s["id"]: {"origins": s.get("origins", [])} for s in sites if isinstance(s, dict) and s.get("id")}
    if not isinstance(sites, dict):
        return {}
    out = {}
    for sid, spec in sites.items():
        if isinstance(spec, list):
            spec = {"origins": spec}
        spec = dict(spec or {})
        spec["origins"] = [o.rstrip("/") for o in spec.get("origins", []) if isinstance(o, str)]
        out[str(sid)] = spec
    return out


def load_config(path=None):
    path = path or os.environ.get("FW_ANALYTICS_CONFIG") or "analytics.json"
    data = {}
    if path and os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        base = os.path.dirname(os.path.abspath(path))
        storage = data.get("storage", "")
        # Resolve a relative JSON store path against the config file's folder.
        for prefix in ("jsonl:", "json:"):
            if storage.startswith(prefix) and not os.path.isabs(storage[len(prefix):]):
                data["storage"] = prefix + os.path.join(base, storage[len(prefix):])
    cfg = Config(
        storage=data.get("storage") or Config.storage,
        stats_token=data.get("stats_token", ""),
        sites=_normalize_sites(data.get("sites", {})),
        stats_cors_origins=list(data.get("stats_cors_origins", [])),
        trust_proxy=bool(data.get("trust_proxy", False)),
    )
    if os.environ.get("FW_ANALYTICS_STORAGE"):
        cfg.storage = os.environ["FW_ANALYTICS_STORAGE"]
    if os.environ.get("FW_ANALYTICS_TOKEN"):
        cfg.stats_token = os.environ["FW_ANALYTICS_TOKEN"]
    if os.environ.get("FW_ANALYTICS_SITES"):
        cfg.sites = _normalize_sites(json.loads(os.environ["FW_ANALYTICS_SITES"]))
    return cfg
