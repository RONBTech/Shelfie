# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
"""The inventory catalogue = the only vocabulary the AI may answer with."""
from __future__ import annotations

import json
import threading
import time
from urllib.parse import urljoin
from dataclasses import dataclass, asdict

import httpx

from .config import Settings


@dataclass(frozen=True)
class CatalogItem:
    id: str
    name: str
    category: str
    photo_url: str | None = None
    description: str = ""


class Catalog:
    """Cached list of registered equipment models. Re-fetched at most once per TTL, and a stale
    copy is kept if Supabase is briefly unreachable."""

    def __init__(self, settings: Settings, items: list[CatalogItem] | None = None):
        self.s = settings
        self._items: list[CatalogItem] = items or []
        self._fetched_at = time.monotonic() if items else 0.0
        self._static = items is not None
        self._lock = threading.Lock()

    def items(self) -> list[CatalogItem]:
        if self._static:
            return self._items
        with self._lock:
            if time.monotonic() - self._fetched_at > self.s.catalog_ttl or not self._items:
                try:
                    self._items = self._fetch()
                    self._fetched_at = time.monotonic()
                except Exception:
                    if not self._items:
                        raise
        return self._items

    def invalidate(self) -> None:
        self._fetched_at = 0.0

    def _fetch(self) -> list[CatalogItem]:
        if not self.s.supabase_url or not self.s.supabase_key:
            raise RuntimeError("SUPABASE_URL / SUPABASE_KEY are not configured")
        r = httpx.get(
            f"{self.s.supabase_url}/rest/v1/equipment",
            params={"select": "id,name,category,description,photo_url", "order": "name.asc"},
            headers={"apikey": self.s.supabase_key, "Authorization": f"Bearer {self.s.supabase_key}"},
            timeout=10,
        )
        r.raise_for_status()
        return [
            CatalogItem(
                id=row["id"],
                name=(row.get("name") or "").strip(),
                category=row.get("category") or "",
                # a photo saved as "/storage/..." lives on the same server as the catalogue
                photo_url=urljoin(f"{self.s.supabase_url}/", row["photo_url"]) if row.get("photo_url") else None,
                description=row.get("description") or "",
            )
            for row in r.json()
            if (row.get("name") or "").strip()
        ]


def load_catalog_file(path: str) -> list[CatalogItem]:
    """For the PoC: a JSON list like the Supabase rows, so tests can run without a network."""
    with open(path) as fh:
        return [
            CatalogItem(id=str(r.get("id") or r["name"]), name=r["name"], category=r.get("category", ""), photo_url=r.get("photo_url"), description=r.get("description", ""))
            for r in json.load(fh)
        ]


def build_labels(items: list[CatalogItem], template: str) -> dict[str, CatalogItem]:
    """label text shown to the model -> catalogue row. Labels must be unique, so identical names get
    a numbered suffix (the suffix is stripped again by mapping back through this dict)."""
    labels: dict[str, CatalogItem] = {}
    for item in items:
        base = template.format(name=item.name, category=item.category, description=item.description).strip()
        label, n = base, 2
        while label in labels:
            label, n = f"{base} ({n})", n + 1
        labels[label] = item
    return labels


def to_public(item: CatalogItem) -> dict:
    return asdict(item)
