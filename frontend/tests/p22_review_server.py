"""Loopback-only human review for one immutable P2.2 batch."""
import argparse
from http.server import ThreadingHTTPServer
import json
from pathlib import Path

from p22_catalog import batch_path
from p22_visual import Review
from manai.local_server import Handler


class ReviewHandler(Handler):
    def handle_request(self):
        origin = self.server.origin
        post = self.command == "POST"
        if ("http://" + self.headers.get("Host", "") != origin
                or self.headers.get("Origin", "" if post else origin) != origin
                or self.headers.get("Sec-Fetch-Site") == "cross-site"):
            return self.reply({"error":"仅允许本机同源访问"}, 403)
        review = self.server.review
        if self.path == "/api/review":
            if not post:
                return self.reply(review.snapshot())
            if self.headers.get_content_type() != "application/json":
                raise ValueError("请提交 JSON")
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 128000:
                raise ValueError("请求长度无效")
            return self.reply(review.record(json.loads(self.rfile.read(size))))
        if not post:
            if self.path == "/":
                return self.reply(Path(__file__).with_name("visual_review.html").read_bytes(),
                                  mime="text/html; charset=utf-8")
            if self.path == "/visual_review.js":
                return self.reply(Path(__file__).with_name("visual_review.js").read_bytes(),
                                  mime="text/javascript; charset=utf-8")
            path = review.files.get(self.path)
            if path and path.resolve() == path:
                if path.suffix == ".mp4":
                    return self.clip(path)
                return self.reply(path.read_bytes(), mime="image/png")
        return self.reply({"error":"不存在的资源"}, 404)


def server(review, port=0):
    http = ThreadingHTTPServer(("127.0.0.1", port), ReviewHandler)
    http.origin = f"http://127.0.0.1:{http.server_port}"
    http.review = review
    return http


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", required=True)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--report-only", action="store_true")
    args = parser.parse_args()
    review = Review(batch_path(args.batch))
    print(review.directory/"comparison.json", flush=True)
    if not args.report_only:
        with server(review, args.port) as http:
            print(http.origin, flush=True)
            try:
                http.serve_forever()
            except KeyboardInterrupt:
                pass
