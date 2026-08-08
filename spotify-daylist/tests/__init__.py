"""Test package.

The code under test logs warnings and errors on purpose -- that is most of what
"handle it gracefully" means here -- so quiet it during tests and let failures
speak instead.
"""

from __future__ import annotations

import logging

logging.disable(logging.CRITICAL)
