#!/usr/bin/env python3
"""Read-only inspector for PowerPoint slide shapes and existing animations."""

import codecs
import argparse
import json
import posixpath
import re
import sys
import struct
import zipfile
import xml.etree.ElementTree as ET
import zlib
from xml.parsers import expat as pyexpat
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple
from urllib.parse import unquote


P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
SLIDE_REL_TYPES = {
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide",
    "http://purl.oclc.org/ooxml/officeDocument/relationships/slide",
}
NS = {"p": P_NS, "a": A_NS, "r": R_NS, "rel": PKG_REL_NS}

DEFAULT_TEXT_LIMIT = 160
DEFAULT_NAME_LIMIT = 256
MIN_EXPAT_VERSION = (2, 6, 0)
MAX_PPTX_FILE_BYTES = 512 * 1024 * 1024
MAX_CENTRAL_DIRECTORY_BYTES = 32 * 1024 * 1024
MAX_ZIP_ENTRIES = 20_000
MAX_TOTAL_UNCOMPRESSED_BYTES = 1024 * 1024 * 1024
MAX_XML_BYTES = 16 * 1024 * 1024
MAX_XML_ELEMENTS_PER_PART = 250_000
MAX_XML_DEPTH = 256
MAX_SLIDES = 1_000
MAX_OUTPUT_RECORDS_PER_SLIDE = 25_000
MAX_TOTAL_OUTPUT_RECORDS = 50_000
MAX_ANIMATION_LINKS_PER_SLIDE = 25_000
MAX_TOTAL_ANIMATION_LINKS = 50_000
MAX_TOTAL_TEXT_CHARS = 32 * 1024 * 1024
MAX_ANIMATION_ELEMENTS_PER_SLIDE = 10_000
MAX_ANIMATION_OPERATIONS_PER_SLIDE = 2_000
MAX_ANIMATION_TRAVERSAL_STEPS = 1_000_000
MAX_XML_DECLARATION_BYTES = 4096
MAX_EOCD_WINDOW_BYTES = 22 + 65_535
UTF8_BOM = b"\xef\xbb\xbf"
UNSUPPORTED_XML_BOMS = (
    b"\x00\x00\xfe\xff",  # UTF-32 big endian
    b"\xff\xfe\x00\x00",  # UTF-32 little endian
    b"\xfe\xff",  # UTF-16 big endian
    b"\xff\xfe",  # UTF-16 little endian
)
XML_DECL_ENCODING = re.compile(rb"\bencoding\s*=\s*['\"]([^'\"]+)['\"]", re.I)

SHAPE_TAGS = {
    "sp": ("nvSpPr", "shape"),
    "pic": ("nvPicPr", "picture"),
    "graphicFrame": ("nvGraphicFramePr", "graphic_frame"),
    "grpSp": ("nvGrpSpPr", "group"),
    "cxnSp": ("nvCxnSpPr", "connector"),
    "oleObj": ("nvGraphicFramePr", "ole_object"),
    "contentPart": ("nvContentPartPr", "content_part"),
}

ANIMATION_TAGS = {
    "animEffect",
    "anim",
    "animMotion",
    "animRot",
    "animScale",
    "animClr",
    "set",
    "cmd",
}
ANIMATION_OPERATION_TAGS = ANIMATION_TAGS - {"timing"}
TARGET_TAGS = {"spTgt", "oleObjTgt", "inkTgt", "sldTgt", "graphicEl", "subSp"}


class PptxInspectError(Exception):
    """An invalid or unsupported input deck or selector."""


def _require_safe_expat() -> None:
    version_text = str(pyexpat.EXPAT_VERSION)
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", version_text)
    version = tuple(int(part) for part in match.groups()) if match else None
    if version is None or version < MIN_EXPAT_VERSION:
        raise PptxInspectError(
            "XML parsing requires Expat 2.6.0 or newer; detected {}. "
            "Use a Python runtime built with a supported Expat version.".format(
                version_text
            )
        )


def _validate_xml_encoding(data: bytes, member: str) -> None:
    if any(data.startswith(bom) for bom in UNSUPPORTED_XML_BOMS):
        raise PptxInspectError(
            "XML part is not UTF-8/ASCII (unsupported byte-order mark): {}".format(member)
        )
    if b"\x00" in data:
        raise PptxInspectError(
            "XML part is not UTF-8/ASCII (NUL byte found): {}".format(member)
        )

    declaration_start = len(UTF8_BOM) if data.startswith(UTF8_BOM) else 0
    declaration = b""
    if (
        data[declaration_start : declaration_start + 5] == b"<?xml"
        and data[declaration_start + 5 : declaration_start + 6] in (b" ", b"\t", b"\r", b"\n")
    ):
        declaration_end = data.find(
            b"?>",
            declaration_start,
            declaration_start + MAX_XML_DECLARATION_BYTES,
        )
        if declaration_end < 0:
            raise PptxInspectError(
                "XML declaration is missing its terminator or exceeds the supported size: {}".format(
                    member
                )
            )
        declaration = data[declaration_start : declaration_end + 2]

    encoding_match = XML_DECL_ENCODING.search(declaration)
    if encoding_match is not None:
        try:
            encoding = encoding_match.group(1).decode("ascii").strip().lower().replace("_", "-")
        except UnicodeDecodeError as exc:
            raise PptxInspectError(
                "XML declaration has an unsupported encoding: {}".format(member)
            ) from exc
        if encoding not in ("utf-8", "utf8", "us-ascii", "ascii"):
            raise PptxInspectError(
                "XML part is not UTF-8/ASCII (declared {}): {}".format(encoding, member)
            )
        if encoding in ("us-ascii", "ascii"):
            content_start = len(UTF8_BOM) if data.startswith(UTF8_BOM) else 0
            if content_start or any(byte > 0x7F for byte in data[content_start:]):
                raise PptxInspectError(
                    "XML part declares ASCII but contains non-ASCII bytes: {}".format(member)
                )

    decoder = codecs.getincrementaldecoder("utf-8")()
    try:
        for offset in range(0, len(data), 64 * 1024):
            decoder.decode(data[offset : offset + 64 * 1024], final=False)
        decoder.decode(b"", final=True)
    except UnicodeDecodeError as exc:
        raise PptxInspectError(
            "XML part is not valid UTF-8/ASCII: {}".format(member)
        ) from exc


def _preflight_xml(data: bytes, member: str) -> None:
    """Check DTD policy and element count before building an ElementTree."""
    parser = pyexpat.ParserCreate()
    element_count = 0
    depth = 0

    def reject_dtd(*_args) -> None:
        raise PptxInspectError(
            "DTD and entity declarations are not supported: {}".format(member)
        )

    def count_element(_name, _attributes) -> None:
        nonlocal element_count, depth
        element_count += 1
        if element_count > MAX_XML_ELEMENTS_PER_PART:
            raise PptxInspectError(
                "XML part exceeds the {} element limit: {}".format(
                    MAX_XML_ELEMENTS_PER_PART, member
                )
            )
        depth += 1
        if depth > MAX_XML_DEPTH:
            raise PptxInspectError(
                "XML part exceeds the {} depth limit: {}".format(MAX_XML_DEPTH, member)
            )

    def close_element(_name) -> None:
        nonlocal depth
        depth -= 1

    parser.StartElementHandler = count_element
    parser.EndElementHandler = close_element
    parser.StartDoctypeDeclHandler = reject_dtd
    parser.EntityDeclHandler = reject_dtd
    parser.ExternalEntityRefHandler = reject_dtd
    try:
        parser.Parse(data, True)
    except PptxInspectError:
        raise
    except pyexpat.ExpatError as exc:
        raise PptxInspectError("Invalid XML in PPTX part: {}".format(member)) from exc


def _central_directory_summary(data: bytes, expected_entries: int) -> Dict[str, int]:
    offset = 0
    entry_count = 0
    total_uncompressed_bytes = 0
    data_size = len(data)

    while offset < data_size:
        if data[offset : offset + 4] == b"PK\x05\x05":
            if offset + 6 > data_size:
                raise PptxInspectError("Malformed central directory digital signature")
            signature_size = struct.unpack_from("<H", data, offset + 4)[0]
            if offset + 6 + signature_size != data_size:
                raise PptxInspectError("Malformed central directory trailing data")
            offset = data_size
            break

        if offset + 46 > data_size:
            raise PptxInspectError("Malformed central directory entry header")
        fields = struct.unpack_from("<4s6H3L5H2L", data, offset)
        if fields[0] != b"PK\x01\x02":
            raise PptxInspectError("Malformed central directory entry signature")
        uncompressed_32 = fields[9]
        name_length, extra_length, comment_length = fields[10:13]
        disk_start = fields[13]
        end = offset + 46 + name_length + extra_length + comment_length
        if end > data_size:
            raise PptxInspectError("Truncated central directory entry")
        if disk_start != 0:
            raise PptxInspectError("Multi-disk ZIP archives are not supported")

        extra_start = offset + 46 + name_length
        extra = data[extra_start : extra_start + extra_length]
        if uncompressed_32 == 0xFFFFFFFF:
            cursor = 0
            uncompressed_size = None
            while cursor < len(extra):
                if cursor + 4 > len(extra):
                    raise PptxInspectError("Malformed ZIP extra field")
                field_id, field_size = struct.unpack_from("<HH", extra, cursor)
                field_start = cursor + 4
                field_end = field_start + field_size
                if field_end > len(extra):
                    raise PptxInspectError("Truncated ZIP extra field")
                if field_id == 0x0001:
                    if field_size < 8:
                        raise PptxInspectError("ZIP64 size field is incomplete")
                    uncompressed_size = struct.unpack_from("<Q", extra, field_start)[0]
                    break
                cursor = field_end
            if uncompressed_size is None:
                raise PptxInspectError("ZIP64 uncompressed size is missing")
        else:
            uncompressed_size = uncompressed_32

        entry_count += 1
        if entry_count > MAX_ZIP_ENTRIES:
            raise PptxInspectError("PPTX exceeds the {} ZIP entry limit".format(MAX_ZIP_ENTRIES))
        total_uncompressed_bytes += uncompressed_size
        if total_uncompressed_bytes > MAX_TOTAL_UNCOMPRESSED_BYTES:
            raise PptxInspectError(
                "PPTX exceeds the {} total uncompressed size limit".format(
                    MAX_TOTAL_UNCOMPRESSED_BYTES
                )
            )
        offset = end

    if offset != data_size or entry_count != expected_entries:
        raise PptxInspectError("Central directory entry count or size is inconsistent")
    return {
        "entry_count": entry_count,
        "total_uncompressed_bytes": total_uncompressed_bytes,
        "central_directory_bytes": data_size,
    }


def _preflight_zip(path: Path) -> Dict[str, int]:
    """Bound the ZIP directory before ZipFile constructs its in-memory index."""
    path = Path(path)
    try:
        physical_size = path.stat().st_size
    except OSError as exc:
        raise PptxInspectError("Cannot stat PPTX file: {}".format(path)) from exc
    if physical_size > MAX_PPTX_FILE_BYTES:
        raise PptxInspectError(
            "PPTX exceeds the {} byte file size limit".format(MAX_PPTX_FILE_BYTES)
        )
    if physical_size < 22:
        raise PptxInspectError("PPTX file is too small to contain a ZIP directory")

    try:
        with path.open("rb") as source:
            tail_size = min(physical_size, MAX_EOCD_WINDOW_BYTES)
            source.seek(physical_size - tail_size)
            tail = source.read(tail_size)
            if len(tail) != tail_size:
                raise PptxInspectError("Could not read the PPTX ZIP trailer")

            trailer_index = tail.rfind(b"PK\x05\x06")
            eocd_fields = None
            while trailer_index >= 0:
                if trailer_index + 22 <= len(tail):
                    candidate = struct.unpack_from("<4s4H2LH", tail, trailer_index)
                    if trailer_index + 22 + candidate[7] == len(tail):
                        eocd_fields = candidate
                        break
                trailer_index = tail.rfind(b"PK\x05\x06", 0, trailer_index)
            if eocd_fields is None:
                raise PptxInspectError("PPTX ZIP end-of-central-directory record is missing")

            eocd_offset = physical_size - tail_size + trailer_index
            _, disk_number, central_disk, entries_disk, entries_total, cd_size32, cd_offset32, _ = eocd_fields
            zip64_needed = (
                disk_number == 0xFFFF
                or central_disk == 0xFFFF
                or entries_disk == 0xFFFF
                or entries_total == 0xFFFF
                or cd_size32 == 0xFFFFFFFF
                or cd_offset32 == 0xFFFFFFFF
            )
            directory_end = eocd_offset

            if zip64_needed:
                locator_offset = eocd_offset - 20
                if locator_offset < 0:
                    raise PptxInspectError("ZIP64 locator is missing")
                source.seek(locator_offset)
                locator_data = source.read(20)
                if len(locator_data) != 20:
                    raise PptxInspectError("ZIP64 locator is truncated")
                locator_sig, zip64_disk, zip64_offset, disk_count = struct.unpack(
                    "<4sLQL", locator_data
                )
                if locator_sig != b"PK\x06\x07" or zip64_disk != 0 or disk_count != 1:
                    raise PptxInspectError("Unsupported or malformed ZIP64 locator")
                source.seek(zip64_offset)
                zip64_data = source.read(56)
                if len(zip64_data) != 56:
                    raise PptxInspectError("ZIP64 end record is truncated")
                zip64_fields = struct.unpack("<4sQ2H2L4Q", zip64_data)
                if zip64_fields[0] != b"PK\x06\x06" or zip64_fields[1] < 44:
                    raise PptxInspectError("ZIP64 end record is malformed")
                if zip64_offset + 12 + zip64_fields[1] != locator_offset:
                    raise PptxInspectError("ZIP64 end record size is inconsistent")
                _, _, _, _, disk_number64, central_disk64, entries_disk64, entries_total, cd_size, cd_offset = zip64_fields
                if disk_number64 != 0 or central_disk64 != 0 or entries_disk64 != entries_total:
                    raise PptxInspectError("Multi-disk ZIP64 archives are not supported")
                directory_end = zip64_offset
            else:
                if disk_number != 0 or central_disk != 0 or entries_disk != entries_total:
                    raise PptxInspectError("Multi-disk ZIP archives are not supported")
                entries_total = entries_disk
                cd_size = cd_size32
                cd_offset = cd_offset32

            if entries_total > MAX_ZIP_ENTRIES:
                raise PptxInspectError(
                    "PPTX exceeds the {} ZIP entry limit".format(MAX_ZIP_ENTRIES)
                )
            if cd_size > MAX_CENTRAL_DIRECTORY_BYTES:
                raise PptxInspectError(
                    "PPTX exceeds the {} byte central directory limit".format(
                        MAX_CENTRAL_DIRECTORY_BYTES
                    )
                )
            concat_offset = directory_end - cd_size - cd_offset
            if concat_offset < 0:
                raise PptxInspectError("Central directory offset is outside the PPTX file")
            central_start = cd_offset + concat_offset
            if central_start + cd_size != directory_end or central_start + cd_size > physical_size:
                raise PptxInspectError("Central directory bounds are inconsistent")
            source.seek(central_start)
            central_data = source.read(cd_size)
            if len(central_data) != cd_size:
                raise PptxInspectError("Central directory is truncated")
    except OSError as exc:
        raise PptxInspectError("Cannot read PPTX ZIP directory: {}".format(path)) from exc

    summary = _central_directory_summary(central_data, entries_total)
    summary["physical_file_bytes"] = physical_size
    return summary


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _parse_xml(archive: zipfile.ZipFile, member: str) -> ET.Element:
    try:
        info = archive.getinfo(member)
    except KeyError as exc:
        raise PptxInspectError("PPTX is missing required part: {}".format(member)) from exc

    if info.file_size > MAX_XML_BYTES:
        raise PptxInspectError(
            "XML part exceeds the {} MiB uncompressed byte limit: {}".format(
                MAX_XML_BYTES // (1024 * 1024), member
            )
        )
    try:
        with archive.open(member, "r") as stream:
            data = stream.read(MAX_XML_BYTES + 1)
    except (
        EOFError,
        NotImplementedError,
        OSError,
        RuntimeError,
        zipfile.BadZipFile,
        zlib.error,
    ) as exc:
        raise PptxInspectError("Could not read PPTX part: {}".format(member)) from exc
    if len(data) > MAX_XML_BYTES:
        raise PptxInspectError(
            "XML part exceeds the {} MiB uncompressed byte limit: {}".format(
                MAX_XML_BYTES // (1024 * 1024), member
            )
        )

    _validate_xml_encoding(data, member)
    _require_safe_expat()
    _preflight_xml(data, member)
    try:
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise PptxInspectError("Invalid XML in PPTX part: {}".format(member)) from exc


def _slide_part_path(target: str) -> str:
    target_path = unquote(target.split("#", 1)[0].split("?", 1)[0])
    if target_path.startswith("/"):
        return posixpath.normpath(target_path.lstrip("/"))
    return posixpath.normpath(posixpath.join("ppt", target_path))


def _read_slide_parts(archive: zipfile.ZipFile) -> List[str]:
    presentation_path = "ppt/presentation.xml"
    relationships_path = "ppt/_rels/presentation.xml.rels"
    presentation = _parse_xml(archive, presentation_path)
    relationships = _parse_xml(archive, relationships_path)

    relations_by_id = {}
    for relation in relationships.findall("rel:Relationship", NS):
        relation_id = relation.attrib.get("Id")
        if relation_id:
            relations_by_id[relation_id] = relation

    slide_list = presentation.find("p:sldIdLst", NS)
    if slide_list is None:
        return []

    slide_ids = slide_list.findall("p:sldId", NS)
    if len(slide_ids) > MAX_SLIDES:
        raise PptxInspectError(
            "Presentation exceeds the {} slide limit".format(MAX_SLIDES)
        )

    parts = []
    seen_parts = set()
    for slide_id in slide_ids:
        relation_id = slide_id.attrib.get("{" + R_NS + "}id")
        relation = relations_by_id.get(relation_id) if relation_id else None
        if (
            relation is None
            or relation.attrib.get("TargetMode") == "External"
            or relation.attrib.get("Type") not in SLIDE_REL_TYPES
        ):
            raise PptxInspectError(
                "A slide is missing a valid internal slide relationship in presentation.xml.rels"
            )
        target = relation.attrib.get("Target")
        if not target:
            raise PptxInspectError("A slide relationship has no target")
        part = _slide_part_path(target)
        if not part.startswith("ppt/slides/"):
            raise PptxInspectError(
                "Slide relationship target is outside ppt/slides: {}".format(target)
            )
        if part in seen_parts:
            raise PptxInspectError(
                "Presentation references one slide part more than once: {}".format(part)
            )
        seen_parts.add(part)
        parts.append(part)
    return parts


def _shape_text(node: ET.Element) -> str:
    paragraphs = []
    for paragraph in node.iter("{" + A_NS + "}p"):
        text = "".join(
            text_node.text or "" for text_node in paragraph.iter("{" + A_NS + "}t")
        )
        if text:
            paragraphs.append(text)
    return "\n".join(paragraphs)


def _bounded_text(text: str, text_limit: Optional[int]) -> Tuple[str, bool]:
    if text_limit is None or len(text) <= text_limit:
        return text, False
    if text_limit == 1:
        return "…", True
    return text[: text_limit - 1] + "…", True


def _geometry(node: ET.Element) -> Optional[str]:
    preset = node.find("./p:spPr/a:prstGeom", NS)
    if preset is not None:
        return preset.attrib.get("prst")
    custom = node.find("./p:spPr/a:custGeom", NS)
    if custom is not None:
        return "custom"
    return None


def _shape_record(
    node: ET.Element, parent_group_id: Optional[str], text_limit: Optional[int]
) -> Optional[Dict[str, object]]:
    local = _local_name(node.tag)
    specification = SHAPE_TAGS.get(local)
    if specification is None:
        return None
    non_visual_tag, shape_type = specification
    properties = node.find("./p:{}/p:cNvPr".format(non_visual_tag), NS)
    if properties is None:
        return None

    raw_text = _shape_text(node)
    text, truncated = _bounded_text(raw_text, text_limit)
    raw_name = properties.attrib.get("name", "")
    name, name_truncated = _bounded_text(raw_name, DEFAULT_NAME_LIMIT)
    record = {
        "id": properties.attrib.get("id", ""),
        "name": name,
        "name_length": len(raw_name),
        "name_truncated": name_truncated,
        "type": shape_type,
        "text": text,
        "text_length": len(raw_text),
        "text_truncated": truncated,
        "animation_refs": [],
    }
    if parent_group_id is not None:
        record["parent_group_id"] = parent_group_id
    geometry = _geometry(node)
    if geometry:
        record["geometry"] = geometry
    if local == "graphicFrame":
        if node.find(".//a:tbl", NS) is not None:
            record["graphic_type"] = "table"
        elif node.find(".//a:graphicData", NS) is not None:
            record["graphic_type"] = "graphic"
    return record


class _OutputBudget:
    def __init__(self) -> None:
        self.total_records = 0
        self.total_animation_links = 0
        self.total_text_chars = 0
        self.slide_records = 0
        self.slide_animation_links = 0

    def begin_slide(self) -> None:
        self.slide_records = 0
        self.slide_animation_links = 0

    def add_record(self) -> None:
        if self.slide_records >= MAX_OUTPUT_RECORDS_PER_SLIDE:
            raise PptxInspectError(
                "Slide exceeds the {} output record limit".format(
                    MAX_OUTPUT_RECORDS_PER_SLIDE
                )
            )
        if self.total_records >= MAX_TOTAL_OUTPUT_RECORDS:
            raise PptxInspectError(
                "Report exceeds the {} total output record limit".format(
                    MAX_TOTAL_OUTPUT_RECORDS
                )
            )
        self.slide_records += 1
        self.total_records += 1

    def add_text(self, character_count: int) -> None:
        if self.total_text_chars + character_count > MAX_TOTAL_TEXT_CHARS:
            raise PptxInspectError(
                "Report exceeds the {} character text output limit".format(
                    MAX_TOTAL_TEXT_CHARS
                )
            )
        self.total_text_chars += character_count

    def add_animation_link(self) -> None:
        if self.slide_animation_links >= MAX_ANIMATION_LINKS_PER_SLIDE:
            raise PptxInspectError(
                "Slide exceeds the {} animation link limit".format(
                    MAX_ANIMATION_LINKS_PER_SLIDE
                )
            )
        if self.total_animation_links >= MAX_TOTAL_ANIMATION_LINKS:
            raise PptxInspectError(
                "Report exceeds the {} total animation link limit".format(
                    MAX_TOTAL_ANIMATION_LINKS
                )
            )
        self.slide_animation_links += 1
        self.total_animation_links += 1


def _slide_shapes(
    slide_root: ET.Element, text_limit: Optional[int], budget: _OutputBudget
) -> List[Dict[str, object]]:
    shape_tree = slide_root.find(".//p:spTree", NS)
    if shape_tree is None:
        return []

    shapes: List[Dict[str, object]] = []

    def visit(container: ET.Element, parent_group_id: Optional[str] = None) -> None:
        for child in list(container):
            local = _local_name(child.tag)
            if local not in SHAPE_TAGS:
                continue
            record = _shape_record(child, parent_group_id, text_limit)
            if record is None:
                continue
            budget.add_record()
            budget.add_text(len(record["text"]))
            shapes.append(record)
            if local == "grpSp":
                visit(child, str(record["id"]))

    visit(shape_tree)
    return shapes


def _attribute_map(element: ET.Element) -> Dict[str, str]:
    attributes = {}
    for key, value in element.attrib.items():
        name = _local_name(key)
        attributes[name] = value[:160] + "…" if len(value) > 160 else value
    return attributes


def _bounded_subtree(root: ET.Element, work_budget: List[int]) -> Iterable[ET.Element]:
    stack = [root]
    while stack:
        node = stack.pop()
        work_budget[0] += 1
        if work_budget[0] > MAX_ANIMATION_TRAVERSAL_STEPS:
            raise PptxInspectError(
                "Slide exceeds the {} animation traversal step limit".format(
                    MAX_ANIMATION_TRAVERSAL_STEPS
                )
            )
        yield node
        stack.extend(reversed(list(node)))


def _animation_records(
    slide_root: ET.Element, budget: _OutputBudget
) -> List[Dict[str, object]]:
    timing_root = slide_root.find("p:timing", NS)
    if timing_root is None:
        return []

    timing_tree_nodes = list(timing_root.iter())
    parents: Dict[ET.Element, ET.Element] = {}
    for parent in timing_tree_nodes:
        for child in list(parent):
            parents[child] = parent

    animation_elements = []
    operation_count = 0
    for element in timing_tree_nodes:
        local = _local_name(element.tag)
        if local in ANIMATION_TAGS:
            if len(animation_elements) >= MAX_ANIMATION_ELEMENTS_PER_SLIDE:
                raise PptxInspectError(
                    "Slide exceeds the {} animation element limit".format(
                        MAX_ANIMATION_ELEMENTS_PER_SLIDE
                    )
                )
            animation_elements.append(element)
        if local in ANIMATION_OPERATION_TAGS:
            operation_count += 1
            if operation_count > MAX_ANIMATION_OPERATIONS_PER_SLIDE:
                raise PptxInspectError(
                    "Slide exceeds the {} animation operation limit".format(
                        MAX_ANIMATION_OPERATIONS_PER_SLIDE
                    )
                )

    contains_target: Dict[ET.Element, bool] = {}
    for element in reversed(timing_tree_nodes):
        contains_target[element] = _local_name(element.tag) in TARGET_TAGS or any(
            contains_target.get(child, False) for child in list(element)
        )

    candidates = [
        element
        for element in animation_elements
        if _local_name(element.tag) in ANIMATION_OPERATION_TAGS
    ]
    records: List[Dict[str, object]] = []
    traversal_work = [0]
    for element in candidates:
        descendants = list(_bounded_subtree(element, traversal_work))
        nested_animation = any(
            descendant is not element
            and _local_name(descendant.tag) in ANIMATION_OPERATION_TAGS
            and contains_target.get(descendant, False)
            for descendant in descendants
        )
        if nested_animation:
            continue

        target_elements = [item for item in descendants if _local_name(item.tag) in TARGET_TAGS]
        target_shape_ids = []
        target_shape_id_set = set()
        targets = []
        for target in target_elements:
            attrs = _attribute_map(target)
            target_type = _local_name(target.tag)
            targets.append({"type": target_type, "attributes": attrs})
            shape_id = attrs.get("spid")
            if (
                target_type == "spTgt"
                and shape_id is not None
                and shape_id not in target_shape_id_set
            ):
                target_shape_id_set.add(shape_id)
                target_shape_ids.append(shape_id)

        ancestors = []
        parent = parents.get(element)
        while parent is not None:
            if _local_name(parent.tag) == "cTn":
                ancestors.append(parent)
            parent = parents.get(parent)
        ancestors.reverse()
        descendant_timing = [item for item in descendants if _local_name(item.tag) == "cTn"]
        timing_chain = ancestors + descendant_timing
        timing = [_attribute_map(item) for item in timing_chain]

        conditions = []
        seen_conditions: Set[Tuple[Tuple[str, str], ...]] = set()
        for timing_node in timing_chain:
            for condition in _bounded_subtree(timing_node, traversal_work):
                if _local_name(condition.tag) != "cond":
                    continue
                attrs = _attribute_map(condition)
                key = tuple(sorted(attrs.items()))
                if key not in seen_conditions:
                    seen_conditions.add(key)
                    conditions.append(attrs)

        budget.add_record()
        records.append(
            {
                "xml_order": len(records) + 1,
                "element": _local_name(element.tag),
                "attributes": _attribute_map(element),
                "target_shape_ids": target_shape_ids,
                "targets": targets,
                "timing": timing,
                "conditions": conditions,
            }
        )
    return records


def _inspect_slide(
    archive: zipfile.ZipFile,
    part: str,
    number: int,
    text_limit: Optional[int],
    budget: _OutputBudget,
) -> Dict[str, object]:
    budget.begin_slide()
    root = _parse_xml(archive, part)
    shapes = _slide_shapes(root, text_limit, budget)
    animations = _animation_records(root, budget)
    shapes_by_id = {str(shape["id"]): shape for shape in shapes}
    animation_link_count = 0
    for animation in animations:
        for shape_id in animation["target_shape_ids"]:
            shape = shapes_by_id.get(shape_id)
            if shape is not None:
                budget.add_animation_link()
                animation_link_count += 1
                shape["animation_refs"].append(animation["xml_order"])
    return {
        "number": number,
        "part": part,
        "shape_count": len(shapes),
        "shapes": shapes,
        "animation_count": len(animations),
        "animation_link_count": animation_link_count,
        "animations": animations,
    }


def inspect_pptx(
    path: Path,
    slide_numbers: Optional[Sequence[int]] = None,
    text_limit: Optional[int] = DEFAULT_TEXT_LIMIT,
    full_text: bool = False,
) -> Dict[str, object]:
    """Inspect slides without modifying the source PPTX.

    Slide numbers are one-based and follow presentation.xml order. Text is
    limited to 160 characters by default; ``full_text`` opts into longer text
    output subject to the report output limits. ``text_limit=None`` disables
    the per-shape preview limit but not the report-wide output limit.
    """
    path = Path(path)
    if text_limit is not None and text_limit < 1:
        raise PptxInspectError("text_limit must be at least 1")
    effective_limit = None if full_text else text_limit
    try:
        _preflight_zip(path)
        archive = zipfile.ZipFile(str(path), mode="r")
    except (OSError, zipfile.BadZipFile) as exc:
        raise PptxInspectError("Input is not a readable PPTX/ZIP file: {}".format(path)) from exc

    with archive:
        parts = _read_slide_parts(archive)
        all_numbers = list(range(1, len(parts) + 1))
        if slide_numbers is None:
            selected = set(all_numbers)
        else:
            requested = set(slide_numbers)
            if any(number < 1 for number in requested):
                raise PptxInspectError("Slide numbers start at 1")
            unknown = sorted(requested.difference(all_numbers))
            if unknown:
                raise PptxInspectError(
                    "Slide number(s) outside this deck: {}".format(
                        ", ".join(str(number) for number in unknown)
                    )
                )
            selected = requested

        slides = []
        budget = _OutputBudget()
        for index, part in enumerate(parts, start=1):
            if index not in selected:
                continue
            slide = _inspect_slide(archive, part, index, effective_limit, budget)
            slides.append(slide)
    return {"slide_count": len(parts), "slide_numbers": all_numbers, "slides": slides}


def _positive_int(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a positive integer") from exc
    if parsed < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return parsed


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="List PowerPoint slides, shapes, text previews, and existing animations."
    )
    parser.add_argument("pptx", type=Path, help="PPTX file to inspect (read-only)")
    parser.add_argument(
        "--slide",
        action="append",
        type=_positive_int,
        dest="slides",
        help="inspect one slide number; repeat for multiple slides",
    )
    parser.add_argument(
        "--list-slides",
        action="store_true",
        help="only print the deck's one-based slide numbers",
    )
    parser.add_argument(
        "--text-limit",
        type=_positive_int,
        default=DEFAULT_TEXT_LIMIT,
        help="maximum text characters per shape (default: {})".format(DEFAULT_TEXT_LIMIT),
    )
    parser.add_argument(
        "--full-text",
        action="store_true",
        help="include complete text from every shape; may expose personal data",
    )
    args = parser.parse_args(argv)

    try:
        report = inspect_pptx(
            args.pptx,
            slide_numbers=args.slides,
            text_limit=args.text_limit,
            full_text=args.full_text,
        )
    except PptxInspectError as exc:
        print("pptx_inspect: {}".format(exc), file=sys.stderr)
        return 2

    if args.list_slides:
        report = {"slide_count": report["slide_count"], "slide_numbers": report["slide_numbers"]}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
