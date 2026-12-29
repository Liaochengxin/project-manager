#!/usr/bin/env python3
"""Thin wrapper delegating to the self-contained skill script."""

from pathlib import Path
import runpy

if __name__ == "__main__":
    script = Path(__file__).resolve().parent / "skills" / "project-manager" / "scripts" / "pm.py"
    runpy.run_path(str(script), run_name="__main__")
