"""CivicConnect AI package: provider abstraction with rule-engine fallback."""

from .service import analyze_report, analyze_report_full, content_hash

__all__ = ["analyze_report", "analyze_report_full", "content_hash"]
