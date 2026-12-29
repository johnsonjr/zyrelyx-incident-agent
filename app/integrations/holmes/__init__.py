"""Verified Holmes: HolmesGPT proposes findings, this app's verifier decides.

HolmesGPT is a third-party agent and an optional dependency. Only live.py imports
it, and only scripts/run_holmes_verified.py --live imports live.py. Everything
else here works on saved answers. See docs/HOLMES.md.
"""
