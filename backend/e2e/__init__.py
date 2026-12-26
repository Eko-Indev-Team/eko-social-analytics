"""Browser end-to-end (Playwright) test support for NADIA (Unit 7, P2-8). Test-only: never imported by ``app``.

The package is excluded from the production image (the Dockerfile copies only ``app``, ``migrations``, ``scripts`` and
``evaluation``; ``.dockerignore`` also lists ``backend/e2e/``). ``python -m e2e.serve`` refuses to start unless every
isolation check in :mod:`e2e.isolation` passes. See ``docs/E2E.md``.
"""
