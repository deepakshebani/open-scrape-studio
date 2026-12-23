"""Place rules: a job's place text against a project's places. No network."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from studio import places  # noqa: E402

IRL = ["Ireland"]


@pytest.mark.parametrize("text", [
    "Dublin", "Dublin, Ireland", "Cork, Ireland", "Galway", "Naas, Co. Kildare", "Co. Dublin", "Sandyford", "IRL-Dublin",
    "Dublin / Boston", "London; Dublin", "Remote (Ireland)", "Ireland - Remote", "Dublin 2 or London", "Hybrid - Dublin",
    "County Dublin, Ireland", "Dún Laoghaire", "Letterkenny, Donegal", "Virginia, Co. Cavan", "Victoria Quay, Cork"])
def test_irish_places(text):
    assert places.fits(text, IRL) is True


@pytest.mark.parametrize("text", [
    "London", "Belfast, Northern Ireland", "Northern Ireland", "Dublin, CA", "Dublin, OH, United States", "US-GA-Dublin",
    "Dublin, Ohio", "San Francisco, California", "Paris, France", "Cork, Northern Ireland, Belfast", "London, Ontario",
    "Remote - United States", "Berlin or Munich", "Waterford, Virginia", "Clare, MI", "Dublin, Ireland Rd, United States"])
def test_not_irish(text):
    assert places.fits(text, IRL) is False


@pytest.mark.parametrize("text", ["", None, "Remote", "2 Locations", "Hybrid", "Multiple locations", "Remote - EMEA", "Europe (remote)",
                                  "Various", "Remote, Europe"])
def test_unknown_is_not_no(text):
    assert places.fits(text, IRL) is None


def test_other_projects():
    assert places.fits("Lisbon, Portugal", ["Lisbon"]) is True
    assert places.fits("Lisbon, Portugal", ["Porto"]) is False
    assert places.fits("Manchester", ["UK"]) is True and places.fits("Belfast", ["United Kingdom"]) is True
    assert places.fits("Belfast", ["Northern Ireland", "Ireland"]) is True
    assert places.fits("Remote - EMEA", ["Ireland", "Remote in Europe"]) is True
    assert places.fits("Cork", ["Dublin"]) is False and places.fits("Sandyford, Dublin 18", ["Dublin"]) is True
    assert places.fits("Newark", ["Newry"]) is False   # whole words only


def test_anywhere_and_skip():
    assert places.fits("Tokyo", []) is True and places.fits("", ["Anywhere"]) is True
    assert places.fits("Tokyo", [], skip=["Tokyo"]) is False
    assert places.fits("Cork, Ireland", IRL, skip=["Cork"]) is False
    assert places.fits("Cork / Dublin", IRL, skip=["Cork"]) is True   # Dublin is left
    assert places.fits("Remote", IRL, skip=["Cork"]) is None
    assert places.everywhere(["", " "]) and not places.everywhere(["Dublin"])
    assert "Ireland" in places.names() and places.title("uk") == "United Kingdom" and places.title("Porto") == "Porto"
