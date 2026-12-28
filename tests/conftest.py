"""Keep test traces out of the developer's own trace database."""
import os

os.environ["TRACE_DB_PATH"] = ":memory:"
os.environ["MAX_RUNS_PER_MINUTE"] = "1000"
