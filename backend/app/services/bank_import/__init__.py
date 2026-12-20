"""Question-bank PDF / Excel import service package.

Public API for the upload route.  Parsing internals (``parsers``), the
restricted subprocess entry point (``worker``) and the PDF extractor stay in
this package so all file-import code has one ownership boundary.
"""

from app.services.bank_import.service import parse_upload, too_large_error

__all__ = ["parse_upload", "too_large_error"]
