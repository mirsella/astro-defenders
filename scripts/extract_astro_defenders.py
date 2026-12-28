#!/usr/bin/env python3
"""Resumable, provenance-preserving Astro Defenders APK/XAPK extraction.

This script intentionally keeps the original package and split contents under
``work/source`` while writing browseable exports under ``work/public``.  Unity
serialized files are loaded one split group at a time with UnityPy's
``Environment.load_files``; the very large sharedassets1 group is never joined
with unrelated serialized files in the same Environment.

The APK's global-metadata.dat is LIKEY-protected and is copied verbatim, not
pretended to be ordinary IL2CPP metadata.  All failures are recorded in the
reports directory.  No remote request is made by this script unless an
explicit URL is supplied to ``download``.
"""

from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import json
import logging
import os
import re
import shutil
import struct
import subprocess
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, fields, is_dataclass
from enum import Enum
from pathlib import Path, PurePosixPath
from typing import Any, Iterable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zipfile import BadZipFile, ZipFile


ROOT = Path(__file__).resolve().parents[3]
DEFAULT_VENV = ROOT / ".venv-krb"
XAPK_DEFAULT = (
    Path.home() / "Downloads" / "Astro+Defenders+_+Capt.Couch_1.1.98_APKPure.xapk"
)
PACKAGE_SLUG = "astro-defenders"
LOG = logging.getLogger("astro-extract")

TEXT_SUFFIXES = {
    "",
    ".asset",
    ".bytes",
    ".cfg",
    ".config",
    ".csv",
    ".fnt",
    ".html",
    ".ini",
    ".json",
    ".md",
    ".properties",
    ".shader",
    ".strings",
    ".txt",
    ".xml",
    ".yaml",
    ".yml",
}
IMAGE_SUFFIXES = {".bmp", ".gif", ".jpeg", ".jpg", ".png", ".tga", ".webp"}
AUDIO_SUFFIXES = {".aac", ".aif", ".aiff", ".m4a", ".mp3", ".ogg", ".wav", ".wem"}
FONT_SUFFIXES = {".otf", ".ttf", ".ttc", ".woff", ".woff2"}
MODEL_SUFFIXES = {".fbx", ".glb", ".gltf", ".obj"}
VIDEO_SUFFIXES = {".m4v", ".mov", ".mp4", ".ogv", ".webm"}
SKIP_PACKAGE_TOP = {"META-INF"}
GOOGLE_API_KEY_RE = re.compile(r"AIza[0-9A-Za-z_-]+")
SLACK_WEBHOOK_RE = re.compile(
    r"https?://hooks\.slack\.com/services/[A-Za-z0-9+/=_-]+(?:/[A-Za-z0-9+/=_-]+){2}",
    re.I,
)
SLACK_WEBHOOK_BYTES_RE = re.compile(
    rb"https?://hooks\.slack\.com/services/[A-Za-z0-9+/=_-]+(?:/[A-Za-z0-9+/=_-]+){2}",
    re.I,
)
GOOGLE_API_KEY_BYTES_RE = re.compile(rb"AIza[0-9A-Za-z_-]+")
CREDENTIAL_ASSIGNMENT_RE = re.compile(
    r"(?i)(\b(?:token|secret|password|passwd|api[_-]?key|authorization)\s*[:=]\s*)([^\s,;\"']{6,})"
)
CREDENTIAL_ASSIGNMENT_BYTES_RE = re.compile(
    rb"(?i)(\b(?:token|secret|password|passwd|api[_-]?key|authorization)\s*[:=]\s*)([^\x00\s,;\"']{6,})"
)
URL_RE = re.compile(rb"https?://[^\x00\s\"'<>\\]{4,1024}", re.I)
HOST_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}(?=[:/\x00\s\"'<>])"
)

GENERIC_COMPONENT_TYPES = {
    "CanvasRenderer",
    "ParticleSystem",
    "ParticleSystemRenderer",
    "RectTransform",
    "Transform",
    "VFXManager",
}


def add_site_packages(venv: Path) -> None:
    for path in sorted(venv.glob("lib/python*/site-packages"), reverse=True):
        sys.path.insert(0, str(path))


def ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def redact(text: str) -> str:
    """Remove credential-like values from publishable text.

    The original APK and extracted source tree are never passed through this
    function. It is used for generated/public output only.
    """
    text = SLACK_WEBHOOK_RE.sub(
        "https://hooks.slack.com/services/[REDACTED_SLACK_WEBHOOK]", text
    )
    text = GOOGLE_API_KEY_RE.sub("[REDACTED_GOOGLE_API_KEY]", text)
    return CREDENTIAL_ASSIGNMENT_RE.sub(r"\1[REDACTED_CREDENTIAL]", text)


def _redacted_bytes(match: re.Match[bytes], label: bytes) -> bytes:
    replacement = b"[REDACTED_" + label + b"]"
    if len(replacement) < len(match.group(0)):
        replacement += b"_" * (len(match.group(0)) - len(replacement))
    return replacement


def redact_bytes(raw: bytes) -> bytes:
    """Redact credential-like byte strings without touching the source tree."""
    raw = SLACK_WEBHOOK_BYTES_RE.sub(
        lambda match: _redacted_bytes(match, b"SLACK_WEBHOOK"), raw
    )
    raw = GOOGLE_API_KEY_BYTES_RE.sub(
        lambda match: _redacted_bytes(match, b"GOOGLE_API_KEY"), raw
    )

    def assignment(match: re.Match[bytes]) -> bytes:
        prefix, value = match.groups()
        replacement = b"[REDACTED_CREDENTIAL]"
        if len(replacement) < len(value):
            replacement += b"_" * (len(value) - len(replacement))
        return prefix + replacement

    return CREDENTIAL_ASSIGNMENT_BYTES_RE.sub(assignment, raw)


def redaction_manifest_record(source: str, category: str) -> dict[str, str]:
    return {"category": category, "source": source}


def redact_json_value(value: Any) -> Any:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {str(key): redact_json_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [redact_json_value(item) for item in value]
    if isinstance(value, tuple):
        return [redact_json_value(item) for item in value]
    return value


def write_json(path: Path, value: Any) -> None:
    ensure_parent(path)
    path.write_text(
        json.dumps(
            redact_json_value(value), indent=2, sort_keys=True, ensure_ascii=False
        )
        + "\n",
        encoding="utf-8",
    )


def safe_part(value: str) -> str:
    value = value.replace("\\", "/")
    value = re.sub(r"[^A-Za-z0-9._@+=,()\[\] -]+", "_", value).strip(" .")
    return value or "unnamed"


def safe_rel(value: str) -> Path:
    parts = [
        safe_part(part)
        for part in value.replace("\\", "/").split("/")
        if part not in {"", "."}
    ]
    if any(part == ".." for part in parts):
        raise ValueError(f"unsafe relative path {value!r}")
    return Path(*parts) if parts else Path("unnamed")


def flat_name(value: str, prefix: str | None = None) -> str:
    parts = safe_rel(value).parts
    name = "__".join(parts) or "unnamed"
    return f"{safe_part(prefix)}__{name}" if prefix else name


def jsonable(value: Any, depth: int = 0) -> Any:
    if depth > 6:
        return repr(value)
    if value is None or isinstance(value, (bool, int, float, str)):
        return redact(value) if isinstance(value, str) else value
    if isinstance(value, Enum):
        return jsonable(value.value, depth + 1)
    if isinstance(value, (bytes, bytearray, memoryview)):
        raw = bytes(value)
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            return {"byte_length": len(raw)}
        return redact(text) if len(text) <= 8192 else {"byte_length": len(raw)}
    if isinstance(value, Path):
        return str(value)
    if is_dataclass(value) and not isinstance(value, type):
        return {
            item.name: jsonable(getattr(value, item.name), depth + 1)
            for item in fields(value)
            if not item.name.startswith("_")
        }
    if isinstance(value, dict):
        return {str(key): jsonable(item, depth + 1) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        if len(value) > 512:
            return {
                "item_count": len(value),
                "preview": [jsonable(x, depth + 1) for x in list(value)[:32]],
            }
        return [jsonable(item, depth + 1) for item in value]
    path_id = getattr(value, "path_id", None) or getattr(value, "m_PathID", None)
    file_id = getattr(value, "file_id", None) or getattr(value, "m_FileID", None)
    if path_id is not None or file_id is not None:
        return {"file_id": file_id, "path_id": path_id}
    if hasattr(value, "__dict__"):
        attributes = {
            key: jsonable(item, depth + 1)
            for key, item in vars(value).items()
            if not key.startswith("_")
        }
        if attributes:
            return attributes
    return repr(value)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def extract_zip(source: Path, target: Path) -> list[dict[str, Any]]:
    target.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, Any]] = []
    with ZipFile(source) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            destination = target / safe_rel(info.filename)
            ensure_parent(destination)
            if not destination.exists() or destination.stat().st_size != info.file_size:
                destination.write_bytes(archive.read(info))
            entries.append(
                {
                    "path": info.filename,
                    "size": info.file_size,
                    "crc32": f"{info.CRC:08x}",
                    "sha256": sha256_file(destination),
                }
            )
    return entries


def classify_raw(path: Path) -> str | None:
    suffix = path.suffix.lower()
    lower = path.as_posix().lower()
    if suffix in IMAGE_SUFFIXES:
        return "images"
    if suffix in AUDIO_SUFFIXES or "generatedsoundbanks" in lower or "/audio/" in lower:
        return "audio"
    if suffix in FONT_SUFFIXES:
        return "fonts"
    if suffix in VIDEO_SUFFIXES:
        return "video"
    if suffix in MODEL_SUFFIXES:
        return "models"
    if suffix in {".ktx", ".ktx2", ".dds", ".pvr", ".astc"}:
        return "textures"
    if suffix in TEXT_SUFFIXES and suffix:
        return "text"
    if (
        lower.endswith("/catalog.bin")
        or lower.endswith("/catalog.hash")
        or "/aa/" in lower
    ):
        return "configs"
    if lower.endswith("/androidmanifest.xml") or lower.endswith("/resources.arsc"):
        return "android"
    return None


def copy_raw_files(
    source_root: Path, output_root: Path, report: dict[str, Any], prefix: str
) -> None:
    copied = Counter()
    for source in sorted(item for item in source_root.rglob("*") if item.is_file()):
        rel = source.relative_to(source_root)
        if rel.parts and rel.parts[0] in SKIP_PACKAGE_TOP:
            continue
        bucket = classify_raw(rel)
        if bucket is None:
            continue
        destination = output_root / "raw" / bucket / flat_name(rel.as_posix(), prefix)
        try:
            raw = source.read_bytes()
            ensure_parent(destination)
            if source.suffix.lower() in TEXT_SUFFIXES:
                destination.write_text(
                    redact(raw.decode("utf-8", "replace")), encoding="utf-8"
                )
            else:
                destination.write_bytes(raw)
            copied[bucket] += 1
            report["raw_files"].append(
                {
                    "path": str(destination.relative_to(output_root)),
                    "source": str(source),
                    "bucket": bucket,
                    "size": len(raw),
                    "sha256": sha256_bytes(raw),
                }
            )
        except Exception as exc:
            report["failures"].append(
                {
                    "stage": "raw_copy",
                    "source": str(source),
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
    report["raw_counts"] = dict(copied)


def decode_text(raw: bytes) -> str | None:
    if b"\x00" in raw[:4096]:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        try:
            return raw.decode("latin-1")
        except UnicodeDecodeError:
            return None


def extract_urls(source_root: Path, output_root: Path, report: dict[str, Any]) -> None:
    locations: dict[str, list[str]] = defaultdict(list)
    hosts: dict[str, list[str]] = defaultdict(list)
    for source in sorted(item for item in source_root.rglob("*") if item.is_file()):
        try:
            raw = source.read_bytes()
        except OSError as exc:
            report["failures"].append(
                {
                    "stage": "url_scan",
                    "source": str(source),
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
            continue
        found = []
        for match in URL_RE.finditer(raw):
            url = redact(match.group().decode("utf-8", "replace")).rstrip(".,);]}\x00")
            if url not in found:
                found.append(url)
        text = decode_text(raw) or ""
        for host in HOST_RE.findall(text):
            if host not in hosts[host]:
                hosts[host].append(str(source))
        if found:
            locations[str(source)] = found
            for url in found:
                host = re.sub(r"^https?://", "", url).split("/", 1)[0].split(":", 1)[0]
                if str(source) not in hosts[host]:
                    hosts[host].append(str(source))
    payload = {
        "url_count": sum(len(urls) for urls in locations.values()),
        "file_count": len(locations),
        "urls_by_source": dict(sorted(locations.items())),
        "hosts": {host: sorted(paths) for host, paths in sorted(hosts.items())},
        "notes": [
            "URLs are static strings found in the installed package; generated URLs and authenticated runtime requests may not be visible."
        ],
    }
    write_json(output_root / "reports" / "urls.json", payload)
    report["url_count"] = payload["url_count"]
    report["host_count"] = len(hosts)


def close_generic_component_handles(report: dict[str, Any]) -> None:
    generic_state = report.get("generic_components")
    if not isinstance(generic_state, dict):
        return
    for key in ("json_handles", "raw_handles"):
        handles = generic_state.get(key, {})
        if isinstance(handles, dict):
            for handle in handles.values():
                handle.flush()
                handle.close()
    handle = generic_state.get("relationships_handle")
    if handle is not None:
        handle.flush()
        handle.close()
    report["generic_components"] = {
        "counts": dict(generic_state.get("counts", {})),
        "strict_typetree_failures": dict(generic_state.get("strict_failures", {})),
        "record_layout": "metadata/components/<type>.jsonl",
        "raw_layout": "recovered/components/<type>.raw.bin",
        "relationships": "metadata/relationships.jsonl",
    }


def parse_manifest(
    venv: Path, apk_path: Path, additional_apks: Iterable[Path] = ()
) -> tuple[str, dict[str, Any]]:
    add_site_packages(venv)
    try:
        from loguru import logger as loguru_logger

        loguru_logger.remove()
    except Exception:
        pass
    from androguard.core.apk import APK
    from androguard.core.axml import AXMLPrinter

    apk = APK(str(apk_path))
    xml = (
        AXMLPrinter(apk.get_file("AndroidManifest.xml"))
        .get_xml()
        .decode("utf-8", "replace")
    )
    native_code: set[str] = set()
    native_code_method = getattr(apk, "get_native_code", None)
    if callable(native_code_method):
        native_code.update(str(item) for item in native_code_method())  # type: ignore[call-arg]
    else:
        # Androguard 4.x removed get_native_code().  Derive the ABI list from
        # the APK's lib/ entries instead of failing an otherwise valid decode.
        LOG.warning(
            "Androguard APK has no get_native_code(); deriving ABI names from lib/"
        )
    for path in apk.get_files():
        parts = PurePosixPath(path).parts
        if path.startswith("lib/") and len(parts) >= 3:
            native_code.add(parts[1])
    # Android App Bundles commonly place native libraries in a config split,
    # not the base APK whose manifest is being decoded.  Include those splits
    # so the report describes the complete installed package.
    for additional_apk in additional_apks:
        try:
            with ZipFile(additional_apk) as archive:
                for path in archive.namelist():
                    parts = PurePosixPath(path).parts
                    if path.startswith("lib/") and len(parts) >= 3:
                        native_code.add(parts[1])
        except (OSError, BadZipFile) as exc:
            LOG.warning(
                "could not inspect native split %s: %s: %s",
                additional_apk,
                type(exc).__name__,
                exc,
            )
    uses_aidl_method = getattr(apk, "is_using_aidl", None)
    if callable(uses_aidl_method):
        uses_aidl = bool(uses_aidl_method())
    else:
        # This is an optional compatibility API and cannot be inferred safely
        # from the manifest alone.  Preserve that uncertainty explicitly.
        LOG.warning(
            "Androguard APK has no is_using_aidl(); recording uses_aidl as null"
        )
        uses_aidl = None
    metadata = {
        "package": apk.get_package(),
        "version_name": apk.get_androidversion_name(),
        "version_code": apk.get_androidversion_code(),
        "main_activity": apk.get_main_activity(),
        "min_sdk": apk.get_min_sdk_version(),
        "target_sdk": apk.get_target_sdk_version(),
        "permissions": sorted(apk.get_permissions()),
        "features": sorted(apk.get_features()),
        "activities": sorted(apk.get_activities()),
        "services": sorted(apk.get_services()),
        "receivers": sorted(apk.get_receivers()),
        "providers": sorted(apk.get_providers()),
        "native_code": sorted(native_code),
        "uses_aidl": uses_aidl,
    }
    return xml, metadata


def apk_inventory(apk_path: Path) -> list[dict[str, Any]]:
    with ZipFile(apk_path) as archive:
        return [
            {
                "path": info.filename,
                "size": info.file_size,
                "compressed_size": info.compress_size,
                "crc32": f"{info.CRC:08x}",
                "sha256": sha256_bytes(archive.read(info)),
            }
            for info in archive.infolist()
            if not info.is_dir()
        ]


def parse_il2cpp_metadata_header(path: Path) -> dict[str, Any]:
    raw = path.read_bytes()[:64]
    return {
        "size": path.stat().st_size,
        "sha256": sha256_file(path),
        "magic_hex": raw[:4].hex(),
        "magic_expected_hex": "af1bb1fa",
        "standard_il2cpp_header": raw[:4] == bytes.fromhex("af1bb1fa"),
        "version_u32_le": struct.unpack_from("<I", raw, 4)[0]
        if len(raw) >= 8
        else None,
        "observed_prefix_ascii": raw[:8].decode("ascii", "replace"),
        "protection": "LIKEY envelope; ordinary IL2CPP metadata parser cannot consume this file"
        if raw[:5] == b"LIKEY"
        else None,
    }


def run_command(command: list[str], cwd: Path | None = None) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            command,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            check=False,
        )
    except OSError as exc:
        return 127, f"{type(exc).__name__}: {exc}"
    return proc.returncode, proc.stdout


def export_native_metadata(
    package_root: Path,
    output_root: Path,
    config_apk: Path,
    base_apk: Path,
    venv: Path,
    report: dict[str, Any],
) -> None:
    native_root = output_root / "native"
    native_root.mkdir(parents=True, exist_ok=True)
    with ZipFile(config_apk) as archive:
        for info in archive.infolist():
            if info.filename.startswith("lib/") and info.filename.endswith(".so"):
                destination = native_root / safe_rel(info.filename)
                ensure_parent(destination)
                destination.write_bytes(archive.read(info))
                report["native_libs"].append(
                    {
                        "path": str(destination.relative_to(output_root)),
                        "source": info.filename,
                        "size": info.file_size,
                        "sha256": sha256_file(destination),
                    }
                )
    metadata_source = (
        package_root
        / "work"
        / "source"
        / "com.playhardlab.defenders"
        / "assets"
        / "bin"
        / "Data"
        / "Managed"
        / "Metadata"
        / "global-metadata.dat"
    )
    if metadata_source.exists():
        destination = output_root / "native" / "il2cpp" / "global-metadata.dat"
        ensure_parent(destination)
        shutil.copy2(metadata_source, destination)
        report["il2cpp_metadata"] = parse_il2cpp_metadata_header(destination)
    code, output = run_command(
        ["readelf", "-h", str(native_root / "lib" / "arm64-v8a" / "libil2cpp.so")]
    )
    (native_root / "il2cpp" / "readelf-header.txt").write_text(output, encoding="utf-8")
    report["readelf_returncode"] = code
    # Preserve raw symbol names, including the exported IL2CPP API.  This is
    # useful even when generated game method symbols are stripped.
    code, output = run_command(
        ["readelf", "-Ws", str(native_root / "lib" / "arm64-v8a" / "libil2cpp.so")]
    )
    (native_root / "il2cpp" / "readelf-symbols.txt").write_text(
        output, encoding="utf-8"
    )
    report["readelf_symbols_returncode"] = code
    code, output = run_command(
        [
            "strings",
            "-a",
            "-n",
            "5",
            str(native_root / "lib" / "arm64-v8a" / "libil2cpp.so"),
        ]
    )
    (native_root / "il2cpp" / "libil2cpp-strings.txt").write_text(
        output, encoding="utf-8"
    )
    report["native_string_returncode"] = code
    with ZipFile(base_apk) as archive:
        dex_root = output_root / "managed" / "dex"
        for info in archive.infolist():
            if info.filename.endswith(".dex"):
                destination = dex_root / safe_part(info.filename)
                ensure_parent(destination)
                destination.write_bytes(archive.read(info))
                report["dex_files"].append(
                    {
                        "path": str(destination.relative_to(output_root)),
                        "source": info.filename,
                        "size": info.file_size,
                        "sha256": sha256_file(destination),
                    }
                )


def write_typetree(
    obj: Any, destination: Path, report: dict[str, Any], source: str
) -> None:
    try:
        tree = obj.read_typetree()
    except Exception as exc:
        report["failures"].append(
            {
                "stage": "typetree",
                "source": source,
                "object_type": obj.type.name,
                "path_id": obj.path_id,
                "error": f"{type(exc).__name__}: {exc}",
            }
        )
        tree = None
    write_json(
        destination,
        {
            "object_type": obj.type.name,
            "path_id": obj.path_id,
            "name": getattr(obj, "peek_name", lambda: None)(),
            "asset_file": getattr(obj.assets_file, "name", None),
            "typetree": jsonable(tree),
        },
    )


def write_generic_component(
    obj: Any,
    group_name: str,
    container_paths: list[str],
    output_root: Path,
    source_files: list[Path],
    report: dict[str, Any],
    generic_state: dict[str, Any],
) -> tuple[Path, dict[str, Any]]:
    """Read/export a built-in component, retaining data even if a strict read fails."""
    tree = None
    tree_error = None
    try:
        tree = obj.read_typetree()
    except Exception as exc:
        tree_error = f"{type(exc).__name__}: {exc}"
        try:
            tree = obj.read_typetree(check_read=False)
        except Exception as relaxed_exc:
            tree_error = (
                f"strict={tree_error}; relaxed={type(relaxed_exc).__name__}: "
                f"{relaxed_exc}"
            )
    destination, payload = generic_component_export(
        obj,
        tree,
        group_name,
        container_paths,
        source_files,
        output_root,
        generic_state,
        tree_error,
    )
    if tree_error is not None:
        report["failures"].append(
            {
                "stage": "component_typetree",
                "source": f"{group_name}:{obj.type.name}:{obj.path_id}",
                "object_type": obj.type.name,
                "path_id": obj.path_id,
                "error": tree_error,
            }
        )
    return destination, payload


def recover_failed_object(
    obj: Any, group_name: str, output_root: Path, report: dict[str, Any]
) -> dict[str, Any]:
    """Preserve raw bytes and printable strings when UnityPy cannot export."""
    kind = safe_part(obj.type.name)
    asset_file = safe_part(getattr(obj.assets_file, "name", None) or group_name)
    base = (
        output_root
        / "recovered"
        / kind
        / f"{safe_part(group_name)}__{asset_file}__{kind}_{obj.path_id}"
    )
    result: dict[str, Any] = {}
    try:
        raw = bytes(obj.get_raw_data())
        raw_path = base.with_name(base.name + ".raw.bin")
        ensure_parent(raw_path)
        # Raw recovery files are public generated artifacts, not the source
        # package. Preserve their byte length while removing credential-like
        # strings found in serialized payloads.
        raw_path.write_bytes(redact_bytes(raw))
        result["raw"] = str(raw_path.relative_to(output_root))
        strings = []
        for match in re.finditer(rb"[ -~]{6,}", redact_bytes(raw)):
            value = redact(match.group().decode("ascii", "replace"))
            if value not in strings:
                strings.append(value)
        strings_path = base.with_name(base.name + ".strings.txt")
        strings_path.write_text(
            "\n".join(strings) + ("\n" if strings else ""), encoding="utf-8"
        )
        result["strings"] = str(strings_path.relative_to(output_root))
        result["string_count"] = len(strings)
        tree_path = base.with_name(base.name + ".typetree.json")
        write_typetree(
            obj, tree_path, report, f"{group_name}:{kind}:{obj.path_id}:recovery"
        )
        result["typetree"] = str(tree_path.relative_to(output_root))
        result["status"] = "raw+strings+type-only"
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
    return result


def claim(destination: Path, path_id: int) -> Path:
    if not destination.exists():
        return destination
    candidate = destination.with_name(
        f"{destination.stem}__{path_id}{destination.suffix}"
    )
    if not candidate.exists():
        return candidate
    counter = 2
    while True:
        candidate = destination.with_name(
            f"{destination.stem}__{path_id}__{counter}{destination.suffix}"
        )
        if not candidate.exists():
            return candidate
        counter += 1


def object_name(obj: Any) -> str:
    try:
        name = obj.peek_name()
    except Exception:
        name = None
    return safe_part(name or f"{obj.type.name}_{obj.path_id}")


def pointer_info(pointer: Any, obj: Any) -> dict[str, Any] | None:
    if pointer is None:
        return None
    file_id = int(getattr(pointer, "m_FileID", 0))
    path_id = int(getattr(pointer, "m_PathID", 0))
    external_path = None
    if file_id > 0:
        externals = getattr(obj.assets_file, "externals", [])
        if file_id - 1 < len(externals):
            external_path = str(getattr(externals[file_id - 1], "path", "")) or None
    return {
        "file_id": file_id,
        "path_id": path_id,
        "external_path": external_path,
    }


def collect_pptrs(value: Any, obj: Any, path: str = "") -> list[dict[str, Any]]:
    """Collect PPtr references from a decoded tree without inventing values."""
    references: list[dict[str, Any]] = []
    if isinstance(value, dict):
        if "m_FileID" in value and "m_PathID" in value:
            file_id = int(value.get("m_FileID", 0))
            path_id = int(value.get("m_PathID", 0))
            external_path = None
            if file_id > 0:
                externals = getattr(obj.assets_file, "externals", [])
                if file_id - 1 < len(externals):
                    external_path = (
                        str(getattr(externals[file_id - 1], "path", "")) or None
                    )
            references.append(
                {
                    "field_path": path,
                    "file_id": file_id,
                    "path_id": path_id,
                    "external_path": external_path,
                }
            )
        for key, item in value.items():
            child_path = f"{path}.{key}" if path else str(key)
            references.extend(collect_pptrs(item, obj, child_path))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            references.extend(collect_pptrs(item, obj, f"{path}[{index}]"))
    return references


def generic_component_export(
    obj: Any,
    data: Any,
    group_name: str,
    container_paths: list[str],
    source_files: list[Path],
    output_root: Path,
    generic_state: dict[str, Any],
    typetree_error: str | None = None,
) -> tuple[Path, dict[str, Any]]:
    """Append a built-in component to a structured JSONL/raw stream."""
    kind = obj.type.name
    destination = output_root / "metadata" / "components" / f"{safe_part(kind)}.jsonl"
    raw_path = output_root / "recovered" / "components" / f"{safe_part(kind)}.raw.bin"
    ensure_parent(destination)
    ensure_parent(raw_path)
    json_handles = generic_state.setdefault("json_handles", {})
    raw_handles = generic_state.setdefault("raw_handles", {})
    json_handle = json_handles.get(kind)
    if json_handle is None:
        json_handle = destination.open("w", encoding="utf-8")
        json_handles[kind] = json_handle
    raw_handle = raw_handles.get(kind)
    if raw_handle is None:
        raw_handle = raw_path.open("wb")
        raw_handles[kind] = raw_handle
    raw = bytes(obj.get_raw_data())
    raw_data = redact_bytes(raw)
    raw_offset = raw_handle.tell()
    raw_handle.write(raw_data)
    raw_handle.flush()
    tree = jsonable(data)
    payload = {
        "format_version": 1,
        "object_type": kind,
        "asset_file": getattr(obj.assets_file, "name", None),
        "source_group": group_name,
        "source_files": [str(path) for path in source_files],
        "path_id": obj.path_id,
        "byte_start": int(getattr(obj, "byte_start", 0)),
        "byte_size": int(getattr(obj, "byte_size", len(raw))),
        "container_paths": container_paths,
        "parameters": tree,
        "pptr_references": collect_pptrs(tree, obj),
        "raw": {
            "path": str(raw_path.relative_to(output_root)),
            "offset": raw_offset,
            "size": len(raw_data),
            "sha256": sha256_bytes(raw_data),
        },
    }
    if typetree_error is not None:
        payload["typetree_error"] = typetree_error
    json_handle.write(
        json.dumps(redact_json_value(payload), sort_keys=True, ensure_ascii=False)
        + "\n"
    )
    generic_state.setdefault("counts", Counter())[kind] += 1
    return destination, payload


def write_relationship_record(
    generic_state: dict[str, Any], output_root: Path, record: dict[str, Any]
) -> None:
    handle = generic_state.get("relationships_handle")
    if handle is None:
        relationship_path = output_root / "metadata" / "relationships.jsonl"
        ensure_parent(relationship_path)
        handle = relationship_path.open("w", encoding="utf-8")
        generic_state["relationships_handle"] = handle
    handle.write(
        json.dumps(redact_json_value(record), sort_keys=True, ensure_ascii=False) + "\n"
    )


def build_container_index(env: Any) -> dict[tuple[str, int], list[str]]:
    index: dict[tuple[str, int], list[str]] = defaultdict(list)
    try:
        for path, pointer in env.container.items():
            asset_file = getattr(pointer, "assets_file", None)
            asset_name = getattr(asset_file, "name", None)
            path_id = getattr(pointer, "path_id", None)
            if asset_name is not None and path_id is not None:
                index[(asset_name, path_id)].append(str(path))
    except Exception as exc:
        LOG.warning(
            "could not build Unity container index: %s: %s", type(exc).__name__, exc
        )
    return index


def object_container(
    container_index: dict[tuple[str, int], list[str]], obj: Any
) -> list[str]:
    return container_index.get((getattr(obj.assets_file, "name", ""), obj.path_id), [])


def export_unity_group(
    group_name: str,
    paths: list[Path],
    output_root: Path,
    report: dict[str, Any],
    unitypy: Any,
) -> None:
    started = time.monotonic()
    group_report: dict[str, Any] = {
        "group": group_name,
        "files": [str(p) for p in paths],
        "object_count": 0,
        "object_types": {},
        "exports": Counter(),
        "failures": [],
        "loaded_with": "UnityPy.Environment.load_files",
    }
    generic_state = report.setdefault("generic_components", {})
    try:
        env = unitypy.Environment(path=str(paths[0].parent))
        # Required by the extraction brief: load one split group/serialized
        # source per Environment, rather than loading the entire APK.
        env.load_files([str(path) for path in paths])
    except Exception as exc:
        group_report["failures"].append(
            {"stage": "unity_load", "error": f"{type(exc).__name__}: {exc}"}
        )
        report["failures"].extend(
            {"group": group_name, **failure} for failure in group_report["failures"]
        )
        report["groups"].append(group_report)
        return
    objects = list(env.objects)
    container_index = build_container_index(env)
    group_report["object_count"] = len(objects)
    group_report["object_types"] = dict(Counter(obj.type.name for obj in objects))
    for obj in objects:
        kind = obj.type.name
        name = object_name(obj)
        container_paths = object_container(container_index, obj)
        destination: Path | None = None
        try:
            if kind in GENERIC_COMPONENT_TYPES:
                destination, component_payload = write_generic_component(
                    obj,
                    group_name,
                    container_paths,
                    output_root,
                    paths,
                    report,
                    generic_state,
                )
                group_report["exports"][kind] += 1
                component_index = generic_state["counts"][kind] - 1
                report["unity_exports"].append(
                    {
                        "path": str(destination.relative_to(output_root)),
                        "group": group_name,
                        "object_type": kind,
                        "name": name,
                        "path_id": obj.path_id,
                        "asset_file": getattr(obj.assets_file, "name", None),
                        "container_paths": container_paths,
                        "record_index": component_index,
                        "raw": component_payload.get("raw"),
                    }
                )
                write_relationship_record(
                    generic_state,
                    output_root,
                    {
                        "format_version": 1,
                        "source_group": group_name,
                        "source_files": [str(path) for path in paths],
                        "asset_file": getattr(obj.assets_file, "name", None),
                        "path_id": obj.path_id,
                        "object_type": kind,
                        "container_paths": container_paths,
                        "pptr_references": component_payload.get("pptr_references", []),
                    },
                )
                continue
            data = obj.read()
            if kind in {"GameObject", "MonoBehaviour"}:
                relationship_tree = jsonable(data)
                write_relationship_record(
                    generic_state,
                    output_root,
                    {
                        "format_version": 1,
                        "source_group": group_name,
                        "source_files": [str(path) for path in paths],
                        "asset_file": getattr(obj.assets_file, "name", None),
                        "path_id": obj.path_id,
                        "object_type": kind,
                        "name": name,
                        "container_paths": container_paths,
                        "pptr_references": collect_pptrs(relationship_tree, obj),
                    },
                )
            if kind in {"Texture2D", "Sprite"}:
                image = getattr(data, "image", None)
                if image is None:
                    raise ValueError("UnityPy returned no image")
                bucket = "sprites" if kind == "Sprite" else "textures"
                destination = claim(
                    output_root / bucket / f"{safe_part(group_name)}__{name}.png",
                    obj.path_id,
                )
                ensure_parent(destination)
                image.save(destination)
            elif kind == "AudioClip":
                samples = getattr(data, "samples", {}) or {}
                if not samples:
                    raise ValueError("AudioClip has no decoded samples")
                for sample_name, sample_data in samples.items():
                    suffix = Path(str(sample_name)).suffix or ".bin"
                    destination = claim(
                        output_root
                        / "audio"
                        / f"{safe_part(group_name)}__{name}{suffix}",
                        obj.path_id,
                    )
                    ensure_parent(destination)
                    destination.write_bytes(bytes(sample_data))
            elif kind == "Font":
                raw = bytes(getattr(data, "m_FontData", b"") or b"")
                if raw:
                    suffix = ".otf" if raw.startswith(b"OTTO") else ".ttf"
                    destination = claim(
                        output_root
                        / "fonts"
                        / f"{safe_part(group_name)}__{name}{suffix}",
                        obj.path_id,
                    )
                    ensure_parent(destination)
                    destination.write_bytes(raw)
                else:
                    raise ValueError("Font has no m_FontData")
            elif kind == "Mesh":
                exported = data.export()
                if exported:
                    destination = claim(
                        output_root / "models" / f"{safe_part(group_name)}__{name}.obj",
                        obj.path_id,
                    )
                    ensure_parent(destination)
                    destination.write_text(redact(exported), encoding="utf-8")
                else:
                    raise ValueError("Mesh export returned empty data")
            elif kind == "Shader":
                exported = data.export()
                if exported:
                    destination = claim(
                        output_root
                        / "shaders"
                        / f"{safe_part(group_name)}__{name}.shader",
                        obj.path_id,
                    )
                    ensure_parent(destination)
                    destination.write_text(redact(exported), encoding="utf-8")
                else:
                    raise ValueError("Shader export returned empty data")
            elif kind == "Material":
                destination = claim(
                    output_root / "materials" / f"{safe_part(group_name)}__{name}.json",
                    obj.path_id,
                )
                write_json(
                    destination,
                    {
                        "name": getattr(data, "m_Name", None),
                        "shader": jsonable(getattr(data, "m_Shader", None)),
                        "saved_properties": jsonable(
                            getattr(data, "m_SavedProperties", None)
                        ),
                        "container_paths": container_paths,
                        "path_id": obj.path_id,
                    },
                )
            elif kind == "TextAsset":
                script = getattr(data, "m_Script", None)
                if script is None:
                    script = getattr(data, "script", None)
                if script is None:
                    raise ValueError("TextAsset has no script payload")
                destination = claim(
                    output_root / "text" / f"{safe_part(group_name)}__{name}.txt",
                    obj.path_id,
                )
                ensure_parent(destination)
                if isinstance(script, str):
                    destination.write_text(redact(script), encoding="utf-8")
                else:
                    destination.write_bytes(bytes(script))
                write_typetree(
                    obj,
                    destination.with_suffix(".typetree.json"),
                    report,
                    f"{group_name}:{kind}:{obj.path_id}",
                )
            elif kind in {
                "MonoBehaviour",
                "GameObject",
                "AnimationClip",
                "AnimatorController",
                "AnimatorOverrideController",
                "Avatar",
                "AvatarMask",
                "ComputeShader",
                "Cubemap",
                "LightingSettings",
                "RenderTexture",
                "ShaderVariantCollection",
                "SpriteAtlas",
            }:
                bucket = {
                    "TextAsset": "text",
                    "MonoBehaviour": "metadata/monobehaviours",
                    "GameObject": "metadata/prefabs",
                    "AnimationClip": "metadata/animations",
                    "AnimatorController": "metadata/animators",
                    "AnimatorOverrideController": "metadata/animators",
                    "Avatar": "metadata/avatars",
                    "AvatarMask": "metadata/avatars",
                    "ComputeShader": "metadata/shaders",
                    "Cubemap": "metadata/cubemaps",
                    "LightingSettings": "metadata/typetrees",
                    "RenderTexture": "metadata/typetrees",
                    "ShaderVariantCollection": "metadata/shaders",
                    "SpriteAtlas": "metadata/atlases",
                }[kind]
                destination = claim(
                    output_root / bucket / f"{safe_part(group_name)}__{name}.json",
                    obj.path_id,
                )
                write_typetree(
                    obj, destination, report, f"{group_name}:{kind}:{obj.path_id}"
                )
            else:
                continue
            group_report["exports"][kind] += 1
            report["unity_exports"].append(
                {
                    "path": str(destination.relative_to(output_root))
                    if destination is not None
                    else None,
                    "group": group_name,
                    "object_type": kind,
                    "name": name,
                    "path_id": obj.path_id,
                    "asset_file": getattr(obj.assets_file, "name", None),
                    "container_paths": container_paths,
                    "sha256": sha256_file(destination)
                    if destination is not None and destination.exists()
                    else None,
                }
            )
        except Exception as exc:
            recovery = recover_failed_object(obj, group_name, output_root, report)
            group_report["failures"].append(
                {
                    "stage": "unity_export",
                    "object_type": kind,
                    "name": name,
                    "path_id": obj.path_id,
                    "asset_file": getattr(obj.assets_file, "name", None),
                    "container_paths": container_paths,
                    "error": f"{type(exc).__name__}: {exc}",
                    "recovery": recovery,
                }
            )
            report["failures"].append(
                {"group": group_name, **group_report["failures"][-1]}
            )
    group_report["exports"] = dict(group_report["exports"])
    group_report["elapsed_seconds"] = round(time.monotonic() - started, 3)
    report["groups"].append(group_report)


def discover_unity_groups(source_root: Path) -> list[tuple[str, list[Path]]]:
    data_root = source_root / "assets" / "bin" / "Data"
    groups: dict[str, list[Path]] = defaultdict(list)
    for path in sorted(data_root.iterdir() if data_root.exists() else []):
        if not path.is_file():
            continue
        match = re.match(r"(.+?)\.split\d+$", path.name)
        if match:
            groups[match.group(1)].append(path)
        elif path.suffix in {
            ".assets",
            ".bundle",
            ".resource",
            ".resS",
        } or path.name in {
            "globalgamemanagers",
            "level0",
            "level1",
            "level2",
            "level3",
            "level4",
            "unity_builtin_extra",
            "unity default resources",
        }:
            groups[path.name].append(path)
        elif path.suffix == "" and path.name != "unity_app_guid":
            # Unity also stores standalone serialized files under hash-like
            # names with no extension. Keep every one as its own load group.
            groups[path.name].append(path)
    return [(name, sorted(paths)) for name, paths in sorted(groups.items())]


def extract_addressables(
    output_root: Path, source_root: Path, report: dict[str, Any], venv: Path
) -> None:
    catalog = source_root / "assets" / "aa" / "catalog.bin"
    if not catalog.exists():
        report["failures"].append({"stage": "catalog", "error": f"missing {catalog}"})
        return
    ensure_parent(output_root / "addressables" / "catalog.bin")
    shutil.copy2(catalog, output_root / "addressables" / "catalog.bin")
    for rel in [
        "assets/aa/catalog.hash",
        "assets/aa/Android/catalog_1.1.98.hash",
        "assets/aa/settings.json",
        "assets/aa/AddressablesLink/link.xml",
    ]:
        source = source_root / rel
        if source.exists():
            destination = (
                output_root / "addressables" / safe_rel(rel.removeprefix("assets/aa/"))
            )
            ensure_parent(destination)
            shutil.copy2(source, destination)
    add_site_packages(venv)
    try:
        import addressablestools

        parsed = addressablestools.parse_binary(catalog.read_bytes())

        def location_reference(location: Any) -> dict[str, Any]:
            return {
                "internal_id": location.internal_id,
                "primary_key": location.primary_key,
                "provider_id": location.provider_id,
                "type": jsonable(location.type),
            }

        locations = []
        provider_counts = Counter()
        for key, values in parsed.resources.items():
            for location in values:
                provider_counts[location.provider_id] += 1
                data = jsonable(location.data)
                locations.append(
                    {
                        "key": jsonable(key),
                        "internal_id": location.internal_id,
                        "provider_id": location.provider_id,
                        "dependency_key": jsonable(location.dependency_key),
                        "dependencies": [
                            location_reference(dependency)
                            for dependency in location.dependencies or []
                        ],
                        "primary_key": location.primary_key,
                        "type": jsonable(location.type),
                        "data": data,
                        "hash_code": location.hash_code,
                        "dependency_hash_code": location.dependency_hash_code,
                    }
                )
        local_payloads = sorted(
            {
                str(Path(str(location.internal_id).split("/Android/", 1)[-1]).name)
                for values in parsed.resources.values()
                for location in values
                if "{UnityEngine.AddressableAssets.Addressables.RuntimePath}"
                in str(location.internal_id)
                and str(location.internal_id).endswith(".bundle")
                and "/Android/" in str(location.internal_id)
            }
        )
        payload = {
            "version": parsed.version,
            "locator_id": parsed.locator_id,
            "build_result_hash": parsed.build_result_hash,
            "key_count": len(parsed.resources),
            "location_count": len(locations),
            "provider_counts": dict(provider_counts),
            "local_payload_count": len(local_payloads),
            "local_payloads": local_payloads,
            "remote_hash_path": "Android/catalog_1.1.98.hash",
            "startup_catalog_update_disabled": True,
            "locations": locations,
        }
        write_json(output_root / "addressables" / "catalog.json", payload)
        report["addressables"] = {
            "catalog_size": catalog.stat().st_size,
            "key_count": len(parsed.resources),
            "location_count": len(locations),
            "provider_counts": dict(provider_counts),
            "local_payload_count": len(local_payloads),
            "local_payloads": local_payloads,
            "remote_hash_path": "Android/catalog_1.1.98.hash",
            "startup_catalog_update_disabled": True,
            "build_result_hash": parsed.build_result_hash,
        }
    except Exception as exc:
        report["failures"].append(
            {"stage": "catalog_parse", "error": f"{type(exc).__name__}: {exc}"}
        )


def write_checksums(root: Path) -> int:
    checksum_path = root / "reports" / "sha256sums.txt"
    lines = []
    for path in sorted(
        item for item in root.rglob("*") if item.is_file() and item != checksum_path
    ):
        lines.append(f"{sha256_file(path)}  {path.relative_to(root).as_posix()}")
    checksum_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(lines)


def checksum_file_count(root: Path) -> int:
    checksum_path = root / "reports" / "sha256sums.txt"
    return sum(
        1 for path in root.rglob("*") if path.is_file() and path != checksum_path
    )


def build_readme(summary: dict[str, Any]) -> str:
    exports = Counter()
    for item in summary.get("unity_exports", []):
        exports[item["object_type"]] += 1
    raw = summary.get("raw_counts", {})
    unity_groups = summary.get("groups", [])
    return "\n".join(
        [
            "# Astro Defenders extraction",
            "",
            "Source: `Astro+Defenders+_+Capt.Couch_1.1.98_APKPure.xapk` (APKPure XAPK v2).",
            "",
            "## Scope",
            "",
            "- Package: `com.playhardlab.defenders`",
            "- Version: `1.1.98` (version code `298`)",
            "- Unity: `6000.3.9f1_7a9955a4f2fa`",
            "- Source package/splits: `../../inputs/packages/` and `../source/`",
            "- Unity groups are loaded individually with `UnityPy.Environment.load_files()`.",
            "",
            "## Browse layout",
            "",
            "- `sprites/`, `textures/`, `audio/`, `fonts/`, `models/`, `materials/`, `shaders/`: decoded Unity exports",
            "- `metadata/`: typetree JSON for scenes, prefabs, MonoBehaviours, animation, atlas and related objects",
            "- `metadata/components/`: generic Unity Transform, RectTransform, ParticleSystem, ParticleSystemRenderer and CanvasRenderer records as JSONL",
            "- `metadata/relationships.jsonl`: component/container/PPtr relationships for reconstruction",
            "- `recovered/components/`: raw component byte streams with JSONL offsets",
            "- `raw/`: copied Android/package media, text and configs",
            "- `addressables/`: raw and parsed local Addressables catalogs",
            "- `native/`: native libraries, exported symbols/strings, and verbatim IL2CPP metadata",
            "- `managed/dex/`: raw DEX files from the base APK",
            "- `reports/`: inventories, counts, URLs/hosts, failures, provenance and checksums",
            "",
            "## Counts",
            "",
            *[
                f"- Unity `{kind}` exports: `{count}`"
                for kind, count in sorted(exports.items())
            ],
            *[
                f"- Raw `{kind}` files: `{count}`"
                for kind, count in sorted(raw.items())
            ],
            f"- Unity groups discovered: `{len(unity_groups)}`",
            f"- Unity objects seen: `{sum(group.get('object_count', 0) for group in unity_groups)}`",
            f"- Native libraries preserved: `{len(summary.get('native_libs', []))}`; raw DEX files preserved: `{len(summary.get('dex_files', []))}`",
            f"- Recorded failures: `{len(summary.get('failures', []))}`",
            "- Export status: decoded exports are distinct from raw/type-only recovery; skipped means no generated record, and encrypted means payload bytes were preserved without decoding.",
            "",
            "## Hard blockers",
            "",
            "- `global-metadata.dat` begins with `LIKEY`, not the standard IL2CPP magic `AF 1B B1 FA`; it is preserved verbatim and not fabricated into decoded managed symbols.",
            "- Addressables contains 23 local payload bundles. The remote hash path is `Android/catalog_1.1.98.hash`; `m_DisableCatalogUpdateOnStart` is `true`, so startup catalog updates are disabled and no remote content was fetched.",
            "- Compiled native code is preserved and symbol/string inventories are generated, but no unauthorized runtime bypass or anti-cheat decryption was attempted.",
            "- A credential-like value was redacted from generated public outputs; see `reports/redaction_manifest.json`. Upstream credential rotation is advised.",
            "",
            "See `reports/summary.json`, `reports/failures.json`, `reports/urls.json`, `reports/apk_inventory.json`, `reports/path_index.json`, and `reports/sha256sums.txt` for provenance.",
            "",
        ]
    )


def redact_public_outputs(output_root: Path) -> list[dict[str, str]]:
    """Redact credential-like bytes from every generated public artifact."""
    records: list[dict[str, str]] = []
    excluded = {
        output_root / "reports" / "sha256sums.txt",
        output_root / "reports" / "redaction_manifest.json",
    }
    for path in sorted(output_root.rglob("*")):
        if not path.is_file() or path in excluded:
            continue
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        redacted = redact_bytes(raw)
        if redacted != raw:
            path.write_bytes(redacted)
        if SLACK_WEBHOOK_BYTES_RE.search(raw):
            records.append(
                redaction_manifest_record(
                    path.relative_to(output_root).as_posix(), "slack_webhook"
                )
            )
        if GOOGLE_API_KEY_BYTES_RE.search(raw):
            records.append(
                redaction_manifest_record(
                    path.relative_to(output_root).as_posix(), "google_api_key"
                )
            )
        if CREDENTIAL_ASSIGNMENT_BYTES_RE.search(raw):
            records.append(
                redaction_manifest_record(
                    path.relative_to(output_root).as_posix(), "credential_assignment"
                )
            )
    return sorted(records, key=lambda item: (item["category"], item["source"]))


def build_redaction_manifest(
    output_root: Path, report: dict[str, Any], records: list[dict[str, str]]
) -> dict[str, Any]:
    existing = redact_public_outputs(output_root)
    merged = {(item["category"], item["source"]): item for item in records + existing}
    return {
        "format_version": 1,
        "redaction_policy": "credential-like values are redacted from generated/public outputs; original APK/raw package is unchanged",
        "records": [
            merged[key] for key in sorted(merged, key=lambda item: (item[0], item[1]))
        ],
        "upstream_credential_rotation_advised": True,
        "secret_values_included": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--xapk", type=Path, default=XAPK_DEFAULT)
    parser.add_argument("--app-root", type=Path, default=ROOT / "apps" / PACKAGE_SLUG)
    parser.add_argument("--venv", type=Path, default=DEFAULT_VENV)
    parser.add_argument(
        "--keep", action="store_true", help="reuse source and existing public output"
    )
    parser.add_argument("--skip-unity", action="store_true")
    parser.add_argument("--skip-native", action="store_true")
    parser.add_argument("--skip-addressables", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    xapk = args.xapk.expanduser().resolve()
    app_root = args.app_root.expanduser().resolve()
    package_root = app_root / "inputs" / "packages"
    source_root = app_root / "work" / "source"
    output_root = app_root / "work" / "public"
    if not xapk.exists():
        LOG.error("XAPK does not exist: %s", xapk)
        return 2
    package_root.mkdir(parents=True, exist_ok=True)
    source_root.mkdir(parents=True, exist_ok=True)
    if not args.keep and output_root.exists():
        shutil.rmtree(output_root)
    output_root.mkdir(parents=True, exist_ok=True)
    # These reports are rebuilt at the end.  Remove stale copies so --keep does
    # not accidentally index or checksum files from a previous run.
    for generated_report in (
        output_root / "README.md",
        output_root / "reports" / "failures.json",
        output_root / "reports" / "path_index.json",
        output_root / "reports" / "sha256sums.txt",
        output_root / "reports" / "summary.json",
        output_root / "reports" / "redaction_manifest.json",
    ):
        generated_report.unlink(missing_ok=True)
    copied_xapk = package_root / xapk.name
    if not copied_xapk.exists() or copied_xapk.stat().st_size != xapk.stat().st_size:
        shutil.copy2(xapk, copied_xapk)
    manifest: dict[str, Any]
    with ZipFile(xapk) as archive:
        manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
        for split in manifest.get("split_apks", []):
            name = split["file"]
            destination = package_root / name
            if (
                not destination.exists()
                or destination.stat().st_size != archive.getinfo(name).file_size
            ):
                destination.write_bytes(archive.read(name))
    write_json(package_root / "manifest.json", manifest)
    split_paths = {path.stem: path for path in package_root.glob("*.apk")}
    source_entries = {}
    for split_name, split_path in sorted(split_paths.items()):
        target = source_root / split_name
        if not args.keep or not target.exists():
            if target.exists():
                shutil.rmtree(target)
            LOG.info("extracting %s", split_path.name)
            source_entries[split_name] = extract_zip(split_path, target)
        else:
            source_entries[split_name] = apk_inventory(split_path)
    base_apk = split_paths.get("com.playhardlab.defenders") or next(
        path for name, path in split_paths.items() if "defenders" in name
    )
    config_apk = split_paths.get("config.arm64_v8a") or next(
        path for name, path in split_paths.items() if "config" in name
    )
    report: dict[str, Any] = {
        "app_slug": PACKAGE_SLUG,
        "source_xapk": str(xapk),
        "package_root": str(app_root),
        "xapk_manifest": manifest,
        "source_splits": {
            key: {
                "file_count": len(value),
                "size": split_paths[key].stat().st_size,
                "sha256": sha256_file(split_paths[key]),
            }
            for key, value in source_entries.items()
        },
        "failures": [],
        "raw_files": [],
        "unity_exports": [],
        "groups": [],
        "native_libs": [],
        "dex_files": [],
    }
    try:
        xml, android_metadata = parse_manifest(args.venv, base_apk, (config_apk,))
        (output_root / "android").mkdir(parents=True, exist_ok=True)
        (output_root / "android" / "AndroidManifest.xml").write_text(
            xml, encoding="utf-8"
        )
        report["android_manifest"] = android_metadata
    except Exception as exc:
        report["failures"].append(
            {"stage": "manifest_decode", "error": f"{type(exc).__name__}: {exc}"}
        )
    write_json(
        output_root / "reports" / "apk_inventory.json",
        {
            "xapk": apk_inventory(copied_xapk),
            "splits": {name: apk_inventory(path) for name, path in split_paths.items()},
        },
    )
    copy_raw_files(source_root, output_root, report, "base")
    extract_urls(source_root, output_root, report)
    # Redact package-derived public files immediately; source remains intact.
    redaction_records = redact_public_outputs(output_root)
    # Save a complete native/raw package inventory in the public reports before
    # doing any potentially expensive Unity parsing.
    if not args.skip_native:
        try:
            export_native_metadata(
                app_root, output_root, config_apk, base_apk, args.venv, report
            )
        except Exception as exc:
            report["failures"].append(
                {"stage": "native", "error": f"{type(exc).__name__}: {exc}"}
            )
    if not args.skip_addressables:
        extract_addressables(
            output_root, source_root / "com.playhardlab.defenders", report, args.venv
        )
    if not args.skip_unity:
        try:
            add_site_packages(args.venv)
            import UnityPy

            unity_source = source_root / "com.playhardlab.defenders"
            for group_name, paths in discover_unity_groups(unity_source):
                LOG.info("Unity group %s (%d files)", group_name, len(paths))
                export_unity_group(group_name, paths, output_root, report, UnityPy)
            report["unitypy_version"] = getattr(UnityPy, "__version__", None)
        except Exception as exc:
            report["failures"].append(
                {"stage": "unity", "error": f"{type(exc).__name__}: {exc}"}
            )
    close_generic_component_handles(report)
    redaction_manifest = build_redaction_manifest(
        output_root, report, redaction_records
    )
    write_json(output_root / "reports" / "redaction_manifest.json", redaction_manifest)
    report["redaction"] = {
        "manifest": "reports/redaction_manifest.json",
        "record_count": len(redaction_manifest["records"]),
        "secret_scan_status": "generated outputs redacted; values not included",
    }
    # Build the user-facing reports only after all extraction stages have run.
    # This keeps --keep repairs from leaving a summary that describes a
    # deliberately skipped stage as though it had produced no results.
    write_json(output_root / "reports" / "failures.json", report["failures"])
    (output_root / "README.md").write_text(build_readme(report), encoding="utf-8")
    # The summary is final before the index is generated.  The index itself is
    # intentionally not self-indexed to avoid a checksum fixed-point;
    # sha256sums.txt covers the complete non-checksum set.
    report["checksum_file_count"] = checksum_file_count(output_root) + 2
    write_json(output_root / "reports" / "summary.json", report)
    path_index = []
    for path in sorted(item for item in output_root.rglob("*") if item.is_file()):
        path_index.append(
            {
                "path": path.relative_to(output_root).as_posix(),
                "size": path.stat().st_size,
                "sha256": sha256_file(path),
            }
        )
    write_json(
        output_root / "reports" / "path_index.json",
        {
            "files": path_index,
            "unity_exports": report["unity_exports"],
            "raw_files": report["raw_files"],
        },
    )
    write_checksums(output_root)
    LOG.info(
        "complete: %d Unity exports, %d failures",
        len(report["unity_exports"]),
        len(report["failures"]),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
