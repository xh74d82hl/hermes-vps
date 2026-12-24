"""The Google skill without Google: the scripts are loaded as they are, only the service is fake."""

import contextlib
import importlib.util
import io
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

SKILL = Path(__file__).resolve().parents[1] / "skills/google-workspace"


def load(name):
    """A fresh copy of one script. Google's libraries are imported only when a service is built."""
    spec = importlib.util.spec_from_file_location(f"google_skill_{name}", SKILL / f"scripts/{name}.py")
    module = importlib.util.module_from_spec(spec)
    with mock.patch.object(sys, "path", list(sys.path)), mock.patch.object(sys, "dont_write_bytecode", True):
        spec.loader.exec_module(module)
    return module


def run(module, *args):
    """Standard output of the script's own command line."""
    out = io.StringIO()
    with mock.patch.object(sys, "argv", [module.__file__, *args]), contextlib.redirect_stdout(out):
        module.main()
    return out.getvalue()


class FakeTasks:
    """tasks.list as the server answers it, with the client library's reading of a boolean."""

    def __init__(self, items):
        self.items, self.requests = items, []

    def tasks(self):
        return self

    def list(self, tasklist, maxResults, showCompleted, showHidden, pageToken=None):
        self.requests.append(pageToken)
        # googleapiclient sends str(bool(value)): any text that is not empty means true.
        shown = [t for t in self.items if (bool(showCompleted) and bool(showHidden)) or t["status"] != "completed"]
        start = int(pageToken or 0)
        page = {"items": shown[start:start + maxResults]}
        if start + maxResults < len(shown):
            page["nextPageToken"] = str(start + maxResults)
        return mock.Mock(execute=lambda: page)


class Tasks(unittest.TestCase):
    def list(self, items, *args):
        api, service = load("google_api"), FakeTasks(items)
        api.build_service = lambda *a: service
        return [t["id"] for t in json.loads(run(api, "tasks", "list", *args))], service

    def setUp(self):
        self.done = [{"id": f"d{i}", "status": "completed"} for i in range(150)]
        self.open = [{"id": f"o{i}", "status": "needsAction"} for i in range(230)]

    def test_completed_tasks_do_not_take_the_place_of_open_ones(self):
        found, service = self.list(self.done + self.open[:3])
        self.assertEqual(found, ["o0", "o1", "o2"])
        self.assertEqual(len(service.requests), 1)  # the server left the completed ones out

    def test_every_page_is_read(self):
        found, service = self.list(self.open)
        self.assertEqual(found, [t["id"] for t in self.open])
        self.assertEqual(service.requests, [None, "100", "200"])

    def test_all_includes_the_completed_ones(self):
        found, _ = self.list(self.done + self.open, "--all")
        self.assertEqual(len(found), 380)

    def test_max_limits_the_answer_and_the_requests(self):
        found, service = self.list(self.open, "--max", "5")
        self.assertEqual(found, ["o0", "o1", "o2", "o3", "o4"])
        self.assertEqual(len(service.requests), 1)

    def test_an_empty_list(self):
        self.assertEqual(self.list([])[0], [])


if __name__ == "__main__":
    unittest.main()
