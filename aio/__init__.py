"""Front door for the applied-ai-orchestrator scripts.

The scripts under ``scripts/`` are deliberately untouched: ``aio`` locates them and
runs them as subprocesses with a single source of configuration injected into the
environment. That keeps the old entry points (``python scripts/install.py``,
``scripts/oracle.sh``) working exactly as before.
"""

__version__ = "1.1.0"
