"""Opinionated Arch Linux installer, run from the live ISO.

Kept deliberately empty of imports: ``__main__`` checks the interpreter version
before it touches anything else in this package, and that check is worthless if
importing the package itself is what raises.
"""

__version__ = "0.1.0"
