"""Test bootstrap.

With no IdP configured the API binds the mock seed principal (ASSESSMENT allows
mock auth), so the suite exercises endpoints without a live IdP. This makes that
explicit; the fail-closed test opts out with `monkeypatch.setenv("KG_DEV_AUTH","0")`.
"""

import os

os.environ.setdefault("KG_DEV_AUTH", "1")
