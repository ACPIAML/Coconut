#!/usr/bin/env python3
"""Write a map without roads, so that the navigation of the IHU starts.

usage: make_map.py FOLDER [--market CHN]

Creates FOLDER/MAP_DATA. Copy it to the partition HDD2, or put it into a folder
HDD2 for make_hdd.py, which also does this itself with --map. The format is that of the Navigation Data Standard: SQLite
databases, found through ROOT.NDS. Only what Navi_Main.dll reads at its start is
there, and all of it is made up here.
"""
import argparse
from pathlib import Path
import sqlite3
import struct
import sys

MARKETS = {
    # Country, region, number in ISO 3166, language, script, country of the
    # vehicle, whether traffic drives on the left
    "CHN": ("CHN", "CN-BJ", 156, "chi", "Hans", "CHN", 0),
    "NA": ("USA", "US-CA", 840, "eng", "Latn", "USA", 0),
    "EU": ("SWE", "SE-O", 752, "swe", "Latn", "S", 0),
}
PRODUCT = 900
REGION = 900
SUPPLIER = 19                   # Navi_Main.dll only accepts 19 and 22
LEVELS = range(14)
# Building blocks, by the number that Navi_Main.dll looks for
SHARED, BASIC_MAP, ROUTING, NAMES, SHARED_MORE = 0, 1, 2, 3, 99
FILES = {
    SHARED: "NDS/SHARED.NDS", BASIC_MAP: "NDS/BMD.NDS",
    ROUTING: "NDS/ROUTING.NDS", NAMES: "NDS/NAME.NDS",
    SHARED_MORE: "EXTENSION/SHAREDM.NDS"}

VERSIONS = """
CREATE TABLE buildingBlockTable(buildingBlockId INTEGER PRIMARY KEY,
    buildingBlockType INTEGER NOT NULL, buildingBlockName TEXT);
CREATE TABLE updateRegionTable(updateRegionId INTEGER PRIMARY KEY,
    versionId INTEGER NOT NULL, mapDataReleaseDate TEXT, releaseYear INTEGER,
    releaseMonth INTEGER);
CREATE TABLE urBuildingBlockVersionTable(updateRegionId INTEGER NOT NULL,
    buildingBlockId INTEGER NOT NULL, versionId INTEGER NOT NULL,
    uri TEXT NOT NULL, PRIMARY KEY(updateRegionId, buildingBlockId));
"""
TABLES = {
    "root": """
CREATE TABLE productDbTable(productId INTEGER PRIMARY KEY,
    ndsDbSupplierId INTEGER NOT NULL, versionId INTEGER NOT NULL,
    uri TEXT NOT NULL, isOverviewMap INTEGER NOT NULL);
""",
    "product": VERSIONS + """
CREATE TABLE languageTable(languageCode INTEGER PRIMARY KEY,
    isoCountryCode TEXT, isoLanguageCode TEXT, isoScriptCode TEXT);
""",
    "region": VERSIONS + """
CREATE TABLE tileContentIndexTable(updateRegionId INTEGER NOT NULL,
    buildingBlockId INTEGER NOT NULL, levelNumber INTEGER NOT NULL,
    tileContentIndexList BLOB);
""",
    SHARED: """
CREATE TABLE levelMetadataTable(levelNumber INTEGER NOT NULL,
    buildingBlockId INTEGER NOT NULL, coordShift INTEGER NOT NULL,
    minScaleDenominator INTEGER, maxScaleDenominator INTEGER,
    scaleDenominatorList BLOB, PRIMARY KEY(levelNumber, buildingBlockId));
CREATE TABLE regionMetadataTable(regionId INTEGER PRIMARY KEY,
    hasRightHandDriving INTEGER, hasMetricSystem INTEGER, isoCountryCode TEXT,
    isoSubCountryCode TEXT, regionNamedObjectReference INTEGER,
    timeZoneId INTEGER);
CREATE TABLE addressFormatTable(regionId INTEGER NOT NULL,
    sequenceNumber INTEGER NOT NULL, namedObjectClass INTEGER NOT NULL,
    addressSeparator TEXT, PRIMARY KEY(regionId, sequenceNumber));
CREATE TABLE roadNumberClassPrefixTable(prefixId INTEGER PRIMARY KEY,
    regionId INTEGER, roadClass INTEGER, roadNumberDisplayClass INTEGER,
    acousticOutput INTEGER, textOutput INTEGER, prefixWithIconOutput INTEGER,
    iconInMapOutput INTEGER, prefix TEXT, languageCode INTEGER,
    iconSetId INTEGER, exitIconSetId INTEGER);
CREATE TABLE timeZoneTable(timeZoneId INTEGER PRIMARY KEY,
    validFromDate INTEGER, utcOffset INTEGER, timeZoneNameId INTEGER,
    hasDaylightSavingTime INTEGER, dstUtcOffset INTEGER,
    dstStartTimeOfDay INTEGER, dstStartDayOfWeek INTEGER,
    dstStartWeekOfMonth INTEGER, dstStartMonthOfYear INTEGER,
    dstEndTimeOfDay INTEGER, dstEndDayOfWeek INTEGER,
    dstEndWeekOfMonth INTEGER, dstEndMonthOfYear INTEGER);
""",
    BASIC_MAP: """
CREATE TABLE bmdTileTable(id INTEGER PRIMARY KEY, versionId INTEGER,
    ndsData BLOB, tilePatternId INTEGER);
CREATE TABLE bmdTilePatternTable(tilePatternId INTEGER PRIMARY KEY,
    ndsData BLOB);
""",
    ROUTING: """
CREATE TABLE routingTileTable(id INTEGER PRIMARY KEY, versionId INTEGER,
    ndsData BLOB);
CREATE TABLE routingAuxTileTable(id INTEGER PRIMARY KEY, versionId INTEGER,
    nameAttributeMapList BLOB, ndsData BLOB);
CREATE TABLE globalGatewayTable(gatewayId INTEGER PRIMARY KEY,
    updateRegionId INTEGER, tileId INTEGER);
""",
    NAMES: """
CREATE TABLE namedObjectTable(namedObjectId INTEGER PRIMARY KEY,
    ndsData BLOB);
CREATE TABLE namedObjectPhonemeTable(namedObjectId INTEGER PRIMARY KEY,
    ndsData BLOB);
CREATE TABLE selectionGraphTable(regionNamedObjectReference INTEGER,
    ndsData BLOB);
""",
    SHARED_MORE: """
CREATE TABLE countryCodeTable(code1 INTEGER PRIMARY KEY, code3 BLOB NOT NULL,
    vehicleCode BLOB, alphaCode BLOB, ISO3166_1 INTEGER,
    isMunicipality INTEGER, attribute BLOB, unitOfDistance INTEGER,
    unitOfSpeedLimits BLOB, limitsOfMortorway INTEGER, limitsOfRural INTEGER,
    limitsOfUrban INTEGER);
CREATE TABLE largeAreaRouteDataMetaTable(updateRegionId INTEGER NOT NULL,
    levelNumber INTEGER NOT NULL, coverage BLOB NOT NULL);
CREATE TABLE mediumAreaRouteDataMetaTable(updateRegionId INTEGER NOT NULL,
    levelNumber INTEGER NOT NULL, coverageList BLOB NOT NULL);
""",
}


def rows(market):
    """What is in each database: {database: {table: rows}}"""
    country, state, number, language, script, vehicle, left = MARKETS[market]
    blocks = [(b, b, Path(f).stem) for b, f in FILES.items()]
    region = [(REGION, 1, "2020-01-01", 2020, 1)]
    return {
        "root": {"productDbTable": [
            (PRODUCT, SUPPLIER, 1, f"{market}_{PRODUCT}/PRODUCT.NDS", 0)]},
        "product": {
            "buildingBlockTable": blocks,
            "updateRegionTable": region,
            "urBuildingBlockVersionTable": [
                (REGION, b, 1, f"{market}_UR{REGION}/{f}")
                for b, f in FILES.items()],
            "languageTable": [(1, country, language, script),
                              (2, "GBR", "eng", "Latn")]},
        "region": {
            "buildingBlockTable": blocks,
            "updateRegionTable": region,
            "urBuildingBlockVersionTable": [
                (REGION, b, 1, f) for b, f in FILES.items()]},
        SHARED: {
            # Each level has twice the scale of the one above it
            "levelMetadataTable": [
                (n, b, max(0, 13 - n), 5000 << (13 - n), 10000 << (13 - n),
                 None) for n in LEVELS for b in (BASIC_MAP, ROUTING)],
            "regionMetadataTable": [(1, left, 1, country, state, 1, 1)],
            "addressFormatTable": [(1, 1, 9, ","), (1, 2, 10, ","),
                                   (1, 3, 11, ","), (1, 4, 13, ","),
                                   (1, 5, 17, ",")],
            "timeZoneTable": [(1, 0, 32, 0, 0) + (0,) * 9]},
        SHARED_MORE: {"countryCodeTable": [
            (1, country.encode(), vehicle.encode(), state[:2].encode(), number,
             0, None, 0, b"km/h", 120, 80, 50)]},
    }


def write(path, tables, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    database = sqlite3.connect(path)
    try:
        database.execute("PRAGMA page_size=16384")
        database.execute("PRAGMA encoding='UTF-8'")
        database.executescript(tables)
        for table, lines in content.items():
            database.executemany(
                f"INSERT INTO {table} VALUES ({','.join('?' * len(lines[0]))})",
                lines)
        database.commit()
    finally:
        database.close()


def drawing():
    """PARAM3.ME, how the map is drawn: big endian, with offsets and sizes in
    units of two bytes. It has colours, but no rule for any kind of object."""
    none = 0xFFFF
    palettes, colours, styles = 16, 256, 256
    colour = struct.pack(">3H", 3, colours, palettes) + b"".join(
        bytes((0, n, n, n)) for n in range(colours)) * palettes
    # Each style is at the end of its header, with nothing in it
    style = struct.pack(">5H", 5 + styles * 2, 0, styles, 0, 0)
    style += bytes(styles * 4)
    # What is drawn for lines, areas, text and routes: first the usual kinds,
    # then the number of others
    kinds = [struct.pack(f">{n + 1}H", *[none] * n, 0) for n in (32, 32, 16, 16)]
    header = 13                 # Offset and size of six parts, after the header
    parts, at = [none, 0], header
    for part in kinds:
        parts += [at, len(part) // 2]
        at += len(part) // 2
    rules = struct.pack(">13H", header, *parts, none, 0) + b"".join(kinds)
    # Colours, line styles, textures, rules, symbols
    header = 21
    parts, at = [], header
    for part in (colour, style, None, rules, None):
        parts += [at, len(part) // 2] if part else [0xFFFFFFFF, 0]
        at += len(part or b"") // 2
    return struct.pack(">H10I", header, *parts) + colour + style + rules


def make(folder, market="CHN"):
    """Returns the folder of the map"""
    root = Path(folder) / "MAP_DATA" / market
    root.mkdir(parents=True)
    content = rows(market)
    product = root / f"{market}_{PRODUCT}"
    region = product / f"{market}_UR{REGION}"
    write(root / "ROOT.NDS", TABLES["root"], content["root"])
    write(product / "PRODUCT.NDS", TABLES["product"], content["product"])
    write(region / "PRODUCT.NDS", TABLES["region"], content["region"])
    for block, file in FILES.items():
        write(region / file, TABLES[block], content.get(block, {}))
    (root / "PARAM3.ME").write_bytes(drawing())
    # Navi_Main.dll only accepts the format 7
    (root / "DBINFO.ME").write_bytes(
        b"Supplier=NAVINFO\r\nDsVersion=0007.0001\r\nRelease=20Q1\r\n"
        b"PARAM3=PARAM3.ME\r\n")
    return root


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("folder")
    parser.add_argument("--market", choices=MARKETS, default="CHN")
    args = parser.parse_args()
    try:
        print(f"wrote {make(args.folder, args.market)}")
    except FileExistsError as error:
        sys.exit(f"{error.filename} already exists")


if __name__ == "__main__":
    main()
