import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

os.environ["UPLOAD_PASSWORD"] = "test-password"
os.environ["SESSION_SECRET"] = "test-session-value"
