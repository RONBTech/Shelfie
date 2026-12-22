# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
"""Reference-image fingerprints (embeddings) per catalogue item, kept in a small SQLite file."""
from __future__ import annotations

import re
import sqlite3
import threading
import time
from pathlib import Path

import numpy as np

SCENE = "__scene__"  # not an item: things seen around gear while it was filmed (furniture, bags, floor), so they are not taken for gear


class ReferenceStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._c = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._c.execute("PRAGMA journal_mode=WAL")
        self._c.execute(
            "CREATE TABLE IF NOT EXISTS refs (id INTEGER PRIMARY KEY AUTOINCREMENT, equipment_id TEXT NOT NULL, source TEXT NOT NULL,"
            " key TEXT, vec BLOB NOT NULL, created_at REAL NOT NULL)"
        )
        self._c.execute("CREATE INDEX IF NOT EXISTS idx_refs_eq ON refs(equipment_id)")
        self._c.execute("CREATE TABLE IF NOT EXISTS groups (equipment_id TEXT PRIMARY KEY, group_id TEXT NOT NULL)")
        self._c.execute("CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
        self._lock = threading.Lock()
        self._cache: dict[str, np.ndarray] = {}  # vectors by item, so a scan doesn't re-read every view from disk

    def use_model(self, model: str) -> bool:
        """Fingerprints from different models can't be compared. When the model changes, keep a copy of the old file
        and start with no fingerprints (catalogue photos and saved enrolment frames are read again automatically).
        Returns True when that happened."""
        with self._lock:
            row = self._c.execute("SELECT v FROM meta WHERE k='model'").fetchone()
            has_refs = self._c.execute("SELECT 1 FROM refs LIMIT 1").fetchone() is not None
            before = row[0] if row else "facebook/dinov2-small"  # files from before this check were made with small
            if has_refs and before + "#cls" == model:
                # Same model, but now only the global token is kept. That is the first half of each old fingerprint
                # (global token + patch mean, normalised together), so it can be converted without filming anything again.
                dim = self._c.execute("SELECT length(vec) / 4 FROM refs LIMIT 1").fetchone()[0] // 2
                for rid, blob in self._c.execute("SELECT id, vec FROM refs").fetchall():
                    v = np.frombuffer(blob, dtype=np.float32)[:dim]
                    self._c.execute("UPDATE refs SET vec=? WHERE id=?", ((v / np.linalg.norm(v)).astype(np.float32).tobytes(), rid))
                self._c.execute("INSERT OR REPLACE INTO meta (k, v) VALUES ('model', ?)", (model,))
                return False
            changed = has_refs and before != model
            if changed:
                import shutil

                self._c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                shutil.copy2(self.path, self.path.with_name(f"{self.path.stem}.{before.split('/')[-1]}.bak"))
                self._c.execute("DELETE FROM refs")
                self._cache.clear()
            self._c.execute("INSERT OR REPLACE INTO meta (k, v) VALUES ('model', ?)", (model,))
            return changed

    def add(self, equipment_id: str, source: str, vec: np.ndarray, key: str | None = None) -> None:
        with self._lock:
            self._cache.pop(equipment_id, None)
            self._c.execute(
                "INSERT INTO refs (equipment_id, source, key, vec, created_at) VALUES (?,?,?,?,?)",
                (equipment_id, source, key, np.asarray(vec, dtype=np.float32).tobytes(), time.time()),
            )

    def clear(self, equipment_id: str, source: str | None = None) -> int:
        with self._lock:
            self._cache.pop(equipment_id, None)
            cur = self._c.execute(
                "DELETE FROM refs WHERE equipment_id=?" + (" AND source=?" if source else ""),
                (equipment_id, source) if source else (equipment_id,),
            )
            return cur.rowcount

    def vectors(self, equipment_ids: list[str]) -> dict[str, np.ndarray]:
        if not equipment_ids:
            return {}
        with self._lock:
            for eid in equipment_ids:
                if eid not in self._cache:
                    rows = self._c.execute("SELECT vec FROM refs WHERE equipment_id=?", (eid,)).fetchall()
                    if rows:
                        self._cache[eid] = np.stack([np.frombuffer(r[0], dtype=np.float32) for r in rows])
            return {eid: self._cache[eid] for eid in equipment_ids if eid in self._cache}

    def counts(self) -> dict[str, dict[str, int]]:
        with self._lock:
            rows = self._c.execute("SELECT equipment_id, source, COUNT(*) FROM refs GROUP BY equipment_id, source").fetchall()
        out: dict[str, dict[str, int]] = {}
        for eid, src, n in rows:
            if eid != SCENE:
                out.setdefault(eid, {})[src] = n
        return out

    def has_key(self, equipment_id: str, source: str, key: str) -> bool:
        with self._lock:
            return self._c.execute("SELECT 1 FROM refs WHERE equipment_id=? AND source=? AND key=?", (equipment_id, source, key)).fetchone() is not None

    # --- the enrolment frames themselves, so a new model or method never needs the gear filmed again ---
    def _frames_dir(self, equipment_id: str) -> Path | None:
        ok = re.fullmatch(r"[A-Za-z0-9_-]{1,80}", equipment_id)
        return self.path.parent / "frames" / equipment_id if ok else None

    def save_frames(self, equipment_id: str, images: list, replace: bool = True) -> None:
        d = self._frames_dir(equipment_id)
        if d is None:
            return
        if replace:
            self.delete_frames(equipment_id)
        d.mkdir(parents=True, exist_ok=True)
        start = len(list(d.glob("*.jpg")))
        for i, im in enumerate(images):
            im.convert("RGB").save(d / f"{start + i:03d}.jpg", quality=90)

    def frame_paths(self, equipment_id: str) -> list[Path]:
        d = self._frames_dir(equipment_id)
        return sorted(d.glob("*.jpg")) if d and d.is_dir() else []

    def delete_frames(self, equipment_id: str) -> None:
        for p in self.frame_paths(equipment_id):
            p.unlink(missing_ok=True)

    # --- interchangeable gear: items in one group are the same thing as far as taking is concerned ---
    def groups(self) -> dict[str, str]:
        with self._lock:
            return dict(self._c.execute("SELECT equipment_id, group_id FROM groups").fetchall())

    def set_group(self, equipment_id: str, members: list[str]) -> None:
        """Make `equipment_id` and `members` one group (merging any groups they were already in)."""
        import uuid

        ids = {equipment_id, *members}
        with self._lock:
            old = {r[0] for r in self._c.execute(f"SELECT group_id FROM groups WHERE equipment_id IN ({','.join('?' * len(ids))})", list(ids))}
            if old:  # pull in everyone already grouped with any of these
                ids |= {r[0] for r in self._c.execute(f"SELECT equipment_id FROM groups WHERE group_id IN ({','.join('?' * len(old))})", list(old))}
            gid = uuid.uuid4().hex
            self._c.executemany("INSERT OR REPLACE INTO groups VALUES (?,?)", [(i, gid) for i in ids])

    def leave_group(self, equipment_id: str) -> None:
        with self._lock:
            self._c.execute("DELETE FROM groups WHERE equipment_id=?", (equipment_id,))
            # a group of one is no group
            self._c.execute("DELETE FROM groups WHERE group_id IN (SELECT group_id FROM groups GROUP BY group_id HAVING COUNT(*)<2)")
