# Experimental PPTX animation CLI

`native_animation.py` injects fade or fly entrance timing into a clean slide.
It uses Python's standard library and does not render slides or launch
PowerPoint.

## Runtime

- Python 3.9 or newer with Expat 2.6.0 or newer. The CLI checks Expat before
  parsing XML; Python 3.9.6 with Expat 2.2.8 is rejected.
- The adjacent `animation-templates.pptx` must match its pinned SHA-256. A
  different user-supplied template is rejected.
- ZIP64 and multi-disk ZIP files are unsupported and fail closed.

## Safety limits

- Input PPTX: 512 MiB; built-in template: 4 MiB.
- ZIP central directory: at most 10,000 entries and 16 MiB, checked before
  `zipfile.ZipFile` parses it. Trailing data after the ZIP end record is
  rejected.
- Uncompressed ZIP part: 256 MiB; total uncompressed package: 1 GiB.
- XML part: 64 MiB, at most 250,000 elements and 256 nesting levels. The XML
  structure is preflighted before an ElementTree is built.
- Output PPTX: 1 GiB; at most 256 target shapes; duration: 1–60,000 ms.
- Existing animations on the selected slide and signed packages are refused.
  The input is never overwritten.

## Usage

Run from `references/motion/scripts` with a Python using Expat 2.6.0 or newer. Inspect the deck first to identify a shape ID. The output must be a new file.

```sh
python3 native_animation.py --input /path/to/source.pptx --output /path/to/output.pptx --slide 2 --shape-id 38 --shape-id 39 --effect fade --trigger on-click --duration-ms 600
```

For `with-previous`, the first shape starts on click and subsequent shapes start with it; `on-click` assigns separate clicks. Fly follows the bundled template direction. Only one selected slide is changed per run. Existing timing is refused, rather than replaced.

## PowerPoint compatibility status

A real presentation copy was tested on PowerPoint for macOS: fade effects on three grouped objects and fly effects on another slide appeared in the Animation Pane and played in a slideshow. That is a bounded local test, not proof for arbitrary decks. The bundled minimal synthetic template is an internal source of timing fragments and is not a deliverable or an input presentation: PowerPoint requested repair when it was used as the input deck in a synthetic test. Always open the actual result in PowerPoint and check its effects and playback before delivery.

The writer rebuilds the ZIP; non-target members’ uncompressed payloads are preserved, not the compressed bytes.
