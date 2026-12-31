# PPTX Inspector

`pptx_inspect.py` is a read-only Python command-line utility for inspecting
PowerPoint slide objects and the animation timing already stored in a `.pptx`
file. It uses only Python's standard library and does not launch PowerPoint,
run AppleScript, extract files, or rewrite the presentation.

## Requirements

- Python 3.9 or newer
- Expat 2.6.0 or newer (the inspector refuses older XML parser runtimes)
- A `.pptx` file

Before `ZipFile` builds its directory index, the inspector caps the physical
PPTX at 512 MiB, the central directory at 32 MiB, the package at 20,000 ZIP
entries, and the central-directory declared total uncompressed size at 1 GiB.
Each uncompressed XML part is limited to 16 MiB, 250,000 elements, and a nesting
depth of 256. A slide is limited to 10,000 animation XML elements, 2,000
animation operations, 25,000 output records, 25,000 shape-animation links, and
1,000,000 bounded animation traversal steps. A report is limited to 50,000
records and links and 32 Mi characters of output text. Shape names are previewed
to 256 characters by default.

These are input and output bounds, not a strict process-memory guarantee. XML
tree construction and Python object overhead can use more memory than the
source XML bytes.

## Usage

Run these commands from `references/motion/scripts`, or use the full path to `pptx_inspect.py`. Choose a Python with Expat 2.6.0 or newer; the macOS system Python may be too old.

```bash
python3 pptx_inspect.py /path/to/deck.pptx
```

The default JSON report lists the presentation's one-based slide numbers and,
for each selected slide, each shape's ID, name, type, geometry when available,
text preview, and associated animation records.

```bash
# Only enumerate slide numbers
python3 pptx_inspect.py /path/to/deck.pptx --list-slides

# Inspect just slide 2
python3 pptx_inspect.py /path/to/deck.pptx --slide 2

# Inspect several slides; repeat --slide
python3 pptx_inspect.py /path/to/deck.pptx --slide 2 --slide 5

# Shorten text previews to 60 characters per shape
python3 pptx_inspect.py /path/to/deck.pptx --text-limit 60

# Include complete shape text
python3 pptx_inspect.py /path/to/deck.pptx --full-text
```

Text is limited to 160 characters per shape by default. The report also gives
the original text length and whether the preview was shortened. Use
`--full-text` only when the complete text is needed; it can print personal or
confidential information. Shape names and IDs are included as requested.

## Animation fields

Each slide contains an `animations` list. Records report the OOXML animation
element and its attributes, target references and shape IDs, timing-node
attributes, and start-condition attributes when present. Shape records carry
compact `animation_refs` indices into that slide's list; each index matches an
animation record's `xml_order`, so the full record appears only once. Animations
whose target cannot be matched to a slide shape remain visible in the
slide-level list.

`xml_order` is the record's traversal order in slide XML. It does not represent
the order in which PowerPoint plays the animations.

The tool reads animation metadata from the slide XML; it does not render or
evaluate the PowerPoint animation timeline. Complex transitions can contain
additional OOXML details that are not represented in this compact report.

`animation_count` is the number of low-level OOXML animation records recognized
on a slide, not the number of visual effects PowerPoint will display. This
inspector cannot guarantee that an animation will render correctly. It does not
validate slide transitions or inspect media or speaker notes.

## Development checks

From `references/`, run the standard-library unit tests with a Python runtime built with Expat 2.6.0
or newer:

```bash
python3 -m unittest discover -s tests -p 'test_pptx_inspect.py' -v
```
