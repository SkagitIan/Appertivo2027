"""Shared checks for AI-written text."""
import re

# Analysis may describe what data shows; it must not claim money outcomes or guarantees.
UNSUPPORTED_WORDS = re.compile(r"\b(revenue|sales|profit|guarantee[sd]?|will increase|will boost|proven)\b", re.I)
