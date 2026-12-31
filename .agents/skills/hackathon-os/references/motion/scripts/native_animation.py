#!/usr/bin/env python3
"""Experimental, standard-library-only PowerPoint animation CLI.

This program reads the fade and fly timing fragments from slides 2 and 3 of a
template deck, then injects a new p:timing element into one unanimated slide.
It never serializes the original slide XML: only the inserted fragment is
serialized, and all other ZIP member payloads are copied byte-for-byte.
"""

import argparse
import copy
from html import unescape
import hashlib
import json
import os
import posixpath
import re
import sys
import tempfile
import zipfile
import zlib
import struct
import pyexpat
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import unquote
from contextlib import contextmanager


P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
P = "{" + P_NS + "}"
R_ID = "{" + R_NS + "}id"
SLIDE_REL_TYPES = {
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide",
    "http://purl.oclc.org/ooxml/officeDocument/relationships/slide",
}
ANIMATION_TAGS = {
    P + "timing",
    P + "anim",
    P + "animEffect",
    P + "animMotion",
    P + "animRot",
    P + "animClr",
    P + "set",
    P + "cmd",
}
XML_DECL_ENCODING = re.compile(br"<\?xml[^>]*\bencoding\s*=\s*['\"]([^'\"]+)['\"]", re.I)
TAG_NAME = re.compile(br"^</?([A-Za-z_][A-Za-z0-9_.:-]*)")
ATTR = re.compile(br"\s+([A-Za-z_][A-Za-z0-9_.:-]*)\s*=\s*(?:\"([^\"]*)\"|'([^']*)')")
DEFAULT_TEMPLATE_PATH = Path(__file__).with_name("animation-templates.pptx")
BUILTIN_TEMPLATE_SHA256 = "0ebddb9520fabec639f8a4892cad8132009419dd00ac1d6de3554b4bde4b4e8d"
MIN_EXPAT_VERSION = (2, 6, 0)
MAX_XML_BYTES = 64 * 1024 * 1024
MAX_XML_ELEMENTS = 250_000
MAX_XML_DEPTH = 256
MAX_TEMPLATE_ARCHIVE_BYTES = 4 * 1024 * 1024
MAX_ARCHIVE_BYTES = 512 * 1024 * 1024
MAX_PART_BYTES = 256 * 1024 * 1024
MAX_TOTAL_UNCOMPRESSED_BYTES = 1024 * 1024 * 1024
MAX_PACKAGE_PARTS = 10000
MAX_ANIMATED_SHAPES = 256
MAX_DURATION_MS = 60000
MAX_OUTPUT_ARCHIVE_BYTES = 1024 * 1024 * 1024
MAX_CENTRAL_DIRECTORY_BYTES = 16 * 1024 * 1024
MAX_ZIP_COMMENT_BYTES = 65_535
COPY_CHUNK_BYTES = 1024 * 1024


class AnimationError(Exception):
    """A safe, user-correctable error for this experimental CLI."""


def q(local_name):
    return P + local_name


def _require_safe_expat(version=None):
    version = pyexpat.EXPAT_VERSION if version is None else version
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", str(version))
    if match is None:
        raise AnimationError("Could not determine Expat version; Expat 2.6.0 or newer is required")
    parsed = tuple(int(part) for part in match.groups())
    if parsed < MIN_EXPAT_VERSION:
        found = ".".join(map(str, parsed))
        raise AnimationError(
            "Expat 2.6.0 or newer is required for safe XML parsing; found " + found
        )


def _reject_dtd(data, member):
    # XML in an OOXML package should use UTF-8 or UTF-16. Sniff their BOM / XML
    # signatures and reject unusual declared encodings before handing bytes to
    # Expat, so a DTD cannot hide in another byte representation.
    if data.startswith(b"\x00\x00\xfe\xff"):
        encoding = "utf-32"
    elif data.startswith(b"\xff\xfe\x00\x00"):
        encoding = "utf-32"
    elif data.startswith(b"\xef\xbb\xbf"):
        encoding = "utf-8-sig"
    elif data.startswith((b"\xfe\xff", b"\xff\xfe")):
        encoding = "utf-16"
    elif data.startswith(b"\x00\x00\x00<"):
        encoding = "utf-32-be"
    elif data.startswith(b"<\x00\x00\x00"):
        encoding = "utf-32-le"
    elif data.startswith(b"\x00<\x00?"):
        encoding = "utf-16-be"
    elif data.startswith(b"<\x00?\x00"):
        encoding = "utf-16-le"
    else:
        encoding = "utf-8"

    try:
        decoded = data.decode(encoding)
    except (UnicodeDecodeError, LookupError) as exc:
        raise AnimationError("Unsupported or invalid XML encoding in PPTX part: " + member) from exc

    declaration = re.match(r"\s*<\?xml\s+[^?]*\bencoding\s*=\s*['\"]([^'\"]+)['\"]", decoded, re.I)
    if declaration:
        declared = declaration.group(1).lower().replace("_", "-")
        allowed = {"utf-8", "utf8", "utf-16", "utf-16le", "utf-16-be", "utf-16be", "utf-16-le",
                   "utf-32", "utf-32le", "utf-32-be", "utf-32be", "utf-32-le"}
        if declared not in allowed:
            raise AnimationError("Unsupported XML encoding in PPTX part: " + member)
        if declared.startswith("utf-8") and encoding not in ("utf-8", "utf-8-sig"):
            raise AnimationError("XML encoding declaration does not match bytes: " + member)
        if declared.startswith("utf-16") and not encoding.startswith("utf-16") and encoding != "utf-16":
            raise AnimationError("XML encoding declaration does not match bytes: " + member)
        if declared.startswith("utf-32") and not encoding.startswith("utf-32") and encoding != "utf-32":
            raise AnimationError("XML encoding declaration does not match bytes: " + member)

    if "<!DOCTYPE" in decoded or "<!ENTITY" in decoded:
        raise AnimationError("DTD and entity declarations are not supported: " + member)


def _parse_xml_data(data, member):
    _require_safe_expat()
    _reject_dtd(data, member)
    _preflight_xml_structure(data, member)
    try:
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise AnimationError("Invalid XML in PPTX part: " + member) from exc
    except (ValueError, LookupError) as exc:
        raise AnimationError("Could not parse XML in PPTX part: " + member) from exc


def _preflight_xml_structure(data, member):
    """Count XML elements and nesting without constructing an ElementTree."""
    parser = pyexpat.ParserCreate()
    state = {"elements": 0, "depth": 0}

    def on_start(_name, _attrs):
        state["elements"] += 1
        state["depth"] += 1
        if state["elements"] > MAX_XML_ELEMENTS:
            raise AnimationError(
                "XML element count exceeds the {} element safety limit: {}".format(
                    MAX_XML_ELEMENTS, member
                )
            )
        if state["depth"] > MAX_XML_DEPTH:
            raise AnimationError(
                "XML nesting depth exceeds the {} level safety limit: {}".format(
                    MAX_XML_DEPTH, member
                )
            )

    def on_end(_name):
        state["depth"] -= 1

    parser.StartElementHandler = on_start
    parser.EndElementHandler = on_end
    parser.SetParamEntityParsing(pyexpat.XML_PARAM_ENTITY_PARSING_NEVER)
    try:
        parser.Parse(data, True)
    except AnimationError:
        raise
    except pyexpat.ExpatError as exc:
        raise AnimationError("Invalid XML in PPTX part: " + member) from exc


def _preflight_zip(path):
    """Bound the classic ZIP central directory before zipfile parses it.

    ZIP64 and multi-disk packages are deliberately unsupported. This keeps the
    stdlib ZipFile central-directory parser behind a small entry and byte cap.
    """
    path = Path(path)
    try:
        size = path.stat().st_size
        if size > MAX_ARCHIVE_BYTES:
            raise AnimationError(
                "PPTX archive exceeds the {} byte safety limit".format(MAX_ARCHIVE_BYTES)
            )
        if size < 22:
            raise AnimationError("PPTX archive is too short to contain a ZIP end record")
        tail_size = min(size, MAX_ZIP_COMMENT_BYTES + 22)
        with path.open("rb") as stream:
            stream.seek(size - tail_size)
            tail = stream.read(tail_size)
    except OSError as exc:
        raise AnimationError("Cannot preflight PPTX ZIP archive: " + str(path)) from exc

    signature = b"PK\x05\x06"
    position = tail.rfind(signature)
    eocd = None
    while position >= 0:
        if position + 22 <= len(tail):
            fields = struct.unpack_from("<4s4H2LH", tail, position)
            comment_length = fields[-1]
            if position + 22 + comment_length == len(tail):
                eocd = (position, fields)
                break
        position = tail.rfind(signature, 0, position)
    if eocd is None:
        raise AnimationError("PPTX ZIP end record is missing or has trailing data")

    eocd_position, fields = eocd
    _, disk_number, central_disk, entries_on_disk, entry_count, central_size, central_offset, _ = fields
    absolute_eocd = size - tail_size + eocd_position
    locator_start = eocd_position - 20
    has_zip64_locator = locator_start >= 0 and tail[locator_start:locator_start + 4] == b"PK\x06\x07"
    if (
        has_zip64_locator
        or entries_on_disk == 0xFFFF
        or entry_count == 0xFFFF
        or central_size == 0xFFFFFFFF
        or central_offset == 0xFFFFFFFF
    ):
        raise AnimationError("ZIP64 PPTX archives are not supported")
    if disk_number != 0 or central_disk != 0 or entries_on_disk != entry_count:
        raise AnimationError("Multi-disk ZIP archives are not supported")
    if entry_count > MAX_PACKAGE_PARTS:
        raise AnimationError(
            "ZIP central directory entry count (part count) exceeds the {} part safety limit".format(
                MAX_PACKAGE_PARTS
            )
        )
    if central_size > MAX_CENTRAL_DIRECTORY_BYTES:
        raise AnimationError(
            "ZIP central directory exceeds the {} byte safety limit".format(
                MAX_CENTRAL_DIRECTORY_BYTES
            )
        )
    if central_offset + central_size != absolute_eocd:
        raise AnimationError("ZIP central directory offsets are unsupported or inconsistent")
    if entry_count > central_size // 46:
        raise AnimationError("ZIP central directory is too small for its advertised entry count")

    _validate_classic_central_directory(path, central_offset, central_size, entry_count)


def _validate_classic_central_directory(path, offset, size, entry_count):
    try:
        data = bytearray()
        with Path(path).open("rb") as stream:
            stream.seek(offset)
            while len(data) < size:
                requested = min(COPY_CHUNK_BYTES, size - len(data))
                chunk = stream.read(requested)
                if not chunk:
                    raise AnimationError("ZIP central directory is truncated")
                if len(chunk) > requested:
                    raise AnimationError("ZIP central directory reader exceeded its bound")
                data.extend(chunk)
    except OSError as exc:
        raise AnimationError("Cannot read ZIP central directory") from exc

    cursor = 0
    header = struct.Struct("<4s6H3L5H2L")
    for _ in range(entry_count):
        if cursor + header.size > len(data):
            raise AnimationError("ZIP central directory has a truncated entry header")
        fields = header.unpack_from(data, cursor)
        if fields[0] != b"PK\x01\x02":
            raise AnimationError("ZIP central directory has an invalid entry signature")
        compressed_size, uncompressed_size = fields[8], fields[9]
        name_length, extra_length, comment_length = fields[10], fields[11], fields[12]
        disk_start, local_header_offset = fields[13], fields[16]
        if (
            compressed_size == 0xFFFFFFFF
            or uncompressed_size == 0xFFFFFFFF
            or disk_start == 0xFFFF
            or local_header_offset == 0xFFFFFFFF
        ):
            raise AnimationError("ZIP64 PPTX archives are not supported")
        if disk_start != 0:
            raise AnimationError("Multi-disk ZIP archives are not supported")
        entry_end = cursor + header.size + name_length + extra_length + comment_length
        if entry_end > len(data):
            raise AnimationError("ZIP central directory entry exceeds its declared bounds")

        extra_start = cursor + header.size + name_length
        extra_end = extra_start + extra_length
        extra_cursor = extra_start
        while extra_cursor < extra_end:
            if extra_cursor + 4 > extra_end:
                raise AnimationError("ZIP extra field header is truncated")
            field_id, field_length = struct.unpack_from("<HH", data, extra_cursor)
            extra_cursor += 4
            field_end = extra_cursor + field_length
            if field_end > extra_end:
                raise AnimationError("ZIP extra field exceeds its declared bounds")
            if field_id == 0x0001:
                raise AnimationError("ZIP64 PPTX archives are not supported")
            extra_cursor = field_end
        cursor = entry_end

    if cursor != len(data):
        raise AnimationError("ZIP central directory has trailing or unrecognized records")


def _open_checked_zip(path):
    _preflight_zip(path)
    return zipfile.ZipFile(path, "r")


def _read_member_limited(archive, member, limit, label="PPTX part"):
    try:
        info = archive.getinfo(member)
    except KeyError as exc:
        raise AnimationError("PPTX is missing required part: " + member) from exc
    if info.file_size > limit:
        raise AnimationError("{} exceeds the {} byte limit: {}".format(label, limit, member))
    try:
        with archive.open(info, "r") as stream:
            data = bytearray()
            while len(data) <= limit:
                requested = min(COPY_CHUNK_BYTES, limit + 1 - len(data))
                chunk = stream.read(requested)
                if not chunk:
                    break
                if len(chunk) > requested:
                    raise AnimationError("PPTX stream returned more than the requested byte limit: " + member)
                data.extend(chunk)
    except (
        EOFError,
        NotImplementedError,
        OSError,
        RuntimeError,
        zipfile.BadZipFile,
        zlib.error,
    ) as exc:
        raise AnimationError("Could not read PPTX part: " + member) from exc
    if len(data) > limit:
        raise AnimationError("{} exceeds the {} byte limit: {}".format(label, limit, member))
    return bytes(data)


def read_xml(archive, member):
    data = _read_member_limited(archive, member, MAX_XML_BYTES, "XML part")
    return _parse_xml_data(data, member)


def _validate_archive_limits(archive):
    infos = archive.infolist()
    if len(infos) > MAX_PACKAGE_PARTS:
        raise AnimationError(
            "PPTX part count exceeds the {} part safety limit".format(MAX_PACKAGE_PARTS)
        )
    names = [info.filename for info in infos]
    if len(names) != len(set(names)):
        raise AnimationError("PPTX has duplicate ZIP part names")
    advertised_total = 0
    for info in infos:
        if info.file_size < 0 or info.file_size > MAX_PART_BYTES:
            raise AnimationError(
                "PPTX part exceeds the {} byte safety limit: {}".format(
                    MAX_PART_BYTES, info.filename
                )
            )
        advertised_total += info.file_size
        if advertised_total > MAX_TOTAL_UNCOMPRESSED_BYTES:
            raise AnimationError(
                "PPTX total uncompressed size exceeds the {} byte safety limit".format(
                    MAX_TOTAL_UNCOMPRESSED_BYTES
                )
            )
    return infos, set(names)


def _relationships(archive, member):
    root = read_xml(archive, member)
    relationships = {}
    for rel in root.findall("{" + PKG_REL_NS + "}Relationship"):
        relationship_id = rel.get("Id")
        if not relationship_id:
            continue
        if relationship_id in relationships:
            raise AnimationError("Relationships part has a duplicate relationship ID: " + member)
        relationships[relationship_id] = rel
    return relationships


def _slide_part_path(target):
    target_path = unquote(target.split("#", 1)[0].split("?", 1)[0])
    if target_path.startswith("/"):
        return posixpath.normpath(target_path.lstrip("/"))
    return posixpath.normpath(posixpath.join("ppt", target_path))


def slide_part_for_number(archive, slide_number, package_names=None):
    """Resolve a 1-based presentation slide number through package relationships."""
    presentation_member = "ppt/presentation.xml"
    rels_member = "ppt/_rels/presentation.xml.rels"
    if package_names is None:
        _, package_names = _validate_archive_limits(archive)
    presentation = read_xml(archive, presentation_member)
    rels = _relationships(archive, rels_member)
    slide_ids = presentation.findall(".//" + q("sldId"))
    if not slide_ids:
        raise AnimationError("PPTX presentation has no slides")
    if slide_number < 1 or slide_number > len(slide_ids):
        raise AnimationError(
            "Slide number must be between 1 and " + str(len(slide_ids))
        )
    relationship_id = slide_ids[slide_number - 1].get(R_ID)
    rel = rels.get(relationship_id)
    if rel is None or rel.get("Type") not in SLIDE_REL_TYPES:
        raise AnimationError(
            "Presentation slide relationship is missing or is not a slide"
        )
    if (rel.get("TargetMode") or "").lower() == "external":
        raise AnimationError("External slide targets are not supported")
    target = rel.get("Target", "")
    if not target:
        raise AnimationError("Presentation slide relationship has no target")
    part = _slide_part_path(target)
    if not part.startswith("ppt/slides/"):
        raise AnimationError(
            "Slide relationship target is outside ppt/slides: " + target
        )
    if part == "ppt/slides" or part not in package_names:
        raise AnimationError("Slide relationship points to a missing package part")
    return part


def _main_sequence(timing):
    for ctn in timing.iter(q("cTn")):
        if ctn.get("nodeType") == "mainSeq":
            return ctn
    raise AnimationError("Animation template has no main sequence")


def _item_par(timing, node_type):
    for par in timing.iter(q("par")):
        for ctn in par.findall(q("cTn")):
            if ctn.get("nodeType") == node_type:
                return par
    raise AnimationError("Animation template has no " + node_type + " item")


def _outer_group(timing):
    child_tn_list = _main_sequence(timing).find(q("childTnLst"))
    if child_tn_list is None:
        raise AnimationError("Animation template main sequence has no child list")
    group = child_tn_list.find(q("par"))
    if group is None:
        raise AnimationError("Animation template has no click group")
    return group


def _group_items_parent(group, node_type="clickEffect"):
    """Return the cTn whose child list contains direct effect-item par nodes."""
    for ctn in group.iter(q("cTn")):
        child_tn_list = ctn.find(q("childTnLst"))
        if child_tn_list is None:
            continue
        for par in child_tn_list.findall(q("par")):
            if any(
                child.get("nodeType") == node_type
                for child in par.findall(q("cTn"))
            ):
                return ctn
    raise AnimationError("Animation template has no effect group")


def _load_templates(archive):
    _, package_names = _validate_archive_limits(archive)
    fade_part = slide_part_for_number(archive, 2, package_names)
    fly_part = slide_part_for_number(archive, 3, package_names)
    fade_root = read_xml(archive, fade_part)
    fly_root = read_xml(archive, fly_part)

    fade_timing = fade_root.find(q("timing"))
    fly_timing = fly_root.find(q("timing"))
    if fade_timing is None or fly_timing is None:
        raise AnimationError("Template slides 2 and 3 must contain p:timing")

    fade_item = _item_par(fade_timing, "clickEffect")
    fly_item = _item_par(fly_timing, "clickEffect")
    with_item = _item_par(fly_timing, "withEffect")
    if not any(node.tag == q("animEffect") and node.get("filter") == "fade" for node in fade_item.iter()):
        raise AnimationError("Template slide 2 does not contain a fade entrance effect")
    fly_attrs = {
        attr.text
        for attr in fly_item.findall(".//" + q("attrName"))
        if attr.text
    }
    if not {"ppt_x", "ppt_y"}.issubset(fly_attrs):
        raise AnimationError("Template slide 3 does not contain a two-axis fly effect")
    fade_group = _outer_group(fade_timing)

    # Keep only timing XML in memory. Slide text, images, layouts and other
    # presentation content from the template deck are never copied.
    return {
        "timing_skeleton": copy.deepcopy(fade_timing),
        "outer_group": copy.deepcopy(fade_group),
        "fade_item": copy.deepcopy(fade_item),
        "fly_item": copy.deepcopy(fly_item),
        "with_item": copy.deepcopy(with_item),
    }


def _first_effect_ctn(item_par):
    for child in item_par.findall(q("cTn")):
        if child.get("nodeType") in ("clickEffect", "withEffect"):
            return child
    raise AnimationError("Template effect paragraph has no effect timing node")


def _new_with_item(with_template, effect_template, shape_id, duration_ms):
    item = copy.deepcopy(with_template)
    with_ctn = _first_effect_ctn(item)
    effect_ctn = _first_effect_ctn(effect_template)
    for attr in ("presetID", "presetClass", "presetSubtype", "fill"):
        if attr in effect_ctn.attrib:
            with_ctn.set(attr, effect_ctn.get(attr))
        else:
            with_ctn.attrib.pop(attr, None)
    source_children = effect_ctn.find(q("childTnLst"))
    dest_children = with_ctn.find(q("childTnLst"))
    if source_children is None or dest_children is None:
        raise AnimationError("Animation template item is missing effect children")
    dest_children[:] = [copy.deepcopy(child) for child in list(source_children)]
    return _target_item(item, shape_id, duration_ms)


def _target_item(item, shape_id, duration_ms):
    targets = item.findall(".//" + q("spTgt"))
    if not targets:
        raise AnimationError("Animation template item has no shape target")
    for target in targets:
        target.set("spid", str(shape_id))
    # The source template keeps a 1 ms visibility set; the actual fade/fly
    # animation nodes carry the requested duration in milliseconds.
    for effect in list(item.iter(q("anim"))) + list(item.iter(q("animEffect"))):
        behavior = effect.find(q("cBhvr"))
        if behavior is None:
            raise AnimationError("Animation effect is missing its behavior node")
        ctn = behavior.find(q("cTn"))
        if ctn is None:
            raise AnimationError("Animation behavior is missing its timing node")
        ctn.set("dur", str(duration_ms))
    return item


def _new_click_item(template_item, shape_id, duration_ms):
    return _target_item(copy.deepcopy(template_item), shape_id, duration_ms)


def _effect_par_from_template(template_item, shape_id, duration_ms):
    return _new_click_item(template_item, shape_id, duration_ms)


def _remove_group_items(group):
    parent_ctn = _group_items_parent(group)
    child_tn_list = parent_ctn.find(q("childTnLst"))
    if child_tn_list is None:
        raise AnimationError("Animation template has no effect child list")
    child_tn_list[:] = []
    return child_tn_list


def _set_unique_timing_ids(timing):
    for new_id, ctn in enumerate(timing.iter(q("cTn")), start=1):
        ctn.set("id", str(new_id))


def _make_timing(templates, shape_ids, effect, trigger, duration_ms):
    effect_template = templates["fade_item"] if effect == "fade" else templates["fly_item"]
    timing = copy.deepcopy(templates["timing_skeleton"])
    main_seq = _main_sequence(timing)
    sequence_items = main_seq.find(q("childTnLst"))
    if sequence_items is None:
        raise AnimationError("Animation template sequence has no child list")
    sequence_items[:] = []

    if trigger == "on-click":
        for shape_id in shape_ids:
            group = copy.deepcopy(templates["outer_group"])
            group_items = _remove_group_items(group)
            group_items.append(
                _effect_par_from_template(effect_template, shape_id, duration_ms)
            )
            sequence_items.append(group)
    else:
        # A PowerPoint withEffect item runs alongside the preceding click
        # effect in the same parallel group. The first target anchors the click.
        group = copy.deepcopy(templates["outer_group"])
        group_items = _remove_group_items(group)
        group_items.append(
            _new_click_item(effect_template, shape_ids[0], duration_ms)
        )
        for shape_id in shape_ids[1:]:
            group_items.append(
                _new_with_item(
                    templates["with_item"], effect_template, shape_id, duration_ms
                )
            )
        sequence_items.append(group)

    _set_unique_timing_ids(timing)
    return timing


def _fragment_with_prefix(timing, target_prefix):
    ET.register_namespace("p", P_NS)
    fragment = ET.tostring(timing, encoding="unicode", short_empty_elements=True)
    declaration = ' xmlns:p="' + P_NS + '"'
    if target_prefix:
        if target_prefix != "p":
            fragment = fragment.replace(declaration, ' xmlns:' + target_prefix + '="' + P_NS + '"', 1)
            fragment = fragment.replace("<p:", "<" + target_prefix + ":")
            fragment = fragment.replace("</p:", "</" + target_prefix + ":")
    else:
        fragment = fragment.replace(declaration, "", 1)
        fragment = fragment.replace("<p:", "<").replace("</p:", "</")
    return fragment.encode("utf-8")


def _tag_end(data, start):
    quote = None
    index = start + 1
    while index < len(data):
        byte = data[index]
        if quote is not None:
            if byte == quote:
                quote = None
        elif byte in (34, 39):
            quote = byte
        elif byte == 62:
            return index + 1
        index += 1
    raise AnimationError("Target slide XML has an unterminated tag")


def _xml_attributes(tag):
    attrs = {}
    for match in ATTR.finditer(tag):
        key = match.group(1).decode("ascii")
        raw_value = match.group(2) if match.group(2) is not None else match.group(3)
        try:
            value = raw_value.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise AnimationError("Target slide has a non-UTF-8 namespace attribute") from exc
        attrs[key] = unescape(value)
    return attrs


def _xml_name(tag):
    match = TAG_NAME.match(tag)
    if match is None:
        raise AnimationError("Target slide XML contains an unsupported markup tag")
    try:
        return match.group(1).decode("ascii")
    except UnicodeDecodeError as exc:
        raise AnimationError("Target slide XML uses a non-ASCII element name") from exc


def _expanded_name(name, namespaces):
    if ":" in name:
        prefix, local = name.split(":", 1)
        return namespaces.get(prefix, ""), local
    return namespaces.get("", ""), name


def _splice_location_and_prefix(xml_bytes):
    encoding = XML_DECL_ENCODING.search(xml_bytes[:300])
    if encoding and encoding.group(1).decode("ascii", "ignore").lower().replace("_", "-") not in ("utf-8", "utf8"):
        raise AnimationError("Only UTF-8 slide XML is supported for byte-preserving insertion")

    index = 0
    frames = []
    namespace_frames = []
    root_qname = None
    root_prefix = ""
    ext_list_offset = None
    while index < len(xml_bytes):
        start = xml_bytes.find(b"<", index)
        if start < 0:
            break
        if xml_bytes.startswith(b"<!--", start):
            end = xml_bytes.find(b"-->", start + 4)
            if end < 0:
                raise AnimationError("Target slide XML has an unterminated comment")
            index = end + 3
            continue
        if xml_bytes.startswith(b"<![CDATA[", start):
            end = xml_bytes.find(b"]]>", start + 9)
            if end < 0:
                raise AnimationError("Target slide XML has an unterminated CDATA section")
            index = end + 3
            continue
        if xml_bytes.startswith(b"<!DOCTYPE", start) or xml_bytes.startswith(b"<!doctype", start):
            raise AnimationError("DOCTYPE declarations are not supported for byte-preserving insertion")
        if xml_bytes.startswith(b"<?", start):
            end = xml_bytes.find(b"?>", start + 2)
            if end < 0:
                raise AnimationError("Target slide XML has an unterminated processing instruction")
            index = end + 2
            continue

        end = _tag_end(xml_bytes, start)
        tag = xml_bytes[start:end]
        if tag.startswith(b"</"):
            name = _xml_name(tag)
            if not frames:
                raise AnimationError("Target slide XML has an unexpected closing tag")
            if len(frames) == 1:
                if name != root_qname:
                    raise AnimationError("Target slide root tag changed during scan")
                if root_qname is None:
                    raise AnimationError("Target slide XML has no document root")
                return ext_list_offset if ext_list_offset is not None else start, root_prefix
            frames.pop()
            namespace_frames.pop()
            index = end
            continue
        if tag.startswith(b"<!"):
            raise AnimationError("Unsupported declaration in target slide XML")

        name = _xml_name(tag)
        current_ns = dict(namespace_frames[-1]) if namespace_frames else {"xml": "http://www.w3.org/XML/1998/namespace"}
        for key, value in _xml_attributes(tag).items():
            if key == "xmlns":
                current_ns[""] = value
            elif key.startswith("xmlns:"):
                current_ns[key.split(":", 1)[1]] = value

        if not frames:
            if root_qname is not None:
                raise AnimationError("Target slide XML contains more than one document root")
            root_qname = name
            root_prefix = name.split(":", 1)[0] if ":" in name else ""
            uri, local = _expanded_name(name, current_ns)
            if uri != P_NS or local != "sld":
                raise AnimationError("Target XML part root is not a PowerPoint slide")
            if tag.rstrip().endswith(b"/>"):
                raise AnimationError("Target PowerPoint slide root is empty")
        elif len(frames) == 1:
            uri, local = _expanded_name(name, current_ns)
            if uri == P_NS and local == "extLst" and ext_list_offset is None:
                ext_list_offset = start

        is_empty = tag.rstrip().endswith(b"/>")
        if not is_empty:
            frames.append(name)
            namespace_frames.append(current_ns)
        index = end

    raise AnimationError("Could not find the closing PowerPoint slide root")


def _shape_ids_on_slide(root):
    sp_tree = root.find("." + q("cSld") + "/" + q("spTree"))
    if sp_tree is None:
        raise AnimationError("Target slide has no p:spTree")
    ids = {}
    for child in list(sp_tree):
        if child.tag == q("nvGrpSpPr"):
            continue  # The root drawing group (normally id 1) is not targetable.
        for c_nv_pr in child.iter(q("cNvPr")):
            value = c_nv_pr.get("id")
            if value is None:
                continue
            try:
                shape_id = int(value)
            except ValueError as exc:
                raise AnimationError("Slide has a non-numeric shape ID") from exc
            if shape_id in ids:
                raise AnimationError("Target slide has duplicate shape ID " + str(shape_id))
            ids[shape_id] = c_nv_pr.get("name", "")
    return ids


def _validate_original_slide(xml_bytes, shape_ids):
    root = _parse_xml_data(xml_bytes, "target slide")
    if root.tag != q("sld"):
        raise AnimationError("Target XML part is not a PowerPoint slide")
    if any(element.tag in ANIMATION_TAGS for element in root.iter()):
        raise AnimationError("Selected slide already contains timing or animation; refusing to alter it")

    available = _shape_ids_on_slide(root)
    missing = [shape_id for shape_id in shape_ids if shape_id not in available]
    if missing:
        raise AnimationError(
            "Shape ID(s) not found on selected slide: " + ", ".join(map(str, missing))
        )


def _prepare_target_slide(xml_bytes, shape_ids, timing_fragment):
    # Keep the original slide tree in this short-lived helper so it is released
    # before the injected slide is parsed for structural verification.
    _validate_original_slide(xml_bytes, shape_ids)
    offset, prefix = _splice_location_and_prefix(xml_bytes)
    if prefix and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*", prefix):
        raise AnimationError("Target slide uses a namespace prefix that cannot be preserved")
    fragment = (
        _fragment_with_prefix(_parse_xml_data(timing_fragment, "animation template fragment"), prefix)
        if isinstance(timing_fragment, bytes)
        else timing_fragment
    )
    updated = xml_bytes[:offset] + fragment + xml_bytes[offset:]
    updated_root = _parse_xml_data(updated, "injected target slide")
    timing_nodes = [element for element in updated_root.iter() if element.tag == q("timing")]
    if len(timing_nodes) != 1:
        raise AnimationError("Injected slide must contain exactly one p:timing")
    actual_targets = {
        element.get("spid")
        for element in timing_nodes[0].iter(q("spTgt"))
        if element.get("spid") is not None
    }
    if actual_targets != {str(value) for value in shape_ids}:
        raise AnimationError("Injected timing does not target exactly the requested shape IDs")
    return updated


def _same_file_or_path(left, right):
    try:
        if left.exists() and right.exists() and os.path.samefile(str(left), str(right)):
            return True
    except OSError:
        pass
    return left.resolve() == right.resolve()


def _stat_token(stat_result):
    return (
        stat_result.st_dev,
        stat_result.st_ino,
        stat_result.st_size,
        stat_result.st_mtime_ns,
        stat_result.st_ctime_ns,
    )


@contextmanager
def _snapshot_file(path, scratch_dir, label, max_bytes):
    """Copy one source once to a bounded, hashed snapshot used for all reads."""
    path = Path(path)
    scratch_dir = Path(scratch_dir)
    try:
        path_stat_before = path.stat()
    except OSError as exc:
        raise AnimationError("Cannot access {} file: {}".format(label, path)) from exc
    if path_stat_before.st_size > max_bytes:
        raise AnimationError(
            "{} archive exceeds the {} byte snapshot limit".format(label, max_bytes)
        )

    fd, temp_name = tempfile.mkstemp(
        prefix=".native-animation-{}-".format(label.lower()),
        suffix=".snapshot",
        dir=str(scratch_dir),
    )
    snapshot = Path(temp_name)
    digest = hashlib.sha256()
    copied = 0
    try:
        with os.fdopen(fd, "wb") as destination:
            try:
                source = path.open("rb")
            except OSError as exc:
                raise AnimationError("Cannot open {} file: {}".format(label, path)) from exc
            with source:
                fd_stat_before = os.fstat(source.fileno())
                if _stat_token(fd_stat_before) != _stat_token(path_stat_before):
                    raise AnimationError("{} file changed before snapshot: {}".format(label, path))
                while True:
                    request_size = min(COPY_CHUNK_BYTES, max_bytes + 1 - copied)
                    chunk = source.read(request_size)
                    if not chunk:
                        break
                    copied += len(chunk)
                    if copied > max_bytes:
                        raise AnimationError(
                            "{} archive exceeds the {} byte snapshot limit".format(
                                label, max_bytes
                            )
                        )
                    destination.write(chunk)
                    digest.update(chunk)
                fd_stat_after = os.fstat(source.fileno())
            try:
                path_stat_after = path.stat()
            except OSError as exc:
                raise AnimationError("{} file changed during snapshot: {}".format(label, path)) from exc
            if (
                _stat_token(fd_stat_before) != _stat_token(fd_stat_after)
                or _stat_token(path_stat_before) != _stat_token(path_stat_after)
                or copied != fd_stat_before.st_size
            ):
                raise AnimationError("{} file changed during snapshot: {}".format(label, path))
            destination.flush()
            os.fsync(destination.fileno())
        os.chmod(snapshot, 0o400)
        yield snapshot, digest.hexdigest()
    finally:
        try:
            snapshot.unlink()
        except FileNotFoundError:
            pass


def _copy_stream_limited(source_stream, destination_stream, member, expected_size, budget):
    actual_size = 0
    while True:
        try:
            chunk = source_stream.read(COPY_CHUNK_BYTES)
        except (
            EOFError,
            NotImplementedError,
            OSError,
            RuntimeError,
            zipfile.BadZipFile,
            zlib.error,
        ) as exc:
            raise AnimationError("Could not decompress PPTX part: " + member) from exc
        if not chunk:
            break
        next_actual = actual_size + len(chunk)
        next_source_total = budget["source_total"] + len(chunk)
        next_output_total = budget["output_total"] + len(chunk)
        if next_actual > MAX_PART_BYTES:
            raise AnimationError("PPTX part exceeds the actual {} byte limit: {}".format(MAX_PART_BYTES, member))
        if next_source_total > MAX_TOTAL_UNCOMPRESSED_BYTES:
            raise AnimationError("PPTX actual total uncompressed size exceeds its safety limit")
        if next_output_total > MAX_TOTAL_UNCOMPRESSED_BYTES:
            raise AnimationError("PPTX output total uncompressed size exceeds its safety limit")
        try:
            destination_stream.write(chunk)
        except (OSError, RuntimeError, zipfile.BadZipFile, zlib.error) as exc:
            raise AnimationError("Could not write PPTX part: " + member) from exc
        actual_size = next_actual
        budget["source_total"] = next_source_total
        budget["output_total"] = next_output_total
    if actual_size != expected_size:
        raise AnimationError("PPTX part size does not match ZIP metadata: " + member)
    return actual_size


def _write_package(source, output_path, target_member, replacement, infos, target_source_size):
    if output_path.exists():
        raise AnimationError("Output already exists; refusing to overwrite: " + str(output_path))
    if not output_path.parent.is_dir():
        raise AnimationError("Output directory does not exist: " + str(output_path.parent))
    names = {item.filename for item in infos}
    if any(name.startswith("_xmlsignatures/") for name in names):
        raise AnimationError("Signed PPTX packages are not supported; editing would invalidate signatures")
    if target_member not in names:
        raise AnimationError("Selected slide part is missing from the PPTX")
    if target_source_size > MAX_PART_BYTES or len(replacement) > MAX_PART_BYTES:
        raise AnimationError("Target slide exceeds the per-part safety limit")
    budget = {"source_total": target_source_size, "output_total": 0}
    if budget["source_total"] > MAX_TOTAL_UNCOMPRESSED_BYTES:
        raise AnimationError("PPTX actual total uncompressed size exceeds its safety limit")

    temp_fd, temp_name = tempfile.mkstemp(
        prefix=".native-animation-", suffix=".tmp", dir=str(output_path.parent)
    )
    os.close(temp_fd)
    temp_path = Path(temp_name)
    try:
        try:
            with zipfile.ZipFile(temp_path, "w", allowZip64=True) as destination:
                destination.comment = source.comment
                for info in infos:
                    if info.filename == target_member:
                        next_output_total = budget["output_total"] + len(replacement)
                        if next_output_total > MAX_TOTAL_UNCOMPRESSED_BYTES:
                            raise AnimationError("PPTX output total uncompressed size exceeds its safety limit")
                        budget["output_total"] = next_output_total
                        try:
                            with destination.open(copy.copy(info), "w") as output_stream:
                                output_stream.write(replacement)
                        except (OSError, RuntimeError, NotImplementedError, zlib.error) as exc:
                            raise AnimationError("Could not write the animated slide part") from exc
                        continue
                    try:
                        with source.open(info, "r") as source_stream:
                            with destination.open(copy.copy(info), "w") as output_stream:
                                _copy_stream_limited(
                                    source_stream,
                                    output_stream,
                                    info.filename,
                                    info.file_size,
                                    budget,
                                )
                    except AnimationError:
                        raise
                    except (
                        EOFError,
                        NotImplementedError,
                        OSError,
                        RuntimeError,
                        zipfile.BadZipFile,
                        zlib.error,
                    ) as exc:
                        raise AnimationError("Could not copy PPTX part: " + info.filename) from exc
        except AnimationError:
            raise
        except (
            EOFError,
            NotImplementedError,
            OSError,
            RuntimeError,
            zipfile.BadZipFile,
            zlib.error,
        ) as exc:
            raise AnimationError("Could not finalize output PPTX archive") from exc
        if temp_path.stat().st_size > MAX_OUTPUT_ARCHIVE_BYTES:
            raise AnimationError("Output PPTX exceeds the {} byte archive limit".format(MAX_OUTPUT_ARCHIVE_BYTES))
        try:
            os.link(str(temp_path), str(output_path))
        except FileExistsError as exc:
            raise AnimationError("Output appeared during write; refusing to overwrite it") from exc
    finally:
        try:
            temp_path.unlink()
        except FileNotFoundError:
            pass


def create_animated_copy(input_path, output_path, template_path, slide_number, shape_ids, effect, trigger, duration_ms):
    input_path = Path(input_path).expanduser()
    output_path = Path(output_path).expanduser()
    template_path = Path(template_path).expanduser()
    _require_safe_expat()
    if not input_path.is_file():
        raise AnimationError("Input PPTX does not exist: " + str(input_path))
    if not output_path.parent.is_dir():
        raise AnimationError("Output directory does not exist: " + str(output_path.parent))
    if _same_file_or_path(input_path, output_path):
        raise AnimationError("Output path resolves to the input file; refusing to overwrite input")
    if output_path.exists():
        raise AnimationError("Output already exists; refusing to overwrite: " + str(output_path))
    if slide_number < 1:
        raise AnimationError("Slide number must be a positive, 1-based number")
    if not shape_ids:
        raise AnimationError("Provide at least one --shape-id")
    if len(set(shape_ids)) != len(shape_ids):
        raise AnimationError("Shape IDs must be unique")
    if len(shape_ids) > MAX_ANIMATED_SHAPES:
        raise AnimationError(
            "Shape count exceeds the {} animation safety limit".format(MAX_ANIMATED_SHAPES)
        )
    if any(not isinstance(value, int) or isinstance(value, bool) or value < 1 for value in shape_ids):
        raise AnimationError("Shape IDs must be positive integers")
    if effect not in ("fade", "fly"):
        raise AnimationError("Effect must be fade or fly")
    if trigger not in ("on-click", "with-previous"):
        raise AnimationError("Trigger must be on-click or with-previous")
    if trigger == "with-previous" and len(shape_ids) < 2:
        raise AnimationError("with-previous requires at least two shape IDs")
    if (
        not isinstance(duration_ms, int)
        or isinstance(duration_ms, bool)
        or duration_ms < 1
        or duration_ms > MAX_DURATION_MS
    ):
        raise AnimationError(
            "Duration must be between 1 and {} milliseconds".format(MAX_DURATION_MS)
        )

    try:
        with _snapshot_file(
            template_path, output_path.parent, "template", MAX_TEMPLATE_ARCHIVE_BYTES
        ) as (template_snapshot, template_sha256):
            if template_sha256 != BUILTIN_TEMPLATE_SHA256:
                raise AnimationError(
                    "Template does not match the fixed built-in animation template SHA-256"
                )
            with _open_checked_zip(template_snapshot) as template_archive:
                templates = _load_templates(template_archive)

            with _snapshot_file(
                input_path, output_path.parent, "input", MAX_ARCHIVE_BYTES
            ) as (input_snapshot, _input_sha256):
                with _open_checked_zip(input_snapshot) as source:
                    infos, package_names = _validate_archive_limits(source)
                    target_member = slide_part_for_number(source, slide_number, package_names)
                    target_xml = _read_member_limited(
                        source, target_member, MAX_XML_BYTES, "XML slide part"
                    )
                    timing = _make_timing(templates, shape_ids, effect, trigger, duration_ms)
                    timing_fragment = _fragment_with_prefix(timing, "p")
                    replacement = _prepare_target_slide(
                        target_xml, shape_ids, timing_fragment
                    )
                    _write_package(
                        source,
                        output_path,
                        target_member,
                        replacement,
                        infos,
                        target_source_size=len(target_xml),
                    )
    except zipfile.BadZipFile as exc:
        raise AnimationError("Input or template file is not a valid PPTX/ZIP archive") from exc
    except (EOFError, zlib.error, RuntimeError, NotImplementedError) as exc:
        raise AnimationError("Could not read or write a PPTX/ZIP archive safely") from exc
    return target_member


def _positive_int(value):
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be an integer") from exc
    if number < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return number


def _parser():
    parser = argparse.ArgumentParser(
        description=(
            "Experimental PPTX animation injector. Adds fade/fly timing from "
            "template slides 2 and 3 to an unanimated target slide."
        )
    )
    parser.add_argument("--config", help="JSON config file; command-line values override it")
    parser.add_argument("--input", help="source .pptx path")
    parser.add_argument("--output", help="new .pptx output path (must not already exist)")
    parser.add_argument(
        "--template-pptx",
        default=None,
        help="path to the fixed built-in template; any PPTX with a different SHA-256 is rejected (default: adjacent animation-templates.pptx)",
    )
    parser.add_argument("--slide", type=_positive_int, help="1-based slide number in presentation order")
    parser.add_argument("--shape-id", action="append", type=_positive_int, dest="shape_ids", help="shape ID to animate; repeat for more IDs")
    parser.add_argument("--effect", choices=("fade", "fly"), help="entrance effect")
    parser.add_argument("--trigger", choices=("on-click", "with-previous"), help="start relation")
    parser.add_argument("--duration-ms", type=_positive_int, help="effect duration in milliseconds")
    return parser


def _load_config(path):
    path = Path(path).expanduser()
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise AnimationError("Cannot read config: " + str(path)) from exc
    except json.JSONDecodeError as exc:
        raise AnimationError("Config is not valid JSON: " + str(exc)) from exc
    if not isinstance(config, dict):
        raise AnimationError("Config JSON must be an object")
    allowed = {"input", "output", "template_pptx", "slide", "shape_ids", "effect", "trigger", "duration_ms"}
    unknown = sorted(set(config) - allowed)
    if unknown:
        raise AnimationError("Unknown config key(s): " + ", ".join(unknown))
    base = path.resolve().parent
    for key in ("input", "output", "template_pptx"):
        value = config.get(key)
        if value is not None:
            if not isinstance(value, str):
                raise AnimationError("Config field '" + key + "' must be a string")
            path_value = Path(value).expanduser()
            config[key] = str(path_value if path_value.is_absolute() else base / path_value)
    return config


def _effective_options(args):
    config = _load_config(args.config) if args.config else {}
    overrides = {
        "input": args.input,
        "output": args.output,
        "template_pptx": args.template_pptx,
        "slide": args.slide,
        "shape_ids": args.shape_ids,
        "effect": args.effect,
        "trigger": args.trigger,
        "duration_ms": args.duration_ms,
    }
    config.update({key: value for key, value in overrides.items() if value is not None})
    if "template_pptx" not in config:
        config["template_pptx"] = str(DEFAULT_TEMPLATE_PATH)
    missing = [key for key in ("input", "output", "slide", "shape_ids", "effect", "trigger", "duration_ms") if key not in config]
    if missing:
        raise AnimationError("Missing required option(s): " + ", ".join(missing))
    if not isinstance(config["shape_ids"], list):
        raise AnimationError("Config field 'shape_ids' must be a JSON array")
    for key in ("slide", "duration_ms"):
        value = config[key]
        if not isinstance(value, int) or isinstance(value, bool):
            raise AnimationError("Config field '" + key + "' must be an integer")
    shape_ids = config["shape_ids"]
    if any(not isinstance(value, int) or isinstance(value, bool) for value in shape_ids):
        raise AnimationError("Config field 'shape_ids' must contain integers")
    config["shape_ids"] = shape_ids
    return config


def main(argv=None):
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        options = _effective_options(args)
        part = create_animated_copy(
            input_path=options["input"],
            output_path=options["output"],
            template_path=options["template_pptx"],
            slide_number=options["slide"],
            shape_ids=options["shape_ids"],
            effect=options["effect"],
            trigger=options["trigger"],
            duration_ms=options["duration_ms"],
        )
        print(json.dumps({
            "output": str(Path(options["output"]).expanduser().resolve()),
            "slide": options["slide"],
            "slide_part": part,
            "shape_ids": options["shape_ids"],
            "effect": options["effect"],
            "trigger": options["trigger"],
            "duration_ms": options["duration_ms"],
        }, ensure_ascii=False))
        return 0
    except (AnimationError, OSError, zipfile.BadZipFile, ET.ParseError) as exc:
        print("native_animation: " + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
