"""Who this studio is: its version, the name it gives to websites, the project everything starts with, where its data lies, and
where it looks for jobs when nothing else is said."""
import os
from pathlib import Path

NAME = "Scrape Studio"
VERSION = "1.0.0"
HOME_PAGE = "https://github.com/deepakshebani/open-scrape-studio"
# Websites see this name, and their robots.txt can address it. Say who you are in SCRAPE_STUDIO_AGENT, so that they can ask you.
AGENT = os.environ.get("SCRAPE_STUDIO_AGENT") or f"ScrapeStudio/{VERSION} (+{HOME_PAGE})"
LANGUAGES = "en;q=0.9,*;q=0.5"       # the languages websites are asked for
MAIN = "main"                        # the project that is always there
PLACES = []                          # Company Job Boards: only jobs here. Empty: anywhere
SEARCH_IN = ""                       # Job Search and a project's searches: no place of its own, you say where
CODE = Path(__file__).resolve().parent.parent


def data_folder(said=os.environ.get("SCRAPE_STUDIO_HOME"), code=CODE):
    """Everything it finds, your projects and your keys: a folder of your own, never one inside the program. Somebody who changes
    the program and shares it would share the data too."""
    data = Path(said).expanduser().resolve() if said else Path.home() / "ScrapeStudioData"
    if data == code or code in data.parents:
        raise SystemExit(f"SCRAPE_STUDIO_HOME is {data}, inside the program's own folder. Choose a folder outside it, so that what you scrape is never shared together with the program.")
    return data


DATA = data_folder()
