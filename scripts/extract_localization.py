#!/usr/bin/env python3
"""Export readable local Addressables localization tables.

This is a focused follow-up to ``extract_astro_defenders.py``.  The regular
Unity pass covers ``assets/bin/Data``; Addressables bundles live under
``assets/aa/Android`` and are therefore handled here.  The pass only reads
local bundles already present in the extracted package.  It does not fetch
catalog updates or attempt to decrypt the protected PlayCore data bundle.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import logging
import re
import sys
from pathlib import Path
from typing import Any


SCRIPT_DIR = Path(__file__).resolve().parent
APP_ROOT = SCRIPT_DIR.parent
DEFAULT_SOURCE = APP_ROOT / "work" / "source" / "com.playhardlab.defenders"
DEFAULT_OUTPUT = APP_ROOT / "work" / "public"
LOG = logging.getLogger("astro-localization")


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def json_file_record(path: Path, output_root: Path) -> dict[str, Any]:
    return {
        "path": path.relative_to(output_root).as_posix(),
        "size": path.stat().st_size,
        "sha256": sha256_file(path),
    }


def safe_locale(value: str) -> str:
    value = value.strip()
    if not value or not re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})?", value):
        raise ValueError(f"unsafe or missing locale code: {value!r}")
    return value


def read_bundle_objects(path: Path, unitypy: Any) -> list[Any]:
    try:
        environment = unitypy.load(str(path))
        return list(environment.objects)
    except Exception as exc:
        LOG.error(
            "could not load localization bundle %s: %s: %s",
            path,
            type(exc).__name__,
            exc,
        )
        raise


def read_mono_behaviours(path: Path, unitypy: Any) -> list[dict[str, Any]]:
    records = []
    for obj in read_bundle_objects(path, unitypy):
        if obj.type.name != "MonoBehaviour":
            continue
        try:
            tree = obj.read_typetree(check_read=True)
        except Exception as exc:
            LOG.error(
                "could not read localization typetree %s:%s: %s: %s",
                path.name,
                obj.path_id,
                type(exc).__name__,
                exc,
            )
            raise
        records.append(
            {
                "path_id": obj.path_id,
                "name": obj.peek_name(),
                "tree": tree,
            }
        )
    return records


def find_named_record(
    records: list[dict[str, Any]], name: str, source: Path
) -> dict[str, Any]:
    matches = [record for record in records if record.get("name") == name]
    if len(matches) != 1:
        raise ValueError(
            f"expected one {name!r} MonoBehaviour in {source.name}, found {len(matches)}"
        )
    return matches[0]


def metadata_items(value: Any) -> list[Any]:
    if not isinstance(value, dict):
        return []
    items = value.get("m_Items", [])
    return items if isinstance(items, list) else []


def shared_table_record(record: dict[str, Any], source: Path) -> dict[str, Any]:
    tree = record["tree"]
    entries = tree.get("m_Entries")
    if not isinstance(entries, list):
        raise TypeError(f"{source.name}:{record['name']} has no m_Entries list")
    normalized = []
    seen_ids: set[str] = set()
    duplicate_ids: list[str] = []
    for entry in entries:
        if not isinstance(entry, dict) or "m_Id" not in entry or "m_Key" not in entry:
            raise TypeError(
                f"{source.name}:{record['name']} contains malformed shared entry"
            )
        entry_id = str(entry["m_Id"])
        if entry_id in seen_ids:
            duplicate_ids.append(entry_id)
        seen_ids.add(entry_id)
        normalized.append(
            {
                "id": entry["m_Id"],
                "key": entry["m_Key"],
                "metadata_items": metadata_items(entry.get("m_Metadata")),
            }
        )
    return {
        "name": record["name"],
        "path_id": record["path_id"],
        "table_collection_name": tree.get("m_TableCollectionName"),
        "table_collection_guid": tree.get("m_TableCollectionNameGuidString"),
        "entry_count": len(normalized),
        "duplicate_ids": duplicate_ids,
        "entries": normalized,
    }


def table_key_map(shared: dict[str, Any]) -> dict[str, str]:
    result = {}
    for entry in shared["entries"]:
        result[str(entry["id"])] = str(entry["key"])
    return result


def localized_table_record(
    record: dict[str, Any],
    source: Path,
    shared: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    tree = record["tree"]
    locale_id = tree.get("m_LocaleId")
    if not isinstance(locale_id, dict) or not locale_id.get("m_Code"):
        raise TypeError(f"{source.name}:{record['name']} has no m_LocaleId.m_Code")
    locale = safe_locale(str(locale_id["m_Code"]))
    rows = tree.get("m_TableData")
    if not isinstance(rows, list):
        raise TypeError(f"{source.name}:{record['name']} has no m_TableData list")
    keys = table_key_map(shared)
    normalized = []
    seen_ids: set[str] = set()
    duplicate_ids: list[str] = []
    missing_shared_ids: list[str] = []
    for row in rows:
        if not isinstance(row, dict) or "m_Id" not in row or "m_Localized" not in row:
            raise TypeError(
                f"{source.name}:{record['name']} contains malformed table row"
            )
        row_id = str(row["m_Id"])
        if row_id in seen_ids:
            duplicate_ids.append(row_id)
        seen_ids.add(row_id)
        key = keys.get(row_id)
        if key is None:
            missing_shared_ids.append(row_id)
        normalized.append(
            {
                "id": row["m_Id"],
                "key": key,
                "localized": row["m_Localized"],
                "metadata_items": metadata_items(row.get("m_Metadata")),
            }
        )
    shared_ids = set(keys)
    extra_shared_ids = sorted(shared_ids - seen_ids)
    return locale, {
        "locale": locale,
        "name": record["name"],
        "path_id": record["path_id"],
        "source_bundle": source.name,
        "shared_table": shared["name"],
        "entry_count": len(normalized),
        "duplicate_ids": duplicate_ids,
        "missing_shared_ids": missing_shared_ids,
        "unused_shared_ids": extra_shared_ids,
        "entries": normalized,
    }


def locale_record(record: dict[str, Any], source: Path) -> dict[str, Any]:
    tree = record["tree"]
    identifier = tree.get("m_Identifier")
    if not isinstance(identifier, dict) or not identifier.get("m_Code"):
        raise TypeError(f"{source.name}:{record['name']} has no m_Identifier.m_Code")
    return {
        "locale": safe_locale(str(identifier["m_Code"])),
        "name": record["name"],
        "locale_name": tree.get("m_LocaleName"),
        "sort_order": tree.get("m_SortOrder"),
        "source_bundle": source.name,
        "path_id": record["path_id"],
    }


def asset_table_records(
    path: Path, unitypy: Any, shared_tables: dict[str, dict[str, Any]]
) -> tuple[str, dict[str, Any]]:
    records = read_mono_behaviours(path, unitypy)
    if len(records) != 2:
        raise ValueError(
            f"expected two asset-table MonoBehaviours in {path.name}, found {len(records)}"
        )
    tables = []
    locale = None
    for record in records:
        tree = record["tree"]
        locale_id = tree.get("m_LocaleId")
        if not isinstance(locale_id, dict) or not locale_id.get("m_Code"):
            raise TypeError(f"{path.name}:{record['name']} has no locale code")
        current_locale = safe_locale(str(locale_id["m_Code"]))
        if locale is None:
            locale = current_locale
        elif locale != current_locale:
            raise ValueError(
                f"mixed locale codes in {path.name}: {locale!r}, {current_locale!r}"
            )
        rows = tree.get("m_TableData")
        if not isinstance(rows, list):
            raise TypeError(f"{path.name}:{record['name']} has no m_TableData list")
        shared_name = (
            "LocalizeImg Shared Data"
            if record["name"].startswith("LocalizeImg")
            else "FontTable Shared Data"
        )
        shared = shared_tables[shared_name]
        keys = table_key_map(shared)
        normalized = []
        missing_shared_ids = []
        seen_ids: set[str] = set()
        for row in rows:
            if (
                not isinstance(row, dict)
                or "m_Id" not in row
                or "m_Localized" not in row
            ):
                raise TypeError(
                    f"{path.name}:{record['name']} contains malformed asset row"
                )
            row_id = str(row["m_Id"])
            seen_ids.add(row_id)
            key = keys.get(row_id)
            if key is None:
                missing_shared_ids.append(row_id)
            normalized.append(
                {
                    "id": row["m_Id"],
                    "key": key,
                    "localized": row["m_Localized"],
                    "metadata_items": metadata_items(row.get("m_Metadata")),
                }
            )
        tables.append(
            {
                "name": record["name"],
                "path_id": record["path_id"],
                "shared_table": shared_name,
                "entry_count": len(normalized),
                "missing_shared_ids": missing_shared_ids,
                "unused_shared_ids": sorted(set(keys) - seen_ids),
                "entries": normalized,
            }
        )
    if locale is None:
        raise ValueError(f"no locale found in {path.name}")
    return locale, {
        "locale": locale,
        "source_bundle": path.name,
        "table_count": len(tables),
        "tables": sorted(tables, key=lambda table: table["name"]),
    }


def rebuild_indexes(output_root: Path, summary: dict[str, Any]) -> int:
    reports_root = output_root / "reports"
    path_index = reports_root / "path_index.json"
    checksum_path = reports_root / "sha256sums.txt"
    files = []
    for path in sorted(output_root.rglob("*")):
        if path.is_file() and path not in {path_index, checksum_path}:
            files.append(json_file_record(path, output_root))
    write_json(
        path_index,
        {
            "files": files,
            "unity_exports": summary.get("unity_exports", []),
            "raw_files": summary.get("raw_files", []),
        },
    )
    lines = []
    for path in sorted(output_root.rglob("*")):
        if path.is_file() and path != checksum_path:
            lines.append(
                f"{sha256_file(path)}  {path.relative_to(output_root).as_posix()}"
            )
    checksum_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(lines)


def update_readme(output_root: Path, localization: dict[str, Any]) -> None:
    path = output_root / "README.md"
    if not path.is_file():
        LOG.warning("README does not exist; skipping localization summary")
        return
    text = path.read_text(encoding="utf-8")
    if "localization/string_tables" in text:
        return
    counts = localization["string_entry_counts"]
    lines = [
        "",
        "## Readable Addressables localization",
        "",
        "- `localization/string_tables/`: localized string entries keyed by the shared table IDs.",
        "- `localization/asset_tables/`: localized image/font asset references.",
        "- `localization/locales.json`: installed locale definitions.",
        f"- Locales exported: `{len(counts)}`; string entries exported: `{sum(counts.values())}`.",
        "",
    ]
    marker = "## Hard blockers"
    if marker not in text:
        LOG.warning(
            "README hard-blocker marker not found; skipping localization summary"
        )
        return
    text = text.replace(marker, "\n".join(lines) + marker, 1)
    path.write_text(text, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    source_root = args.source.expanduser().resolve()
    output_root = args.output.expanduser().resolve()
    addressables_root = source_root / "assets" / "aa" / "Android"
    if not addressables_root.is_dir():
        LOG.error("Addressables directory does not exist: %s", addressables_root)
        return 2
    if not (output_root / "reports" / "summary.json").is_file():
        LOG.error("existing extraction summary does not exist under %s", output_root)
        return 2

    try:
        import UnityPy  # type: ignore[import-not-found]
    except Exception as exc:
        LOG.error("could not import UnityPy: %s: %s", type(exc).__name__, exc)
        return 2

    shared_path = addressables_root / "localization-assets-shared_assets_all.bundle"
    if not shared_path.is_file():
        LOG.error("required shared localization bundle is missing: %s", shared_path)
        return 2
    shared_records = read_mono_behaviours(shared_path, UnityPy)
    shared_names = {
        "LocalizeImg Shared Data",
        "FontTable Shared Data",
        "LocalizeTable Shared Data",
    }
    shared_tables: dict[str, dict[str, Any]] = {}
    for name in sorted(shared_names):
        shared_tables[name] = shared_table_record(
            find_named_record(shared_records, name, shared_path), shared_path
        )

    output_localization = output_root / "localization"
    string_output = output_localization / "string_tables"
    asset_output = output_localization / "asset_tables"
    shared_output = output_localization / "shared"
    string_output.mkdir(parents=True, exist_ok=True)
    asset_output.mkdir(parents=True, exist_ok=True)
    shared_output.mkdir(parents=True, exist_ok=True)
    for name, table in sorted(shared_tables.items()):
        file_name = {
            "LocalizeImg Shared Data": "localize_img.json",
            "FontTable Shared Data": "font_table.json",
            "LocalizeTable Shared Data": "localize_table.json",
        }[name]
        write_json(shared_output / file_name, table)

    string_paths = sorted(addressables_root.glob("localization-string-tables-*.bundle"))
    if not string_paths:
        LOG.error("no localization string-table bundles found in %s", addressables_root)
        return 2
    string_tables: dict[str, dict[str, Any]] = {}
    failures: list[dict[str, Any]] = []
    for path in string_paths:
        try:
            records = read_mono_behaviours(path, UnityPy)
            if len(records) != 1:
                raise ValueError(
                    f"expected one string-table MonoBehaviour, found {len(records)}"
                )
            locale, table = localized_table_record(
                records[0], path, shared_tables["LocalizeTable Shared Data"]
            )
            if locale in string_tables:
                raise ValueError(f"duplicate string-table locale: {locale}")
            string_tables[locale] = table
            write_json(string_output / f"{locale}.json", table)
        except Exception as exc:
            failures.append(
                {
                    "stage": "string_table",
                    "source": path.name,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )

    asset_tables: dict[str, dict[str, Any]] = {}
    asset_paths = sorted(addressables_root.glob("localization-asset-tables-*.bundle"))
    for path in asset_paths:
        try:
            locale, table = asset_table_records(path, UnityPy, shared_tables)
            if locale in asset_tables:
                raise ValueError(f"duplicate asset-table locale: {locale}")
            asset_tables[locale] = table
            write_json(asset_output / f"{locale}.json", table)
        except Exception as exc:
            failures.append(
                {
                    "stage": "asset_table",
                    "source": path.name,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )

    locales_path = addressables_root / "localization-locales_assets_all.bundle"
    locales: list[dict[str, Any]] = []
    if locales_path.is_file():
        try:
            locale_records = read_mono_behaviours(locales_path, UnityPy)
            locales = sorted(
                [locale_record(record, locales_path) for record in locale_records],
                key=lambda item: (item["sort_order"], item["locale"]),
            )
        except Exception as exc:
            failures.append(
                {
                    "stage": "locales",
                    "source": locales_path.name,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
    else:
        failures.append(
            {
                "stage": "locales",
                "source": locales_path.name,
                "error": "missing locale bundle",
            }
        )
    write_json(output_localization / "locales.json", {"locales": locales})

    count_by_locale = {
        locale: table["entry_count"] for locale, table in sorted(string_tables.items())
    }
    missing_by_locale = {
        locale: len(table["missing_shared_ids"])
        for locale, table in sorted(string_tables.items())
        if table["missing_shared_ids"]
    }
    unused_by_locale = {
        locale: len(table["unused_shared_ids"])
        for locale, table in sorted(string_tables.items())
        if table["unused_shared_ids"]
    }
    summary = {
        "format_version": 1,
        "source_root": str(source_root),
        "addressables_root": str(addressables_root),
        "shared_table_counts": {
            name: table["entry_count"] for name, table in sorted(shared_tables.items())
        },
        "string_table_count": len(string_tables),
        "string_entry_counts": count_by_locale,
        "string_entry_total": sum(count_by_locale.values()),
        "asset_table_count": len(asset_tables),
        "locale_definition_count": len(locales),
        "missing_shared_ids_by_locale": missing_by_locale,
        "unused_shared_ids_by_locale": unused_by_locale,
        "failures": failures,
        "files": [],
    }
    if failures:
        write_json(output_localization / "failures.json", failures)
    manifest_path = output_localization / "summary.json"
    write_json(manifest_path, summary)
    generated_files = []
    for path in sorted(output_localization.rglob("*")):
        if path.is_file() and path != manifest_path:
            generated_files.append(json_file_record(path, output_root))
    summary["files"] = generated_files
    write_json(manifest_path, summary)
    # Include the manifest's final metadata in the parent extraction summary.
    parent_summary_path = output_root / "reports" / "summary.json"
    parent_summary = json.loads(parent_summary_path.read_text(encoding="utf-8"))
    parent_summary["localization"] = {
        "report": str(manifest_path.relative_to(output_root)),
        "report_size": manifest_path.stat().st_size,
        "report_sha256": sha256_file(manifest_path),
        "string_table_count": len(string_tables),
        "string_entry_total": sum(count_by_locale.values()),
        "asset_table_count": len(asset_tables),
        "locale_definition_count": len(locales),
        "failures": len(failures),
    }
    update_readme(output_root, summary)
    # Write once before indexing, then rewrite after the final non-checksum
    # count is known.  The index is rebuilt after that rewrite so its hashes
    # remain correct.
    write_json(parent_summary_path, parent_summary)
    path_index = output_root / "reports" / "path_index.json"
    checksum_path = output_root / "reports" / "sha256sums.txt"
    parent_summary["checksum_file_count"] = sum(
        1 for path in output_root.rglob("*") if path.is_file() and path != checksum_path
    )
    write_json(parent_summary_path, parent_summary)
    checksum_count = rebuild_indexes(output_root, parent_summary)
    expected_count = sum(
        1 for path in output_root.rglob("*") if path.is_file() and path != checksum_path
    )
    if checksum_count != expected_count:
        LOG.error(
            "checksum count mismatch: wrote %d, expected %d",
            checksum_count,
            expected_count,
        )
        return 1
    if failures:
        LOG.error("localization extraction completed with %d failures", len(failures))
        return 1
    LOG.info(
        "complete: %d locales, %d string entries, %d asset-table locales",
        len(string_tables),
        sum(count_by_locale.values()),
        len(asset_tables),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
