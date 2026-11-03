# Shim de compatibilitat — el codi real és a cli.py.
# Els .bat existents criden `python subir_facturas.py` i seguiran funcionant.
from cli import main  # noqa: F401

if __name__ == "__main__":
    import sys
    raise SystemExit(main())
