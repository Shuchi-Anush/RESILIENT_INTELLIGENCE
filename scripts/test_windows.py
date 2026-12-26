"""Exercise the production cache decision with disposable local files, no processes."""
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import windows
sys.path.pop(0)


class CacheTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.enterContext(patch.object(windows, "WEB", self.directory))
        self.enterContext(patch.object(windows, "check_dependencies"))
        self.node = self.directory / "node"
        self.node.write_bytes(b"runtime")
        self.inputs = [self.directory / "src/page.tsx", self.directory / "node_modules/entry.js",
                       self.directory / "package-lock.json"]
        for path in self.inputs:
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"source")
        self.env = {"RI_API_BACKEND_URL": "http://127.0.0.1:8153"}
        self.builds = 0

        def fresh(launch, *args):
            self.builds += 1
            bundle = self.directory / "tmp/ri-015-builds" / launch.spec["id"]
            (bundle / ".next/server").mkdir(parents=True)
            (bundle / ".next/server/app.js").write_bytes(b"bundle")
            (bundle / ".next/BUILD_ID").write_bytes(b"build")
            launch.state["build_id"] = "build"
            return bundle

        self.enterContext(patch.object(windows.managed.Launch, "production", fresh))

    def launch(self):
        launch = object.__new__(windows.CachedLaunch)
        launch.spec = {"id": f"{self.builds:012x}"}
        launch.case, launch.state = self.directory, {}
        launch.publish = launch.state.update
        bundle = launch.production(self.node, "ignored", self.env)
        return bundle, launch.state["build_reused"]

    def test_cache_and_rebuild(self):
        bundle, reused = self.launch()
        self.assertFalse(reused)
        self.assertEqual(self.launch(), (bundle, True))
        for path in (bundle / ".next/server/app.js", self.node, *self.inputs):
            path.write_bytes(b"modified")
            self.assertFalse(self.launch()[1], path)
        self.env["RI_API_BACKEND_URL"] = "http://127.0.0.1:8154"
        self.assertFalse(self.launch()[1])
        (self.directory / "production.json").write_bytes(b"invalid")
        self.assertFalse(self.launch()[1])


if __name__ == "__main__":
    unittest.main()
