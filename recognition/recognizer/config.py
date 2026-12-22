# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
import os
from dataclasses import dataclass, field


def _f(name: str, default: float) -> float:
    return float(os.getenv(name, default))


@dataclass
class Settings:
    supabase_url: str = field(default_factory=lambda: os.getenv("SUPABASE_URL", "").rstrip("/"))
    supabase_key: str = field(default_factory=lambda: os.getenv("SUPABASE_KEY", ""))
    allowed_origins: list[str] = field(
        default_factory=lambda: [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "").split(",") if o.strip()]
    )
    feedback_dir: str = field(default_factory=lambda: os.getenv("FEEDBACK_DIR", "./data/feedback"))
    catalog_ttl: float = field(default_factory=lambda: _f("CATALOG_TTL_SECONDS", 300))
    match_min_prob: float = field(default_factory=lambda: _f("MATCH_MIN_PROB", 0.50))
    match_min_margin: float = field(default_factory=lambda: _f("MATCH_MIN_MARGIN", 0.15))
    verify_min_sim: float = field(default_factory=lambda: _f("VERIFY_MIN_SIM", 0.65))  # some object in a condition photo must look at least this much like the gear (real photos of the right gear: 0.73 and up)
    verify_margin: float = field(default_factory=lambda: _f("VERIFY_MARGIN", 0.02))  # ... and not clearly more like some other gear
    unknown_max_prob: float = field(default_factory=lambda: _f("UNKNOWN_MAX_PROB", 0.25))
    detect_min_score: float = field(default_factory=lambda: _f("DETECT_MIN_SCORE", 0.35))
    max_objects: int = field(default_factory=lambda: int(os.getenv("MAX_OBJECTS", 12)))
    label_template: str = field(default_factory=lambda: os.getenv("LABEL_TEMPLATE", "{name}"))
    rate_limit_per_min: int = field(default_factory=lambda: int(os.getenv("RATE_LIMIT_PER_MIN", 20)))
    data_dir: str = field(default_factory=lambda: os.getenv("DATA_DIR", "./data"))
    provider: str = field(default_factory=lambda: os.getenv("PROVIDER", "embedding"))  # embedding | mirage
    enroll_requires_manager: bool = field(default_factory=lambda: os.getenv("ENROLL_REQUIRES_MANAGER", "1") != "0")
    max_video_bytes: int = 150 * 1024 * 1024
    max_image_bytes: int = 10 * 1024 * 1024
    max_image_side: int = 1600
