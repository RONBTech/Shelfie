# Copyright (c) 2026 Shrijan Pandey, RONB Tech. MIT License, see LICENSE.
"""RONB equipment recognition: a vision provider + the inventory catalogue = confirmable suggestions.

The AI only ever *suggests* rows that already exist in the catalogue. It never creates products
and never performs a checkout; the website's existing Take flow does that after the user confirms.
"""

try:  # iPhone photos (HEIC/HEIF) open like any other image once this is registered
    from pillow_heif import register_heif_opener

    register_heif_opener()
except ImportError:
    pass
