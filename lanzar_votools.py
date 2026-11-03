"""Punto de entrada para PyInstaller (VOTools.exe). En desarrollo se usa
``python -m vo_tools``."""

from vo_tools.app import main

raise SystemExit(main())
