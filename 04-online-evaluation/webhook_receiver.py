"""A tiny local webhook receiver, to see what Opik's alerts send. Prints each POST body.

    uv run python 04-online-evaluation/webhook_receiver.py            # listens on port 8799
    uv run python 04-online-evaluation/webhook_receiver.py --log alerts.jsonl
"""

import argparse
import json
from http.server import BaseHTTPRequestHandler, HTTPServer


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--port", type=int, default=8799)
    p.add_argument("--log", help="also append each payload to this file")
    args = p.parse_args()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
            print(f"POST {self.path}\n{body}\n", flush=True)
            if args.log:
                with open(args.log, "a") as f:
                    f.write(json.dumps({"path": self.path, "body": body}) + "\n")
            self.send_response(200)
            self.end_headers()

    print(f"listening on http://0.0.0.0:{args.port}", flush=True)
    HTTPServer(("0.0.0.0", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
