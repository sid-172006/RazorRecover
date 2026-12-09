import os
import sys

# Make `import app...` work when pytest is run from the razorrecover/ backend folder,
# and keep tests away from the real razorrecover.db file.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
