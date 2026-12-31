"""Behavior tests for the standalone PPTX inspector."""

import io
import json
import struct
import tempfile
import unittest
import zlib
import zipfile
from pathlib import Path
from unittest import mock

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "motion/scripts"))
import pptx_inspect


P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
SLIDE_REL_TYPE = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide"
)


def _shape(shape_id, name, text="", geometry="rect"):
    text_xml = ""
    if text:
        text_xml = (
            "<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>"
            + text
            + "</a:t></a:r></a:p></p:txBody>"
        )
    return (
        f'<p:sp><p:nvSpPr><p:cNvPr id="{shape_id}" name="{name}"/>'
        "<p:cNvSpPr/><p:nvPr/></p:nvSpPr>"
        f'<p:spPr><a:prstGeom prst="{geometry}"><a:avLst/>'
        f"</a:prstGeom></p:spPr>{text_xml}</p:sp>"
    )


def _slide(shape_xml, animation_xml=""):
    return (
        f'<p:sld xmlns:p="{P_NS}" xmlns:a="{A_NS}">'
        "<p:cSld><p:spTree>"
        '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/>'
        "<p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>"
        f"{shape_xml}</p:spTree></p:cSld>{animation_xml}</p:sld>"
    )


def _write_fixture(
    path,
    relation_a_type=SLIDE_REL_TYPE,
    relation_a_target="slides/slide8.xml",
    relation_b_target="slides/slide2.xml",
    extra_animation_targets=0,
    add_extra_target_shapes=True,
):
    long_text = "synthetic " * 40
    extra_target_ids = list(range(1000, 1000 + extra_animation_targets))
    extra_target_xml = "".join(
        '<p:spTgt spid="{}"/>'.format(shape_id) for shape_id in extra_target_ids
    )
    if extra_target_ids:
        extra_target_xml += '<p:spTgt spid="5"/>'
    extra_shapes_xml = ""
    if add_extra_target_shapes:
        extra_shapes_xml = "".join(
            _shape(shape_id, "Extra target {}".format(shape_id))
            for shape_id in extra_target_ids
        )
    slide_one = _slide(
        _shape(5, "Card", long_text)
        + (
            '<p:pic><p:nvPicPr><p:cNvPr id="9" name="Photo"/>'
            "<p:cNvPicPr/><p:nvPr/></p:nvPicPr><p:blipFill/>"
            "<p:spPr/></p:pic>"
        )
        + (
            '<p:grpSp><p:nvGrpSpPr><p:cNvPr id="10" name="Group"/>'
            "<p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>"
            + _shape(12, "Child", "inside group", "ellipse")
            + "</p:grpSp>"
        )
        + extra_shapes_xml,
        """
        <p:timing><p:tnLst><p:par>
          <p:cTn id="1" dur="indefinite" nodeType="tmRoot">
            <p:childTnLst><p:par>
              <p:cTn id="2" dur="400" presetClass="entr" presetID="10"
                     presetSubtype="0">
                <p:childTnLst><p:animEffect transition="in" filter="fade">
                  <p:cBhvr><p:cTn id="3" dur="400" fill="hold"/>
                    <p:tgtEl><p:spTgt spid="5"/></p:tgtEl>
                    <p:attrNameLst><p:attrName>style.visibility</p:attrName>
                    </p:attrNameLst>
                  </p:cBhvr>
                </p:animEffect>
                <p:set><p:cBhvr><p:cTn id="4" dur="0" fill="hold"/>
                  <p:tgtEl><p:spTgt spid="5"/></p:tgtEl>
                  <p:attrNameLst><p:attrName>style.visibility</p:attrName>
                  </p:attrNameLst>
                </p:cBhvr></p:set></p:childTnLst>
              </p:cTn>
            </p:par></p:childTnLst>
          </p:cTn>
        </p:par></p:tnLst></p:timing>
        """.replace(
            '<p:tgtEl><p:spTgt spid="5"/></p:tgtEl>',
            '<p:tgtEl><p:spTgt spid="5"/>'
            + extra_target_xml
            + "</p:tgtEl>",
            1,
        ),
    )
    slide_two = _slide(_shape(2, "Second slide shape", "small"))
    presentation = (
        f'<p:presentation xmlns:p="{P_NS}" xmlns:r="{R_NS}">'
        '<p:sldIdLst><p:sldId id="256" r:id="rIdA"/>'
        '<p:sldId id="257" r:id="rIdB"/></p:sldIdLst></p:presentation>'
    )
    relationships = (
        f'<Relationships xmlns="{PKG_REL_NS}">'
        f'<Relationship Id="rIdA" Type="{relation_a_type}" '
        f'Target="{relation_a_target}"/>'
        f'<Relationship Id="rIdB" Type="{SLIDE_REL_TYPE}" '
        f'Target="{relation_b_target}"/>'
        "</Relationships>"
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("ppt/presentation.xml", presentation)
        archive.writestr("ppt/_rels/presentation.xml.rels", relationships)
        archive.writestr("ppt/slides/slide8.xml", slide_one)
        archive.writestr("ppt/slides/slide2.xml", slide_two)


class InspectPptxTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.path = Path(self.temp_dir.name) / "fixture.pptx"
        _write_fixture(self.path)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_lists_shapes_in_presentation_order_with_bounded_text(self):
        report = pptx_inspect.inspect_pptx(self.path)

        self.assertEqual(report["slide_numbers"], [1, 2])
        first = report["slides"][0]
        shapes_by_id = {shape["id"]: shape for shape in first["shapes"]}
        self.assertEqual(shapes_by_id["5"]["name"], "Card")
        self.assertEqual(shapes_by_id["5"]["type"], "shape")
        self.assertEqual(len(shapes_by_id["5"]["text"]), 160)
        self.assertTrue(shapes_by_id["5"]["text_truncated"])
        self.assertEqual(shapes_by_id["9"]["type"], "picture")
        self.assertEqual(shapes_by_id["12"]["parent_group_id"], "10")

    def test_reports_animation_effect_and_target_shape(self):
        report = pptx_inspect.inspect_pptx(self.path)

        animation = report["slides"][0]["animations"][0]
        self.assertEqual(animation["element"], "animEffect")
        self.assertEqual(animation["target_shape_ids"], ["5"])
        self.assertEqual(animation["attributes"]["filter"], "fade")
        self.assertIn("400", [item.get("dur") for item in animation["timing"]])
        shape = report["slides"][0]["shapes"][0]
        self.assertEqual(shape["animation_refs"], [1, 2])
        self.assertNotIn("animations", shape)
        self.assertEqual(
            [report["slides"][0]["animations"][ref - 1]["xml_order"] for ref in shape["animation_refs"]],
            [1, 2],
        )

    def test_many_shape_targets_use_deduplicated_ids_and_compact_references(self):
        _write_fixture(self.path, extra_animation_targets=100)

        report = pptx_inspect.inspect_pptx(self.path)

        slide = report["slides"][0]
        first_animation = slide["animations"][0]
        self.assertEqual(len(first_animation["target_shape_ids"]), 101)
        self.assertEqual(first_animation["target_shape_ids"][0], "5")
        self.assertEqual(first_animation["target_shape_ids"][-1], "1099")
        card = next(shape for shape in slide["shapes"] if shape["id"] == "5")
        self.assertEqual(card["animation_refs"], [1, 2])
        extra_shapes = [shape for shape in slide["shapes"] if int(shape["id"]) >= 1000]
        self.assertEqual(len(extra_shapes), 100)
        self.assertTrue(all(shape["animation_refs"] == [1] for shape in extra_shapes))
        self.assertLess(len(json.dumps(report)), 100_000)

    def test_large_target_list_deduplicates_shape_ids(self):
        _write_fixture(
            self.path,
            extra_animation_targets=3000,
            add_extra_target_shapes=False,
        )

        report = pptx_inspect.inspect_pptx(self.path)

        targets = report["slides"][0]["animations"][0]["target_shape_ids"]
        self.assertEqual(len(targets), 3001)
        self.assertEqual(targets[0], "5")
        self.assertEqual(targets[-1], "3999")

    def test_rejects_duplicate_presentation_slide_part_references(self):
        _write_fixture(self.path, relation_b_target="slides/slide8.xml")

        with mock.patch.object(
            pptx_inspect, "_inspect_slide", side_effect=AssertionError("slide was parsed")
        ):
            with self.assertRaisesRegex(
                pptx_inspect.PptxInspectError, "references one slide part more than once"
            ):
                pptx_inspect.inspect_pptx(self.path)

    def test_animation_records_expose_xml_order_not_playback_order(self):
        report = pptx_inspect.inspect_pptx(self.path)

        animations = report["slides"][0]["animations"]
        self.assertEqual([item["xml_order"] for item in animations], [1, 2])
        self.assertEqual([item["element"] for item in animations], ["animEffect", "set"])

    def test_selects_slide_numbers_and_can_return_full_text(self):
        report = pptx_inspect.inspect_pptx(
            self.path, slide_numbers=[2], full_text=True
        )

        self.assertEqual(report["slide_numbers"], [1, 2])
        self.assertEqual([slide["number"] for slide in report["slides"]], [2])
        self.assertEqual(report["slides"][0]["shapes"][0]["text"], "small")

    def test_rejects_non_slide_relationship_for_a_slide_id(self):
        _write_fixture(
            self.path,
            relation_a_type=(
                "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide"
            ),
        )

        with self.assertRaisesRegex(pptx_inspect.PptxInspectError, "slide relationship"):
            pptx_inspect.inspect_pptx(self.path)

    def test_rejects_normalized_slide_target_outside_slides_directory(self):
        _write_fixture(self.path, relation_a_target="slides/%2e%2e/notes.xml")

        with self.assertRaisesRegex(pptx_inspect.PptxInspectError, "ppt/slides"):
            pptx_inspect.inspect_pptx(self.path)


class XmlReadSafetyTests(unittest.TestCase):
    class _Info:
        file_size = 0

    class _Archive:
        def __init__(self, stream):
            self.stream = stream

        def getinfo(self, member):
            return XmlReadSafetyTests._Info()

        def open(self, member, mode):
            self.member = member
            self.mode = mode
            return self.stream

    class _RecordingStream(io.BytesIO):
        def read(self, size=-1):
            self.requested_size = size
            return super().read(size)

    class _BrokenStream(io.BytesIO):
        def read(self, size=-1):
            raise zlib.error("synthetic decompression failure")

    def test_reads_at_most_limit_plus_one_and_rejects_over_limit_xml(self):
        stream = self._RecordingStream(b"12345")
        archive = self._Archive(stream)

        with mock.patch.object(pptx_inspect, "MAX_XML_BYTES", 4):
            with self.assertRaisesRegex(pptx_inspect.PptxInspectError, "byte limit"):
                pptx_inspect._parse_xml(archive, "ppt/slides/slide1.xml")

        self.assertEqual(stream.requested_size, 5)
        self.assertEqual(archive.mode, "r")

    def test_wraps_decompression_failure_as_inspection_error(self):
        archive = self._Archive(self._BrokenStream())

        with mock.patch.object(pptx_inspect, "MAX_XML_BYTES", 4):
            with self.assertRaisesRegex(pptx_inspect.PptxInspectError, "Could not read"):
                pptx_inspect._parse_xml(archive, "ppt/slides/slide1.xml")

    def test_rejects_utf16_entity_with_bom_before_xml_parsers(self):
        xml = (
            '<?xml version="1.0" encoding="UTF-16"?>'
            '<!DOCTYPE root [<!ENTITY secret "expanded">]><root>&secret;</root>'
        ).encode("utf-16")
        archive = self._Archive(self._RecordingStream(xml))

        with mock.patch.object(
            pptx_inspect.pyexpat, "ParserCreate", side_effect=AssertionError("parser called")
        ), mock.patch.object(
            pptx_inspect.ET, "fromstring", side_effect=AssertionError("parser called")
        ):
            with self.assertRaisesRegex(pptx_inspect.PptxInspectError, "UTF-8/ASCII"):
                pptx_inspect._parse_xml(archive, "ppt/slides/slide1.xml")

    def test_rejects_utf16_nul_bytes_without_bom_before_xml_parsers(self):
        xml = (
            '<?xml version="1.0" encoding="UTF-16"?><root/>'
        ).encode("utf-16-le")
        archive = self._Archive(self._RecordingStream(xml))

        with mock.patch.object(
            pptx_inspect.pyexpat, "ParserCreate", side_effect=AssertionError("parser called")
        ), mock.patch.object(
            pptx_inspect.ET, "fromstring", side_effect=AssertionError("parser called")
        ):
            with self.assertRaisesRegex(pptx_inspect.PptxInspectError, "UTF-8/ASCII"):
                pptx_inspect._parse_xml(archive, "ppt/slides/slide1.xml")

    def test_rejects_non_utf8_encoding_declaration_before_xml_parsers(self):
        xml = b'<?xml version="1.0" encoding="UTF-16"?><root/>'
        archive = self._Archive(self._RecordingStream(xml))

        with mock.patch.object(
            pptx_inspect.pyexpat, "ParserCreate", side_effect=AssertionError("parser called")
        ), mock.patch.object(
            pptx_inspect.ET, "fromstring", side_effect=AssertionError("parser called")
        ):
            with self.assertRaisesRegex(pptx_inspect.PptxInspectError, "UTF-8/ASCII"):
                pptx_inspect._parse_xml(archive, "ppt/slides/slide1.xml")

    def test_accepts_utf8_bom_and_declaration(self):
        xml = b'\xef\xbb\xbf<?xml version="1.0" encoding="UTF-8"?><root>ok</root>'
        archive = self._Archive(self._RecordingStream(xml))

        root = pptx_inspect._parse_xml(archive, "ppt/slides/slide1.xml")

        self.assertEqual(root.tag, "root")

    def test_rejects_dtd_with_safe_expat_preflight(self):
        xml = b'<!DOCTYPE root [<!ENTITY secret "expanded">]><root>&secret;</root>'
        archive = self._Archive(self._RecordingStream(xml))

        with self.assertRaisesRegex(pptx_inspect.PptxInspectError, "DTD"):
            pptx_inspect._parse_xml(archive, "ppt/slides/slide1.xml")

    def test_rejects_old_expat_runtime_before_xml_parsing(self):
        archive = self._Archive(self._RecordingStream(b"<root/>"))

        with mock.patch.object(pptx_inspect.pyexpat, "EXPAT_VERSION", "expat_2.2.8"), mock.patch.object(
            pptx_inspect.pyexpat,
            "ParserCreate",
            side_effect=AssertionError("parser called"),
        ), mock.patch.object(
            pptx_inspect.ET, "fromstring", side_effect=AssertionError("parser called")
        ):
            with self.assertRaisesRegex(pptx_inspect.PptxInspectError, "2.6.0 or newer"):
                pptx_inspect._parse_xml(archive, "ppt/slides/slide1.xml")

    def test_element_limit_is_checked_before_tree_construction(self):
        archive = self._Archive(self._RecordingStream(b"<root><a/><b/><c/></root>"))

        with mock.patch.object(pptx_inspect, "MAX_XML_ELEMENTS_PER_PART", 3), mock.patch.object(
            pptx_inspect.ET, "fromstring", side_effect=AssertionError("tree parser called")
        ):
            with self.assertRaisesRegex(pptx_inspect.PptxInspectError, "element limit"):
                pptx_inspect._parse_xml(archive, "ppt/slides/slide1.xml")

    def test_depth_limit_is_checked_before_tree_construction(self):
        archive = self._Archive(self._RecordingStream(b"<root><a><b/></a></root>"))

        with mock.patch.object(pptx_inspect, "MAX_XML_DEPTH", 2), mock.patch.object(
            pptx_inspect.ET, "fromstring", side_effect=AssertionError("tree parser called")
        ):
            with self.assertRaisesRegex(pptx_inspect.PptxInspectError, "depth limit"):
                pptx_inspect._parse_xml(archive, "ppt/slides/slide1.xml")


class ZipPreflightTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.path = Path(self.temp_dir.name) / "fixture.pptx"
        _write_fixture(self.path)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_reports_bounded_zip_summary_before_archive_open(self):
        summary = pptx_inspect._preflight_zip(self.path)

        self.assertEqual(summary["entry_count"], 4)
        self.assertGreater(summary["total_uncompressed_bytes"], 0)
        self.assertGreater(summary["central_directory_bytes"], 0)

    def test_preflights_zip64_end_records(self):
        raw = bytearray(self.path.read_bytes())
        eocd = raw.rfind(b"PK\x05\x06")
        fields = struct.unpack_from("<4s4H2LH", raw, eocd)
        entries = fields[4]
        central_size = fields[5]
        central_offset = fields[6]
        comment_length = fields[7]
        zip64_record = struct.pack(
            "<4sQ2H2L4Q",
            b"PK\x06\x06",
            44,
            45,
            45,
            0,
            0,
            entries,
            entries,
            central_size,
            central_offset,
        )
        locator = struct.pack("<4sLQL", b"PK\x06\x07", 0, eocd, 1)
        standard_eocd = bytearray(raw[eocd:])
        struct.pack_into(
            "<4H2LH",
            standard_eocd,
            4,
            0,
            0,
            0xFFFF,
            0xFFFF,
            0xFFFFFFFF,
            0xFFFFFFFF,
            comment_length,
        )
        self.path.write_bytes(raw[:eocd] + zip64_record + locator + standard_eocd)

        summary = pptx_inspect._preflight_zip(self.path)

        self.assertEqual(summary["entry_count"], entries)
        with zipfile.ZipFile(self.path) as archive:
            self.assertIsNone(archive.testzip())

    def test_rejects_physical_size_before_zipfile_constructor(self):
        with mock.patch.object(pptx_inspect, "MAX_PPTX_FILE_BYTES", 1), mock.patch.object(
            pptx_inspect.zipfile, "ZipFile", side_effect=AssertionError("ZipFile constructed")
        ):
            with self.assertRaisesRegex(pptx_inspect.PptxInspectError, "file size limit"):
                pptx_inspect.inspect_pptx(self.path)

    def test_rejects_central_directory_size_before_zipfile_constructor(self):
        with mock.patch.object(pptx_inspect, "MAX_CENTRAL_DIRECTORY_BYTES", 1), mock.patch.object(
            pptx_inspect.zipfile, "ZipFile", side_effect=AssertionError("ZipFile constructed")
        ):
            with self.assertRaisesRegex(pptx_inspect.PptxInspectError, "central directory limit"):
                pptx_inspect.inspect_pptx(self.path)

    def test_rejects_entry_count_before_zipfile_constructor(self):
        with mock.patch.object(pptx_inspect, "MAX_ZIP_ENTRIES", 3), mock.patch.object(
            pptx_inspect.zipfile, "ZipFile", side_effect=AssertionError("ZipFile constructed")
        ):
            with self.assertRaisesRegex(pptx_inspect.PptxInspectError, "ZIP entry limit"):
                pptx_inspect.inspect_pptx(self.path)

    def test_rejects_total_uncompressed_bytes_before_zipfile_constructor(self):
        with mock.patch.object(
            pptx_inspect, "MAX_TOTAL_UNCOMPRESSED_BYTES", 1
        ), mock.patch.object(
            pptx_inspect.zipfile, "ZipFile", side_effect=AssertionError("ZipFile constructed")
        ):
            with self.assertRaisesRegex(
                pptx_inspect.PptxInspectError, "total uncompressed size limit"
            ):
                pptx_inspect.inspect_pptx(self.path)

    def test_rejects_malformed_central_directory_before_zipfile_constructor(self):
        raw = bytearray(self.path.read_bytes())
        eocd = raw.rfind(b"PK\x05\x06")
        self.assertGreaterEqual(eocd, 0)
        raw[eocd + 12 : eocd + 16] = b"\x00\x00\x00\x00"
        self.path.write_bytes(raw)

        with mock.patch.object(
            pptx_inspect.zipfile, "ZipFile", side_effect=AssertionError("ZipFile constructed")
        ):
            with self.assertRaisesRegex(pptx_inspect.PptxInspectError, "(?i)central directory"):
                pptx_inspect.inspect_pptx(self.path)


class AnimationTraversalLimitTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.path = Path(self.temp_dir.name) / "fixture.pptx"
        _write_fixture(self.path)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_limits_animation_operations_before_nested_walks(self):
        with zipfile.ZipFile(self.path) as archive:
            root = pptx_inspect._parse_xml(archive, "ppt/slides/slide8.xml")

        with mock.patch.object(pptx_inspect, "MAX_ANIMATION_OPERATIONS_PER_SLIDE", 1), mock.patch.object(
            pptx_inspect, "_bounded_subtree", side_effect=AssertionError("nested traversal started")
        ):
            with self.assertRaisesRegex(pptx_inspect.PptxInspectError, "animation operation limit"):
                pptx_inspect._animation_records(root, pptx_inspect._OutputBudget())

    def test_limits_animation_element_count_before_nested_walks(self):
        with zipfile.ZipFile(self.path) as archive:
            root = pptx_inspect._parse_xml(archive, "ppt/slides/slide8.xml")

        with mock.patch.object(pptx_inspect, "MAX_ANIMATION_ELEMENTS_PER_SLIDE", 1), mock.patch.object(
            pptx_inspect, "_bounded_subtree", side_effect=AssertionError("nested traversal started")
        ):
            with self.assertRaisesRegex(pptx_inspect.PptxInspectError, "animation element limit"):
                pptx_inspect._animation_records(root, pptx_inspect._OutputBudget())

    def test_limits_total_animation_nested_traversal_steps(self):
        with zipfile.ZipFile(self.path) as archive:
            root = pptx_inspect._parse_xml(archive, "ppt/slides/slide8.xml")

        with mock.patch.object(pptx_inspect, "MAX_ANIMATION_TRAVERSAL_STEPS", 1):
            with self.assertRaisesRegex(pptx_inspect.PptxInspectError, "traversal step limit"):
                pptx_inspect._animation_records(root, pptx_inspect._OutputBudget())


class InspectOutputLimitsTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.path = Path(self.temp_dir.name) / "fixture.pptx"
        _write_fixture(self.path)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_limits_slide_count(self):
        with mock.patch.object(pptx_inspect, "MAX_SLIDES", 1):
            with self.assertRaisesRegex(pptx_inspect.PptxInspectError, "slide limit"):
                pptx_inspect.inspect_pptx(self.path)

    def test_limits_output_records_per_slide_and_overall(self):
        with mock.patch.object(pptx_inspect, "MAX_OUTPUT_RECORDS_PER_SLIDE", 3):
            with self.assertRaisesRegex(pptx_inspect.PptxInspectError, "output record limit"):
                pptx_inspect.inspect_pptx(self.path)

        with mock.patch.object(pptx_inspect, "MAX_OUTPUT_RECORDS_PER_SLIDE", 20):
            with mock.patch.object(pptx_inspect, "MAX_TOTAL_OUTPUT_RECORDS", 3):
                with self.assertRaisesRegex(pptx_inspect.PptxInspectError, "total output record limit"):
                    pptx_inspect.inspect_pptx(self.path)

    def test_limits_animation_links_and_text_size_in_output(self):
        with mock.patch.object(pptx_inspect, "MAX_ANIMATION_LINKS_PER_SLIDE", 1):
            with self.assertRaisesRegex(pptx_inspect.PptxInspectError, "animation link limit"):
                pptx_inspect.inspect_pptx(self.path)

        with mock.patch.object(pptx_inspect, "MAX_TOTAL_TEXT_CHARS", 5):
            with self.assertRaisesRegex(pptx_inspect.PptxInspectError, "text output limit"):
                pptx_inspect.inspect_pptx(self.path, full_text=True)

    def test_record_budget_stops_during_shape_collection(self):
        with zipfile.ZipFile(self.path) as archive:
            root = pptx_inspect._parse_xml(archive, "ppt/slides/slide8.xml")
        budget = pptx_inspect._OutputBudget()

        with mock.patch.object(pptx_inspect, "MAX_OUTPUT_RECORDS_PER_SLIDE", 2):
            with self.assertRaisesRegex(pptx_inspect.PptxInspectError, "output record limit"):
                pptx_inspect._slide_shapes(root, pptx_inspect.DEFAULT_TEXT_LIMIT, budget)

        self.assertEqual(budget.slide_records, 2)

    def test_total_record_budget_stops_during_shape_collection(self):
        with zipfile.ZipFile(self.path) as archive:
            root = pptx_inspect._parse_xml(archive, "ppt/slides/slide8.xml")
        budget = pptx_inspect._OutputBudget()

        with mock.patch.object(pptx_inspect, "MAX_TOTAL_OUTPUT_RECORDS", 2):
            with self.assertRaisesRegex(pptx_inspect.PptxInspectError, "total output record limit"):
                pptx_inspect._slide_shapes(root, pptx_inspect.DEFAULT_TEXT_LIMIT, budget)

        self.assertEqual(budget.total_records, 2)


if __name__ == "__main__":
    unittest.main()
