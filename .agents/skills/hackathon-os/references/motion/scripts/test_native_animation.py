import io
import json
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
import zlib
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "native_animation.py"
TEMPLATE = HERE / "animation-templates.pptx"
P = "http://schemas.openxmlformats.org/presentationml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS = {"p": P, "a": A, "r": R}
SLIDE_REL_TYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide"

sys.path.insert(0, str(HERE))
import native_animation as motion


def synthetic_slide_xml(ids=(2, 3), existing_timing=False):
    shapes = []
    for index, shape_id in enumerate(ids):
        x = 1_000_000 + index * 4_800_000
        shapes.append(
            f'<pp:sp><pp:nvSpPr><pp:cNvPr id="{shape_id}" name="Synthetic {shape_id}"/>'
            '<pp:cNvSpPr/><pp:nvPr/></pp:nvSpPr><pp:spPr><d:xfrm><d:off x="' + str(x) + '" y="2200000"/>'
            '<d:ext cx="3400000" cy="1250000"/></d:xfrm><d:prstGeom prst="roundRect"><d:avLst/>'
            '</d:prstGeom><d:solidFill><d:srgbClr val="4472C4"/></d:solidFill>'
            '<d:ln w="25400"><d:solidFill><d:srgbClr val="1F1F1F"/></d:solidFill></d:ln>'
            '</pp:spPr><pp:txBody><d:bodyPr wrap="none" anchor="ctr"/><d:lstStyle/>'
            '<d:p><d:pPr algn="ctr"/><d:r><d:rPr lang="en-US" sz="2400" b="1">'
            '<d:solidFill><d:srgbClr val="FFFFFF"/></d:solidFill><d:latin typeface="Arial"/></d:rPr>'
            f'<d:t>Synthetic shape {shape_id}</d:t></d:r><d:endParaRPr lang="en-US" sz="2400"/>'
            '</d:p></pp:txBody></pp:sp>'
        )
    timing = '<pp:timing/>' if existing_timing else ''
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<pp:sld xmlns:pp="http://schemas.openxmlformats.org/presentationml/2006/main" '
        'xmlns:d="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:rel="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006">'
        '<pp:cSld><pp:spTree><pp:nvGrpSpPr><pp:cNvPr id="1" name=""/>'
        '<pp:cNvGrpSpPr/><pp:nvPr/></pp:nvGrpSpPr><pp:grpSpPr>'
        '<d:xfrm><d:off x="0" y="0"/><d:ext cx="0" cy="0"/>'
        '<d:chOff x="0" y="0"/><d:chExt cx="0" cy="0"/></d:xfrm></pp:grpSpPr>'
        + ''.join(shapes) + '</pp:spTree></pp:cSld><pp:clrMapOvr><d:masterClrMapping/>'
        '</pp:clrMapOvr>' + timing + '<pp:extLst/></pp:sld>'
    ).encode("utf-8")


def write_synthetic_deck(
    path,
    existing_timing=False,
    shape_ids=(2, 3),
    relationship_type=SLIDE_REL_TYPE,
    relationship_target="slides/slideA.xml",
    extra_parts=None,
):
    presentation = (
        f'<p:presentation xmlns:p="{P}" xmlns:a="{A}" xmlns:r="{R}">'
        '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rIdMaster"/></p:sldMasterIdLst>'
        '<p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst>'
        '<p:sldSz cx="12192000" cy="6858000" type="wide"/>'
        '<p:notesSz cx="6858000" cy="9144000"/>'
        '<p:defaultTextStyle/></p:presentation>'
    ).encode()
    rels = (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f'<Relationship Id="rId1" Type="{relationship_type}" Target="{relationship_target}"/>'
        '<Relationship Id="rIdMaster" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" '
        'Target="slideMasters/slideMaster1.xml"/></Relationships>'
    ).encode()
    root_rels = (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="ppt/presentation.xml"/></Relationships>'
    ).encode()
    content_types = (
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
        '<Override PartName="/ppt/slides/slideA.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
        '<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>'
        '<Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>'
        '<Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>'
        '</Types>'
    ).encode()
    master = (
        f'<p:sldMaster xmlns:p="{P}" xmlns:a="{A}" xmlns:r="{R}">'
        '<p:cSld name="Synthetic Master"><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/>'
        '<p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/>'
        '<a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/>'
        '</a:xfrm></p:grpSpPr></p:spTree></p:cSld><p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" '
        'accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" '
        'accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
        '<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst>'
        '<p:txStyles><p:titleStyle/><p:bodyStyle/><p:otherStyle/></p:txStyles></p:sldMaster>'
    ).encode()
    layout = (
        f'<p:sldLayout xmlns:p="{P}" xmlns:a="{A}" type="blank" preserve="1">'
        '<p:cSld name="Blank"><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/>'
        '<p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/>'
        '<a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/>'
        '</a:xfrm></p:grpSpPr></p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/>'
        '</p:clrMapOvr></p:sldLayout>'
    ).encode()
    theme = (
        f'<a:theme xmlns:a="{A}" name="Synthetic Office Theme"><a:themeElements>'
        '<a:clrScheme name="Synthetic"><a:dk1><a:sysClr val="windowText" lastClr="000000"/></a:dk1>'
        '<a:lt1><a:sysClr val="window" lastClr="FFFFFF"/></a:lt1>'
        '<a:dk2><a:srgbClr val="1F1F1F"/></a:dk2><a:lt2><a:srgbClr val="F2F2F2"/></a:lt2>'
        '<a:accent1><a:srgbClr val="4472C4"/></a:accent1><a:accent2><a:srgbClr val="ED7D31"/></a:accent2>'
        '<a:accent3><a:srgbClr val="A5A5A5"/></a:accent3><a:accent4><a:srgbClr val="FFC000"/></a:accent4>'
        '<a:accent5><a:srgbClr val="5B9BD5"/></a:accent5><a:accent6><a:srgbClr val="70AD47"/></a:accent6>'
        '<a:hlink><a:srgbClr val="0563C1"/></a:hlink><a:folHlink><a:srgbClr val="954F72"/></a:folHlink>'
        '</a:clrScheme><a:fontScheme name="Synthetic"><a:majorFont><a:latin typeface="Arial"/>'
        '<a:ea typeface="Arial"/><a:cs typeface="Arial"/></a:majorFont><a:minorFont><a:latin typeface="Arial"/>'
        '<a:ea typeface="Arial"/><a:cs typeface="Arial"/></a:minorFont></a:fontScheme>'
        '<a:fmtScheme name="Synthetic"><a:fillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
        '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
        '</a:fillStyleLst><a:lnStyleLst><a:ln w="6350"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln>'
        '<a:ln w="12700"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln>'
        '<a:ln w="19050"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln>'
        '</a:lnStyleLst><a:effectStyleLst><a:effectStyle><a:effectLst/></a:effectStyle>'
        '<a:effectStyle><a:effectLst/></a:effectStyle><a:effectStyle><a:effectLst/></a:effectStyle>'
        '</a:effectStyleLst><a:bgFillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
        '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
        '</a:bgFillStyleLst></a:fmtScheme></a:themeElements></a:theme>'
    ).encode()
    package_rels = lambda relationship: (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + relationship + '</Relationships>'
    ).encode()
    entries = {
        "[Content_Types].xml": content_types,
        "_rels/.rels": root_rels,
        "ppt/presentation.xml": presentation,
        "ppt/_rels/presentation.xml.rels": rels,
        "ppt/slides/slideA.xml": synthetic_slide_xml(shape_ids, existing_timing),
        "ppt/slides/_rels/slideA.xml.rels": package_rels(
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" '
            'Target="../slideLayouts/slideLayout1.xml"/>'
        ),
        "ppt/slideMasters/slideMaster1.xml": master,
        "ppt/slideMasters/_rels/slideMaster1.xml.rels": package_rels(
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" '
            'Target="../slideLayouts/slideLayout1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" '
            'Target="../theme/theme1.xml"/>'
        ),
        "ppt/slideLayouts/slideLayout1.xml": layout,
        "ppt/slideLayouts/_rels/slideLayout1.xml.rels": package_rels(
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" '
            'Target="../slideMasters/slideMaster1.xml"/>'
        ),
        "ppt/theme/theme1.xml": theme,
        "ppt/notesSlides/synthetic.txt": b"fixture payload must remain identical\n",
    }
    if extra_parts:
        entries.update(extra_parts)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, payload in entries.items():
            zf.writestr(name, payload)
    return entries


def run_cli(*args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *map(str, args)],
        cwd=HERE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


class NativeAnimationCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="native-animation-")
        self.dir = Path(self.temp.name)
        self.input = self.dir / "synthetic-input.pptx"
        write_synthetic_deck(self.input)

    def tearDown(self):
        self.temp.cleanup()

    def test_on_click_fade_adds_real_effects_and_preserves_every_other_part(self):
        output = self.dir / "fade-output.pptx"
        result = run_cli(
            "--input", self.input, "--output", output,
            "--slide", "1",
            "--shape-id", "2", "--shape-id", "3",
            "--effect", "fade", "--trigger", "on-click", "--duration-ms", "750",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        with zipfile.ZipFile(self.input) as before, zipfile.ZipFile(output) as after:
            self.assertEqual([x.filename for x in before.infolist()], [x.filename for x in after.infolist()])
            for name in (x.filename for x in before.infolist() if x.filename != "ppt/slides/slideA.xml"):
                self.assertEqual(before.read(name), after.read(name), name)
            original = before.read("ppt/slides/slideA.xml")
            changed = after.read("ppt/slides/slideA.xml")
            self.assertTrue(changed.startswith(b"<?xml"))
            self.assertIn(b"<pp:sld", changed)
            self.assertIn(b"xmlns:pp=", changed)
            self.assertNotIn(b"ns0:", changed)
            root = ET.fromstring(changed)
            self.assertEqual(
                {node.text for node in root.findall(".//a:t", NS)},
                {"Synthetic shape 2", "Synthetic shape 3"},
            )
            timing = root.find("p:timing", NS)
            self.assertIsNotNone(timing)
            click = timing.findall('.//p:cTn[@nodeType="clickEffect"]', NS)
            self.assertEqual(len(click), 2)
            self.assertEqual(len(timing.findall('.//p:animEffect[@filter="fade"]', NS)), 2)
            self.assertEqual({x.get("spid") for x in timing.findall(".//p:spTgt", NS)}, {"2", "3"})
            anim_ctns = [x for x in timing.findall(".//p:cTn[@dur]", NS) if x.get("dur") == "750"]
            self.assertEqual(len(anim_ctns), 2)
            insertion = original.index(b"<pp:extLst/>")
            self.assertTrue(changed.startswith(original[:insertion]))
            self.assertTrue(changed.endswith(original[insertion:]))
            fragment = changed[len(original[:insertion]):len(changed) - len(original[insertion:])]
            self.assertTrue(fragment.startswith(b"<pp:timing"))
            self.assertTrue(fragment.endswith(b"</pp:timing>"))

    def test_with_previous_fly_uses_fly_template_and_parallel_trigger(self):
        output = self.dir / "fly-output.pptx"
        result = run_cli(
            "--input", self.input, "--output", output,
            "--slide", "1",
            "--shape-id", "2", "--shape-id", "3",
            "--effect", "fly", "--trigger", "with-previous", "--duration-ms", "925",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        with zipfile.ZipFile(output) as zf:
            xml = zf.read("ppt/slides/slideA.xml")
        root = ET.fromstring(xml)
        timing = root.find("p:timing", NS)
        self.assertIsNotNone(timing)
        self.assertEqual(len(timing.findall('.//p:cTn[@nodeType="clickEffect"]', NS)), 1)
        self.assertEqual(len(timing.findall('.//p:cTn[@nodeType="withEffect"]', NS)), 1)
        self.assertEqual(len(timing.findall('.//p:anim', NS)), 4)
        fly_names = {
            name.text
            for anim in timing.findall(".//p:anim", NS)
            for name in anim.findall(".//p:attrName", NS)
        }
        self.assertEqual(fly_names, {"ppt_x", "ppt_y"})
        self.assertEqual({x.get("spid") for x in timing.findall(".//p:spTgt", NS)}, {"2", "3"})
        self.assertEqual(sum(1 for x in timing.findall(".//p:cTn[@dur]", NS) if x.get("dur") == "925"), 4)

    def test_refuses_slide_with_timing_without_creating_output(self):
        write_synthetic_deck(self.input, existing_timing=True)
        output = self.dir / "should-not-exist.pptx"
        result = run_cli(
            "--input", self.input, "--output", output,
            "--slide", "1", "--shape-id", "2",
            "--effect", "fade", "--trigger", "on-click", "--duration-ms", "500",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("animation", result.stderr.lower())
        self.assertFalse(output.exists())

    def test_refuses_missing_shapes_and_same_input_output(self):
        missing = self.dir / "missing-shape.pptx"
        result = run_cli(
            "--input", self.input, "--output", missing,
            "--slide", "1", "--shape-id", "999",
            "--effect", "fade", "--trigger", "on-click", "--duration-ms", "500",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(missing.exists())
        same = run_cli(
            "--input", self.input, "--output", self.input,
            "--slide", "1", "--shape-id", "2",
            "--effect", "fade", "--trigger", "on-click", "--duration-ms", "500",
        )
        self.assertNotEqual(same.returncode, 0)
        self.assertTrue(self.input.exists())

    def test_help_and_single_with_previous_validation(self):
        help_result = run_cli("--help")
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        self.assertIn("--shape-id", help_result.stdout)
        output = self.dir / "single-with-previous.pptx"
        result = run_cli(
            "--input", self.input, "--output", output,
            "--slide", "1", "--shape-id", "2",
            "--effect", "fade", "--trigger", "with-previous", "--duration-ms", "500",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(output.exists())

    def test_sample_json_runs_against_synthetic_deck(self):
        config = json.loads((HERE / "sample-config.json").read_text(encoding="utf-8"))
        config["input"] = str(self.input)
        config["output"] = str(self.dir / "sample-output.pptx")
        config["template_pptx"] = str(TEMPLATE)
        config_path = self.dir / "config.json"
        config_path.write_text(json.dumps(config), encoding="utf-8")
        result = run_cli("--config", config_path)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(Path(config["output"]).exists())

    def test_rejects_relationship_type_that_only_ends_in_slide(self):
        write_synthetic_deck(
            self.input,
            relationship_type="https://example.invalid/custom/slide",
        )
        output = self.dir / "wrong-rel-type.pptx"
        result = run_cli(
            "--input", self.input, "--output", output,
            "--slide", "1", "--shape-id", "2",
            "--effect", "fade", "--trigger", "on-click", "--duration-ms", "500",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("relationship", result.stderr.lower())
        self.assertFalse(output.exists())

    def test_rejects_slide_relationship_outside_ppt_slides(self):
        write_synthetic_deck(self.input, relationship_target="theme/theme1.xml")
        output = self.dir / "wrong-rel-path.pptx"
        result = run_cli(
            "--input", self.input, "--output", output,
            "--slide", "1", "--shape-id", "2",
            "--effect", "fade", "--trigger", "on-click", "--duration-ms", "500",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ppt/slides", result.stderr)
        self.assertFalse(output.exists())

    def test_refuses_modified_template_and_uses_portable_adjacent_default(self):
        altered_template = self.dir / "altered-template.pptx"
        shutil.copyfile(TEMPLATE, altered_template)
        with altered_template.open("ab") as stream:
            stream.write(b"altered")
        output = self.dir / "altered-template-output.pptx"
        result = run_cli(
            "--input", self.input, "--output", output,
            "--template-pptx", altered_template,
            "--slide", "1", "--shape-id", "2",
            "--effect", "fade", "--trigger", "on-click", "--duration-ms", "500",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("template", result.stderr.lower())
        self.assertFalse(output.exists())
        loaded = motion._load_config(HERE / "sample-config.json")
        self.assertEqual(Path(loaded["template_pptx"]), TEMPLATE)

    def test_rejects_duration_above_supported_maximum(self):
        output = self.dir / "too-long.pptx"
        result = run_cli(
            "--input", self.input, "--output", output,
            "--slide", "1", "--shape-id", "2",
            "--effect", "fade", "--trigger", "on-click", "--duration-ms", "60001",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("duration", result.stderr.lower())
        self.assertFalse(output.exists())

    def test_rejects_package_count_and_total_size_limits(self):
        count_output = self.dir / "too-many-parts.pptx"
        with mock.patch.object(motion, "MAX_PACKAGE_PARTS", 3):
            with self.assertRaisesRegex(motion.AnimationError, "part count"):
                motion.create_animated_copy(
                    self.input, count_output, TEMPLATE, 1, [2], "fade", "on-click", 500
                )
        self.assertFalse(count_output.exists())

        large_input = self.dir / "large-total.pptx"
        write_synthetic_deck(
            large_input,
            extra_parts={"ppt/media/synthetic.bin": b"x" * 2048},
        )
        total_output = self.dir / "too-large-total.pptx"
        with mock.patch.object(motion, "MAX_TOTAL_UNCOMPRESSED_BYTES", 1024):
            with self.assertRaisesRegex(motion.AnimationError, "total uncompressed"):
                motion.create_animated_copy(
                    large_input, total_output, TEMPLATE, 1, [2], "fade", "on-click", 500
                )
        self.assertFalse(total_output.exists())

    def test_source_is_consumed_from_one_immutable_snapshot(self):
        original_bytes = self.input.read_bytes()
        with motion._snapshot_file(self.input, self.dir, "input", motion.MAX_ARCHIVE_BYTES) as (snapshot, digest):
            self.assertEqual(len(digest), 64)
            self.input.write_bytes(b"replaced after snapshot")
            with zipfile.ZipFile(snapshot) as archive:
                self.assertIn("ppt/slides/slideA.xml", archive.namelist())
        self.assertNotEqual(self.input.read_bytes(), original_bytes)


class BoundedReadTests(unittest.TestCase):
    class _Info:
        filename = "synthetic.xml"
        file_size = 0

    class _Archive:
        def __init__(self, stream):
            self.stream = stream

        def getinfo(self, member):
            return BoundedReadTests._Info()

        def open(self, info, mode):
            return self.stream

    class _RecordingStream(io.BytesIO):
        def read(self, size=-1):
            self.requested_size = size
            return super().read(size)

    class _ShortReadStream(io.BytesIO):
        def read(self, size=-1):
            return super().read(min(size, 2))

    class _BrokenStream(io.BytesIO):
        def read(self, size=-1):
            raise zlib.error("synthetic decompression failure")

    def test_xml_reader_enforces_actual_decompressed_limit(self):
        stream = self._RecordingStream(b"12345")
        archive = self._Archive(stream)
        with mock.patch.object(motion, "MAX_XML_BYTES", 4):
            with self.assertRaisesRegex(motion.AnimationError, "XML part exceeds"):
                motion._read_member_limited(archive, "synthetic.xml", 4, "XML part")
        self.assertEqual(stream.requested_size, 5)

    def test_xml_reader_retries_short_reads_until_eof(self):
        archive = self._Archive(self._ShortReadStream(b"short reads are valid"))
        with mock.patch.object(motion, "MAX_XML_BYTES", 100):
            value = motion._read_member_limited(archive, "synthetic.xml", 100, "XML part")
        self.assertEqual(value, b"short reads are valid")

    def test_xml_reader_wraps_zlib_and_eof_errors(self):
        archive = self._Archive(self._BrokenStream())
        with mock.patch.object(motion, "MAX_XML_BYTES", 4):
            with self.assertRaisesRegex(motion.AnimationError, "Could not read"):
                motion._read_member_limited(archive, "synthetic.xml", 4, "XML part")

    def test_stream_copy_enforces_actual_part_limit_in_bounded_chunks(self):
        source = self._RecordingStream(b"12345")
        destination = io.BytesIO()
        budget = {"source_total": 0, "output_total": 0}
        with mock.patch.object(motion, "MAX_PART_BYTES", 4), mock.patch.object(
            motion, "COPY_CHUNK_BYTES", 3
        ):
            with self.assertRaisesRegex(motion.AnimationError, "part exceeds"):
                motion._copy_stream_limited(source, destination, "ppt/media/fake.bin", 5, budget)
        self.assertLessEqual(source.requested_size, 3)

    def test_utf16_dtd_is_rejected_before_elementtree_parser_runs(self):
        xml = (
            '<?xml version="1.0" encoding="UTF-16"?>'
            '<!DOCTYPE x [<!ENTITY expansion "unsafe">]><x>&expansion;</x>'
        ).encode("utf-16")
        with mock.patch.object(motion.ET, "fromstring") as parser:
            with self.assertRaisesRegex(motion.AnimationError, "DTD"):
                motion._parse_xml_data(xml, "synthetic.xml")
            parser.assert_not_called()

    def test_rejects_unsafe_expat_runtime(self):
        with self.assertRaisesRegex(motion.AnimationError, "Expat 2.6.0 or newer"):
            motion._require_safe_expat("expat_2.2.8")
        motion._require_safe_expat("expat_2.6.0")

    def test_unknown_encoding_is_rejected_before_parser_runs(self):
        xml = b'<?xml version="1.0" encoding="iso-8859-1"?><x/>'
        with mock.patch.object(motion.ET, "fromstring") as parser:
            with self.assertRaisesRegex(motion.AnimationError, "Unsupported XML encoding"):
                motion._parse_xml_data(xml, "synthetic.xml")
            parser.assert_not_called()

    def test_xml_element_count_limit_runs_before_tree_build(self):
        xml = b"<root><a/><b/><c/></root>"
        with mock.patch.object(motion, "MAX_XML_ELEMENTS", 3), mock.patch.object(
            motion.ET, "fromstring"
        ) as tree_parser:
            with self.assertRaisesRegex(motion.AnimationError, "element count"):
                motion._parse_xml_data(xml, "synthetic.xml")
            tree_parser.assert_not_called()

    def test_xml_depth_limit_runs_before_tree_build(self):
        xml = b"<root><a><b/></a></root>"
        with mock.patch.object(motion, "MAX_XML_DEPTH", 2), mock.patch.object(
            motion.ET, "fromstring"
        ) as tree_parser:
            with self.assertRaisesRegex(motion.AnimationError, "nesting depth"):
                motion._parse_xml_data(xml, "synthetic.xml")
            tree_parser.assert_not_called()

    def test_original_slide_tree_is_released_before_followup_xml_parse(self):
        state = {"released": False, "first_parse": True}
        original_parse = motion._parse_xml_data

        class TrackedRoot:
            def __init__(self, element):
                self.element = element

            def __getattr__(self, name):
                return getattr(self.element, name)

            def __del__(self):
                state["released"] = True

        def tracked_parse(data, member):
            if state["first_parse"]:
                state["first_parse"] = False
                return TrackedRoot(original_parse(data, member))
            self.assertTrue(state["released"], "original slide XML tree remains live during the second parse")
            return original_parse(data, member)

        fragment = (
            '<p:timing xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
            '<p:spTgt spid="2"/></p:timing>'
        ).encode()
        with mock.patch.object(motion, "_parse_xml_data", tracked_parse):
            updated = motion._prepare_target_slide(synthetic_slide_xml((2,)), [2], fragment)
        self.assertIn(b"<pp:timing", updated)

    def test_zip_entry_count_and_central_directory_caps_precede_zipfile(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "fake.pptx"
            count_eocd = struct.pack("<4s4H2LH", b"PK\x05\x06", 0, 0, 10_001, 10_001, 0, 0, 0)
            path.write_bytes(count_eocd)
            with mock.patch.object(motion.zipfile, "ZipFile") as zip_factory:
                with self.assertRaisesRegex(motion.AnimationError, "central directory entry count"):
                    motion._open_checked_zip(path)
                zip_factory.assert_not_called()

            oversized_central_directory = struct.pack(
                "<4s4H2LH", b"PK\x05\x06", 0, 0, 1, 1,
                motion.MAX_CENTRAL_DIRECTORY_BYTES + 1, 0, 0,
            )
            path.write_bytes(oversized_central_directory)
            with mock.patch.object(motion.zipfile, "ZipFile") as zip_factory:
                with self.assertRaisesRegex(motion.AnimationError, "central directory exceeds"):
                    motion._open_checked_zip(path)
                zip_factory.assert_not_called()

    def test_zip64_archive_fails_closed_before_zipfile(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "zip64.pptx"
            locator = b"PK\x06\x07" + b"\x00" * 16
            eocd = struct.pack("<4s4H2LH", b"PK\x05\x06", 0, 0, 0xFFFF, 0xFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0)
            path.write_bytes(locator + eocd)
            with mock.patch.object(motion.zipfile, "ZipFile") as zip_factory:
                with self.assertRaisesRegex(motion.AnimationError, "ZIP64"):
                    motion._open_checked_zip(path)
                zip_factory.assert_not_called()

            name = b"f"
            zip64_extra = struct.pack("<HHQ", 0x0001, 8, 1)
            central_header = struct.pack(
                "<4s6H3L5H2L", b"PK\x01\x02", 20, 20, 0, 0, 0, 0,
                0, 0, 0, len(name), len(zip64_extra), 0, 0, 0, 0, 0,
            )
            central_directory = central_header + name + zip64_extra
            central_end = struct.pack(
                "<4s4H2LH", b"PK\x05\x06", 0, 0, 1, 1,
                len(central_directory), 0, 0,
            )
            path.write_bytes(central_directory + central_end)
            with mock.patch.object(motion.zipfile, "ZipFile") as zip_factory:
                with self.assertRaisesRegex(motion.AnimationError, "ZIP64"):
                    motion._open_checked_zip(path)
                zip_factory.assert_not_called()

    def test_output_archive_finalization_zlib_error_is_wrapped(self):
        class FakeInfo:
            filename = "ppt/slides/slideA.xml"

        class FailingZip:
            def __init__(self, *args, **kwargs):
                self.comment = b""

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_value, traceback):
                raise zlib.error("synthetic finalization failure")

            def open(self, info, mode):
                class Writer:
                    def __enter__(self):
                        return io.BytesIO()

                    def __exit__(self, exc_type, exc_value, traceback):
                        return False

                return Writer()

        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "failed.pptx"
            with mock.patch.object(motion.zipfile, "ZipFile", FailingZip):
                with self.assertRaisesRegex(motion.AnimationError, "finalize output PPTX"):
                    motion._write_package(
                        type("Source", (), {"comment": b""})(),
                        output,
                        "ppt/slides/slideA.xml",
                        b"<p:sld/>",
                        [FakeInfo()],
                        target_source_size=10,
                    )
            self.assertFalse(output.exists())


class StandaloneTemplateTests(unittest.TestCase):
    def test_standalone_templates_are_synthetic_and_contain_fade_and_fly(self):
        with zipfile.ZipFile(TEMPLATE) as zf:
            self.assertEqual(len(ET.fromstring(zf.read("ppt/presentation.xml")).findall(".//p:sldId", NS)), 3)
            fade_xml = zf.read("ppt/slides/slideB.xml")
            fly_xml = zf.read("ppt/slides/slideC.xml")
        fade_root = ET.fromstring(fade_xml)
        fly_root = ET.fromstring(fly_xml)
        self.assertEqual(
            {node.text for node in fade_root.findall(".//a:t", NS)},
            {"Synthetic shape 2", "Synthetic shape 3"},
        )
        self.assertEqual(
            {node.text for node in fly_root.findall(".//a:t", NS)},
            {"Synthetic shape 2", "Synthetic shape 3"},
        )
        self.assertEqual(len(fade_root.findall('.//p:animEffect[@filter="fade"]', NS)), 1)
        self.assertEqual(len(fly_root.findall(".//p:anim", NS)), 4)
        self.assertEqual(len(fly_root.findall('.//p:cTn[@nodeType="withEffect"]', NS)), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
