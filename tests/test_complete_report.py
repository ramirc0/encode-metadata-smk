"""A truncated report must be completed from the portal or fail, never pass."""

import csv
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from complete_report import main

FIELDS = {"@id": "ID", "status": "Status", "caption": "Caption"}


class Portal(BaseHTTPRequestHandler):
    """Serve objects like ENCODE: a row it cannot encode ends the TSV early."""

    objects = None
    unlisted = ()

    def do_GET(self):
        split = urlsplit(self.path)
        query = parse_qs(split.query)
        if split.path == "/search/":
            self.search(query)
        elif split.path == "/report.tsv":
            self.report(query)
        else:
            self.reply(200, json.dumps(self.objects[split.path]).encode())

    def search(self, query):
        rows = sorted(self.objects.values(), key=lambda o: o["date_created"])
        start = query.get("date_created", ["gte:"])[0].removeprefix("gte:")
        limit = int(query["limit"][0])
        listed = [o for o in rows if o["@id"] not in self.unlisted]
        page = [o for o in listed if o["date_created"] >= start][:limit]
        body = {"total": len(rows), "@graph": page}
        self.reply(200 if rows else 404, json.dumps(body).encode())

    def report(self, query):
        fields = query["field"]
        lines = ["now\turl", "\t".join(FIELDS[f] for f in fields)]
        for path in query.get("@id", []):
            row = [self.objects[path][f] for f in fields]
            if any("@id" in value for value in row):
                break
            lines.append("\t".join(row))
        self.reply(200, "".join(f"{line}\r\n" for line in lines).encode())

    def reply(self, status, body):
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def complete(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Portal)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/report.tsv?type=Image"
    url += "&field=%40id&field=status&field=caption"

    def run(objects, delivered, unlisted=()):
        Portal.objects = {o["@id"]: o for o in objects}
        Portal.unlisted = unlisted
        raw, out = tmp_path / "raw.tsv", tmp_path / "full.tsv"
        rows = [[o[f] for f in FIELDS] for o in delivered]
        lines = ["now\turl", "ID\tStatus\tCaption"] + ["\t".join(r) for r in rows]
        raw.write_text("".join(f"{line}\r\n" for line in lines))
        main(["--url", url, "--input", str(raw), "--output", str(out)])
        with open(out, newline="") as handle:
            return raw, out, list(csv.reader(handle, delimiter="\t"))[2:]

    yield run
    server.shutdown()


def image(n, caption="plain"):
    created = f"2020-01-01T00:{n // 60:02d}:{n % 60:02d}.000000+00:00"
    path = f"/images/{n}/"
    return {"@id": path, "status": "ok", "caption": caption, "date_created": created}


def test_complete_report_is_copied_unchanged(complete):
    objects = [image(n) for n in range(3)]

    raw, out, _ = complete(objects, objects)

    assert out.read_bytes() == raw.read_bytes()


def test_type_without_objects_stays_empty(complete):
    assert complete([], [])[2] == []


def test_missing_rows_are_fetched_when_a_day_exceeds_a_listing_page(complete):
    objects = [image(n) for n in range(250)]

    rows = complete(objects, objects[:7])[2]

    assert sorted(r[0] for r in rows) == sorted(o["@id"] for o in objects)


def test_row_the_portal_cannot_encode_is_rebuilt(complete):
    objects = [image(1), image(2, caption="Select_@id_only"), image(3)]

    rows = complete(objects, objects[:1])[2]

    assert ["/images/2/", "ok", "Select_@id_only"] in rows
    assert len(rows) == 3


def test_report_that_stays_short_fails(complete, tmp_path):
    objects = [image(n) for n in range(3)]

    with pytest.raises(SystemExit) as failure:
        complete(objects, objects[:1], unlisted=["/images/2/"])

    assert failure.value.code not in (0, None)
    assert not (tmp_path / "full.tsv").exists()
