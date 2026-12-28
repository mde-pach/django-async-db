import os

# these need the settings of one database: test_engines.py runs them for each
collect_ignore = [] if "DATABASE" in os.environ else ["engines"]
