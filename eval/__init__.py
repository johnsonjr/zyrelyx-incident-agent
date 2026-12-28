"""Evaluation runs keep their traces in memory unless a path is set, so they
do not push demo traces out of the default database."""
import os

os.environ.setdefault("TRACE_DB_PATH", ":memory:")
