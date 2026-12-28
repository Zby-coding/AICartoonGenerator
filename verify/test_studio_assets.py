from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

from backend.manai import local_server


class StudioAssetsTests(unittest.TestCase):
    def test_reload_after_build_serves_the_new_hashed_bundle(self):
        with TemporaryDirectory() as temp, patch.object(local_server, "DIST", Path(temp)):
            assets = Path(temp)/"assets"
            assets.mkdir()
            (assets/"index-old.js").write_bytes(b"old")
            with local_server.create_server(Path(temp)/"jobs", 0) as server:
                worker = Thread(target=server.serve_forever, args=(.05,), daemon=True)
                worker.start()
                try:
                    def get(path):
                        connection = HTTPConnection(*server.server_address, timeout=5)
                        try:
                            connection.request("GET", path)
                            response = connection.getresponse()
                            return response.status, response.read()
                        finally:
                            connection.close()

                    self.assertEqual(get("/assets/index-old.js"), (200, b"old"))
                    (assets/"index-old.js").unlink()
                    (assets/"index-new.js").write_bytes(b"new")
                    (assets/"private.json").write_bytes(b"private")
                    (assets.parent/"index.html").write_text('<script src="/assets/index-new.js"></script>')
                    self.assertIn(b"/assets/index-new.js", get("/")[1])
                    self.assertEqual(get("/assets/index-new.js"), (200, b"new"))
                    self.assertEqual(get("/assets/index-old.js")[0], 404)
                    self.assertEqual(get("/assets/private.json")[0], 404)
                finally:
                    server.shutdown()
                    worker.join()
