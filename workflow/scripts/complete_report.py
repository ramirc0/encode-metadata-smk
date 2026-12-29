"""Check a report against the portal's object count and fetch what it lacks.

`report.tsv` streams its rows. When the portal fails partway, the response still
ends normally with HTTP 200, so a truncated report looks complete. Two causes are
known: objects too large to list in one query, and a text value that contains
`@id`, which the portal's TSV writer mistakes for an embedded object.
"""

import argparse
import csv
import json
import netrc
import shutil
import sys
import urllib.error
import urllib.request
from base64 import b64encode
from urllib.parse import parse_qs, quote, urlencode, urlsplit

_TIMEOUT_SECONDS = 300
_LIST_SIZE = 100
_BATCH_SIZE = 50

csv.field_size_limit(sys.maxsize)


def build_parser():
    """Build the complete_report.py command-line parser.

    Returns
    -------
    argparse.ArgumentParser
        Parser for the complete_report.py flags.
    """
    p = argparse.ArgumentParser(description="Add the rows a report lacks.")
    p.add_argument("--url", required=True, help="Report URL the input came from.")
    p.add_argument("--netrc", help="Netrc file. Omit for anonymous.")
    p.add_argument("-i", "--input", required=True, help="Raw report TSV.")
    p.add_argument("-o", "--output", required=True, help="Complete TSV to write.")
    return p


class Portal:
    """The portal that served a report.

    Parameters
    ----------
    url : str
        Report URL.
    netrc_path : str, optional
        Netrc file with an entry for the URL's host.
    """

    def __init__(self, url, netrc_path=None):  # numpydoc ignore=GL08
        split = urlsplit(url)
        self.report_url = url
        self.root = f"{split.scheme}://{split.netloc}"
        self.object_type = parse_qs(split.query)["type"][0]
        self.fields = parse_qs(split.query)["field"]
        self.headers = {}
        if netrc_path:
            user, _, password = netrc.netrc(netrc_path).authenticators(split.hostname)
            pair = b64encode(f"{user}:{password}".encode()).decode()
            self.headers["Authorization"] = f"Basic {pair}"

    def fetch(self, url):
        """GET a URL.

        Parameters
        ----------
        url : str
            URL to request.

        Returns
        -------
        bytes
            Response body. A search without hits is a 404 with a valid body.
        """
        request = urllib.request.Request(url, headers=self.headers)
        try:
            with urllib.request.urlopen(request, timeout=_TIMEOUT_SECONDS) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return error.read()
            raise

    def search(self, **parameters):
        """Search the report's object type.

        Parameters
        ----------
        **parameters : str or int
            Search parameters added to the type.

        Returns
        -------
        dict
            Search result with `total` and `@graph`.
        """
        query = {"type": self.object_type, "format": "json"} | parameters
        return json.loads(self.fetch(f"{self.root}/search/?{urlencode(query, True)}"))

    def object_paths(self):
        """List every object, oldest first, in slices small enough to answer.

        Returns
        -------
        set of str
            `@id` of every object of the type.
        """
        paths, since = set(), {}
        while True:
            page = self.search(
                field=["@id", "date_created"],
                sort="date_created",
                limit=_LIST_SIZE,
                **since,
            )["@graph"]
            known = len(paths)
            paths.update(row["@id"] for row in page)
            if len(page) < _LIST_SIZE or len(paths) == known:
                return paths
            since = {"date_created": f"gte:{page[-1]['date_created']}"}

    def rows(self, paths, fields=None):
        """Fetch the report rows of some objects.

        Parameters
        ----------
        paths : list of str
            `@id` of each object.
        fields : list of str, optional
            Fields to request instead of the report's own.

        Returns
        -------
        tuple of (list of str, list of list of str)
            Header and rows.
        """
        url = self.report_url
        if fields:
            url = f"{self.root}/report.tsv?" + urlencode(
                {"type": self.object_type, "field": fields}, True
            )
        url += "".join(f"&%40id={quote(path)}" for path in paths)
        lines = self.fetch(url).decode().splitlines(keepends=True)
        _, header, *rows = csv.reader(lines, delimiter="\t")
        return header, rows

    def rebuilt_row(self, path):
        """Build one object's row from a request per field.

        Parameters
        ----------
        path : str
            `@id` of an object whose full row the portal cannot write.

        Returns
        -------
        list of str
            The row. A field the portal cannot write comes from the object's JSON.
        """
        row = [path]
        for field in self.fields[1:]:
            _, rows = self.rows([path], ["@id", field])
            if rows:
                row.append(rows[0][1])
                continue
            document = json.loads(
                self.fetch(f"{self.root}{path}?format=json&frame=object")
            )
            print(f"{path}: took {field} from JSON")
            value = document[field]
            row.append(value if isinstance(value, str) else json.dumps(value))
        return row


def missing_rows(portal, header, present):
    """Fetch the rows of every object a report lacks.

    Parameters
    ----------
    portal : Portal
        Portal that served the report.
    header : list of str
        Header of the report.
    present : set of str
        `@id` of each row the report already has.

    Returns
    -------
    list of list of str
        The missing rows.
    """
    missing = sorted(portal.object_paths() - present)
    found = {}
    for start in range(0, len(missing), _BATCH_SIZE):
        batch_header, rows = portal.rows(missing[start : start + _BATCH_SIZE])
        if batch_header != header:
            sys.exit(f"{portal.report_url}: header changed between requests")
        found.update((row[0], row) for row in rows)
    for path in missing:
        if path not in found:
            _, rows = portal.rows([path])
            found[path] = rows[0] if rows else portal.rebuilt_row(path)
    return list(found.values())


def main(argv=None):
    """Write the report with every object the portal counts, or fail.

    Parameters
    ----------
    argv : list of str, optional
        Command-line arguments. Defaults to `sys.argv[1:]`.
    """
    args = build_parser().parse_args(argv)
    portal = Portal(args.url, args.netrc)

    with open(args.input, newline="") as handle:
        reader = csv.reader(handle, delimiter="\t")
        next(reader)
        header = next(reader)
        present = {row[0] for row in reader}
    total = portal.search(limit=0)["total"]

    added = []
    if len(present) < total:
        print(f"{args.input}: portal sent {len(present)} of {total} objects")
        added = missing_rows(portal, header, present)
    if len(present) + len(added) < total:
        sys.exit(f"{args.input}: {len(present) + len(added)} of {total} objects")

    shutil.copyfile(args.input, args.output)
    with open(args.output, "a", newline="") as handle:
        csv.writer(handle, delimiter="\t").writerows(added)
    print(f"{args.output}: {len(present) + len(added)} objects, {len(added)} added")


if __name__ == "__main__":
    main()
