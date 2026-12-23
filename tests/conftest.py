"""What all tests share. They read small websites of their own on 127.0.0.1, which the studio does not read unless it is told to, and
nothing they do may land in anybody's real data or be read from there."""
import atexit
import os
import shutil
import tempfile

HOME = tempfile.mkdtemp(prefix="scrape-studio-tests-")
atexit.register(shutil.rmtree, HOME, ignore_errors=True)
os.environ.setdefault("SCRAPE_STUDIO_PRIVATE", "1")
os.environ["SCRAPE_STUDIO_HOME"] = HOME
