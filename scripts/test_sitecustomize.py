"""Installed as sitecustomize only in the disposable validation image."""
try:
    from scripts.database_isolation import install
    install()
except Exception:
    # sitecustomize exceptions normally allow Python to continue: fail closed.
    import os
    import sys
    sys.stderr.write("Isolated test startup rejected; no database connection allowed.\n")
    os._exit(78)
