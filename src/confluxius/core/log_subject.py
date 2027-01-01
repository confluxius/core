"""Whom the work of the current task is for, for log lines of layers that only know an address."""

from contextvars import ContextVar

SUBJECT: ContextVar[str] = ContextVar("log_subject", default="-")  # "<instance>/<group>"
