"""Package the starter workbook for Tableau Public (tableau/disney_youtube_public.twbx).

Tableau Public only accepts workbooks whose data is bundled in as extracts. This script:
  1. reads tableau/disney_youtube_starter.twb (live CSV connections to exports/),
  2. writes one Hyper extract per data source from exports/*.csv (table "Extract"."Extract"),
  3. points each data source at its bundled extract, the way Tableau's own sample
     workbooks do (federated connection -> named hyper connection -> [Extract].[Extract]),
  4. zips workbook + extracts into a .twbx.

The .twbx holds YouTube API data, so it is git-ignored (*.twbx, *.hyper) and must be
republished or taken down within 30 days (README "Data policy").

Run after warehouse/build.py (or Refresh Dashboard.command):
    python tableau/make_public_twbx.py
Then open the .twbx in Tableau Public and use File > Save to Tableau Public As...
"""
import shutil
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from tableauhyperapi import (Connection, CreateMode, HyperProcess, SqlType, TableDefinition,
                             TableName, Telemetry, escape_string_literal)

ROOT = Path(__file__).resolve().parent.parent
TWB = ROOT / "tableau" / "disney_youtube_starter.twb"
EXPORTS = ROOT / "exports"
OUT = ROOT / "tableau" / "disney_youtube_public.twbx"
TWB_NAME = "disney_youtube_public.twb"
NEWLINE = "Æ\n"  # Tableau's line break inside formatted text, saved as Æ&#10;

HYPER_TYPES = {
    "string": SqlType.text(),
    "integer": SqlType.big_int(),
    "real": SqlType.double(),
    "date": SqlType.date(),
    "datetime": SqlType.timestamp(),
    "boolean": SqlType.bool(),
}


def build_extract(hyper, path, csv_path, columns):
    table = TableName("Extract", "Extract")
    definition = TableDefinition(table, [TableDefinition.Column(name, HYPER_TYPES.get(dtype, SqlType.text()))
                                         for name, dtype in columns])
    with Connection(hyper.endpoint, path, CreateMode.CREATE_AND_REPLACE) as con:
        con.catalog.create_schema("Extract")
        con.catalog.create_table(definition)
        rows = con.execute_command(
            f"COPY {table} FROM {escape_string_literal(str(csv_path))} "
            "WITH (format => 'csv', header => true, delimiter => ',', \"null\" => '')")
    return rows


def main():
    tree = ET.parse(TWB)
    root = tree.getroot()
    # Tableau saves preview pictures of the pages inside the workbook. They show YouTube
    # numbers from the day of the save, so they would outlive the 30-day limit. Drop them.
    for thumbs in root.findall("thumbnails"):
        root.remove(thumbs)
    work = Path(tempfile.mkdtemp())
    (work / "Data" / "Extracts").mkdir(parents=True)

    # Hyper writes hyperd.log to the current folder by default; keep it in the temp work dir.
    with HyperProcess(Telemetry.DO_NOT_SEND_USAGE_DATA_TO_TABLEAU, parameters={"log_dir": str(work)}) as hyper:
        for ds in root.find("datasources").findall("datasource"):
            conn = ds.find("connection")
            if conn is None or conn.get("class") != "federated":
                continue  # Parameters
            rel = conn.find("relation")
            nc = conn.find("named-connections/named-connection")
            inner = nc.find("connection")
            if inner.get("class") != "textscan":
                raise SystemExit(f"{ds.get('caption')}: expected a CSV connection, found {inner.get('class')}")
            key = ds.get("name").removeprefix("federated.")
            csv_path = EXPORTS / inner.get("filename")
            columns = [(c.get("name"), c.get("datatype")) for c in rel.find("columns")]
            dbname = f"Data/Extracts/{key}.hyper"
            n = build_extract(hyper, work / dbname, csv_path, columns)
            print(f"  {ds.get('caption'):28} {n:>7,} rows -> {dbname}")

            # Rewire: named hyper connection + [Extract].[Extract], as in Tableau's sample workbooks.
            for child in list(conn):
                conn.remove(child)
            ncs = ET.SubElement(conn, "named-connections")
            nc = ET.SubElement(ncs, "named-connection", caption=ds.get("caption"), name=f"hyper.{key}")
            ET.SubElement(nc, "connection", {
                "authentication": "auth-none", "author-locale": "en_US", "class": "hyper", "dbname": dbname,
                "default-settings": "yes", "port": "", "sslmode": "", "username": "tableau_internal_user"})
            ET.SubElement(conn, "relation", connection=f"hyper.{key}", name="Extract",
                          table="[Extract].[Extract]", type="table")

    xml = ET.tostring(root, encoding="unicode").replace(NEWLINE, "Æ&#10;")
    (work / TWB_NAME).write_text("<?xml version='1.0' encoding='utf-8' ?>\n" + xml, encoding="utf-8")

    OUT.unlink(missing_ok=True)
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(work / TWB_NAME, TWB_NAME)
        for f in sorted((work / "Data" / "Extracts").glob("*.hyper")):
            z.write(f, f"Data/Extracts/{f.name}")
    shutil.rmtree(work)
    print(f"Wrote {OUT.relative_to(ROOT)} ({OUT.stat().st_size / 1e6:.1f} MB). "
          "Open it in Tableau Public, then File > Save to Tableau Public As...")


if __name__ == "__main__":
    main()
