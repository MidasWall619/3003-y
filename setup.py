"""Builds the optional C fast path for the BRR encoder (falls back to pure Python)."""
from setuptools import Extension, setup

setup(ext_modules=[Extension("smpak._brrenc", ["smpak/_brrenc.c"], optional=True)])
