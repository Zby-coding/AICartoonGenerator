"""Drive the acceptance tool without loading weights. Never count this as GPU evidence."""
from pathlib import Path
from tempfile import TemporaryDirectory

from local_ui import host
from video_ui import Renderer
from p22 import exercise, read
from accept_media import check_pictures
from p22_evidence import verify


if __name__ == "__main__":
    cache = Path(".cache")
    cache.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=cache) as tmp:
        root = Path(tmp).resolve()
        renderer = Renderer(root)
        with host(root, renderer=renderer) as url:
            results = exercise(url, root)
        models = [req["model"] for req in renderer.requests if req["kind"] == "video"]
        assert models == ["wan", "wan", "h3", "wan"], models
        assert [item["ratio"] for item in results] == [2, 1]
        assert all(item["frames"] == 240 for item in results)
        first, second = read(root/"2-cut.json")["shots"]
        for wrong in (dict(first, tail="hold"), dict(first, clip=None)):
            try:
                check_pictures(root/"2.mp4", [wrong, second], 2)
            except ValueError as error:
                assert "画面" in str(error)
            else:
                raise AssertionError("incorrect source or tail passed")
        try:
            verify(root, results)
        except ValueError as error:
            assert "推理报告" in str(error)
        else:
            raise AssertionError("fixture media passed GPU acceptance")
        print("PASS P2.2 browser driver (fixture only)")
