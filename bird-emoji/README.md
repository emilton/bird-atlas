# Bird Atlas emoji

Color portraits and one-bit display icons for the Bird Atlas, ready for offline use on a Raspberry Pi Zero 2 W. The filenames use the same species codes as the Chicago and Boston registers.

Open the [complete gallery by family](comparison/index.html) to compare each bird's atlas photo, color emoji and both OLED sizes. Each color portrait links to its transparent PNG. The [photo credits](credits.json) are keyed by atlas code.

The first twelve designs are also collected below and on the [Bills in profile](comparison/bills.png) and [Faces and crests](comparison/faces.png) sheets. [Artwork notes and prompts](comparison/notes.md) cover the original designs and the family-by-family expansion.

The 32 × 32 color PNGs use a separate export from the 256-pixel portraits. It preserves contrast around small markings and keeps the silhouette antialiased for use on light or dark backgrounds. The gallery shows each small PNG at 32 CSS pixels. Select it for a 4× view with square pixels. [Compare three original and revised icons](comparison/color-32.png).

![Color and enlarged one-bit portraits of the Northern Cardinal and Black-capped Chickadee](preview.png)

| Species | Atlas code | Inline PNG | Image or chart PNG | One-bit OLED PNG |
| --- | --- | --- | --- | --- |
| Northern Cardinal, adult male | `norcar` | [32 px](web/norcar-32.png) | [256 px](web/norcar-256.png) | [16 px](oled/norcar-16.png) · [32 px](oled/norcar-32.png) |
| Black-capped Chickadee | `bkcchi` | [32 px](web/bkcchi-32.png) | [256 px](web/bkcchi-256.png) | [16 px](oled/bkcchi-16.png) · [32 px](oled/bkcchi-32.png) |
| American Woodcock | `amewoo` | [32 px](web/amewoo-32.png) | [256 px](web/amewoo-256.png) | [16 px](oled/amewoo-16.png) · [32 px](oled/amewoo-32.png) |
| Red Crossbill | `redcro` | [32 px](web/redcro-32.png) | [256 px](web/redcro-256.png) | [16 px](oled/redcro-16.png) · [32 px](oled/redcro-32.png) |
| American Avocet | `ameavo` | [32 px](web/ameavo-32.png) | [256 px](web/ameavo-256.png) | [16 px](oled/ameavo-16.png) · [32 px](oled/ameavo-32.png) |
| White Ibis | `whiibi` | [32 px](web/whiibi-32.png) | [256 px](web/whiibi-256.png) | [16 px](oled/whiibi-16.png) · [32 px](oled/whiibi-32.png) |
| Razorbill | `razorb` | [32 px](web/razorb-32.png) | [256 px](web/razorb-256.png) | [16 px](oled/razorb-16.png) · [32 px](oled/razorb-32.png) |
| American Barn Owl | `brnowl` | [32 px](web/brnowl-32.png) | [256 px](web/brnowl-256.png) | [16 px](oled/brnowl-16.png) · [32 px](oled/brnowl-32.png) |
| Hooded Merganser | `hoomer` | [32 px](web/hoomer-32.png) | [256 px](web/hoomer-256.png) | [16 px](oled/hoomer-16.png) · [32 px](oled/hoomer-32.png) |
| Eared Grebe | `eargre` | [32 px](web/eargre-32.png) | [256 px](web/eargre-256.png) | [16 px](oled/eargre-16.png) · [32 px](oled/eargre-32.png) |
| Belted Kingfisher | `belkin1` | [32 px](web/belkin1-32.png) | [256 px](web/belkin1-256.png) | [16 px](oled/belkin1-16.png) · [32 px](oled/belkin1-32.png) |
| King Eider | `kineid` | [32 px](web/kineid-32.png) | [256 px](web/kineid-256.png) | [16 px](oled/kineid-16.png) · [32 px](oled/kineid-32.png) |

## Text, charts and images

Open the [offline example](examples/index.html) to see both birds inline in a sentence and as data markers on a chart of body mass from the atlas.

Copy the `web/` folder beside your HTML file. One em keeps the icon the same size as the surrounding type. The 32-pixel source stays sharp at a 16-pixel text size on a double-density display.

```html
<img src="web/norcar-32.png" alt=""
     style="width:1em;height:1em;vertical-align:-0.15em"> Northern Cardinal
```

The adjacent name describes the icon. For a standalone icon, set `alt="Northern Cardinal"`. In a rich-text editor, insert the PNG as an inline image. Plain-text messages can carry the species name or a shortcode such as `:norcar:`, which requires support in the receiving app to display as an image. For a graph or image editor, import the transparent 256-pixel PNG as a marker or layer.

In a local Matplotlib plot, this adds a bird at data coordinates `(x, y)` on an existing axes object `ax`. Run from the pack directory. The marker stays the same visual size when the axis limits change and is included when you call `savefig`.

```python
from matplotlib.image import imread
from matplotlib.offsetbox import AnnotationBbox, OffsetImage

bird = OffsetImage(imread("web/norcar-32.png"), zoom=0.75)
ax.add_artist(AnnotationBbox(bird, (x, y), frameon=False, pad=0))
```

## Monochrome OLED

Use 16 × 16 for a compact row or graph marker and 32 × 32 for a featured detection. The first twelve species have manually drawn pixel maps. For the remaining species, each grid is rasterized independently from the color portrait, retaining the silhouette and contrasting plumage. The Pi loads a finished glyph directly. Each OLED PNG uses one bit per pixel, with white lit and black off.

For a Pillow-based display program, the following places an icon at the left edge of an existing one-bit frame. Run it with the pack as the working directory. Set pixels are painted and the existing background shows through the rest of the icon.

```python
from PIL import Image

def draw_cardinal(frame, x=0, y=0):
    with Image.open("oled/norcar-16.png") as glyph:
        frame.paste(255, (x, y, x + glyph.width, y + glyph.height), glyph)
```

For a renderer that reads bytes directly, use the matching `.bin` file in `oled/`. Rows run top to bottom, and the most significant bit in each byte is the leftmost pixel. A set bit lights the pixel. The 16 × 16 file is 32 bytes (2 per row), and the 32 × 32 file is 128 bytes (4 per row). There is no header or padding. Feed the rows to your renderer's bitmap drawing operation. A controller that takes vertical pages requires its driver to map those rows into the display buffer.

<details>
<summary>Artwork prompts</summary>

The original cardinal and chickadee color portraits were generated with the built-in image generator using the shared prompt and one species description below. The OLED glyphs were drawn separately on each pixel grid.

**Shared prompt**

Use case: stylized-concept. A single small inline emoji for an offline bird field guide. Square transparent canvas, one isolated left-facing head-and-breast portrait cropped into a natural rounded teardrop bust, beak pointing left, head turned perfectly in profile. Center the entire bust with an even small margin. Crisp, warm, expertly cut-paper / enamel field-guide illustration. Broad smooth shapes, decisive outer silhouette, a single clean dark umber variable-width contour, large patches of flat opaque color, an appealing single dark eye with one tiny glint. Flat two-tone feather shapes only, strong shape design at 24 pixels. Species-true proportions with gently rounded forms. No background, base, badge, sticker border, shadows, scenery, lettering or accessories. No legs or tail.

**Northern Cardinal**

Subject: Adult male Northern Cardinal (Cardinalis cardinalis): a tall swept pointed crest, rich vermilion plumage with one garnet-red shadow plane, an emphatic charcoal-black mask around the eye and throat hugging a short chunky triangular orange-red cone bill. The sculpted crest with a single leading tip and the bill form the signature.

**Black-capped Chickadee**

Subject: Black-capped Chickadee (Poecile atricapillus): very round, smooth BLACK cap down through eye level, a large clean ivory-white cheek, sharply separate little black throat bib, tiny pointed dark bill, slate gray shoulder and warm buff breast. The bright white cheek makes a bold stripe separating the distinct black cap and bib. No crest.

</details>
