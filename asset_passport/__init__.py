"""Asset Passport — offline asset quality inspection."""
__version__ = "0.1.0"
from .audit import audit_asset, scan_assets, compare_reports, PROFILES, AuditError
