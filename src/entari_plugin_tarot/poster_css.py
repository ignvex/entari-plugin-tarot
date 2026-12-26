# cspell:words backdrop webp
"""Takumi stylesheets: poster layout, pearl/midnight themes, accent glow."""

from collections.abc import Sequence
from typing import Final

from entari_plugin_tarot.backdrop import RGB, ResolvedPosterTheme

AURA_URI: Final[str] = "tarot://thumb/aura/bg.webp"

_SERIF: Final[str] = '"Noto Serif SC", "Noto Sans SC", serif'
_BODY: Final[str] = '"Tarot WenKai", "Noto Sans SC", sans-serif'
_LATIN: Final[str] = '"Cinzel", "Noto Serif SC", "Noto Sans SC", serif'

LAYOUT_CSS: Final[str] = f"""
* {{
  box-sizing: border-box;
  margin: 0;
  padding: 0;
}}
body, .root-single, .root-spread {{
  font-family: {_BODY};
  font-weight: 400;
}}
.serif {{
  font-family: {_SERIF};
  font-weight: 700;
}}
.spark {{
  display: flex;
  flex-shrink: 0;
}}
.root-single {{
  width: 100%;
  padding: 12px;
  display: flex;
  flex-direction: row;
  align-items: stretch;
  gap: 14px;
}}
.root-spread {{
  width: 100%;
  display: flex;
  flex-direction: column;
}}
.art {{
  flex-shrink: 0;
  align-self: center;
  display: flex;
  overflow: hidden;
  border-radius: 10px;
}}
.art img, .bare-card img {{
  width: 100%;
  height: 100%;
  object-fit: cover;
}}
.glass {{
  flex: 1;
  border-radius: 14px;
  padding: 16px 18px;
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 8px;
  backdrop-filter: blur(28px) saturate(150%);
}}
.eyebrow {{
  display: flex;
  flex-direction: row;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
  font-size: 11.5px;
  line-height: 1.4;
  letter-spacing: 0.4px;
}}
.lucky-dot {{
  width: 8px;
  height: 8px;
  border-radius: 999px;
}}
.title-block {{
  display: flex;
  flex-direction: column;
  gap: 3px;
}}
.title-line {{
  display: flex;
  flex-direction: row;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}}
.card-title {{
  font-size: 25px;
  line-height: 1.2;
  letter-spacing: 0.8px;
}}
.card-en {{
  font-family: {_LATIN};
  font-weight: 600;
  font-size: 10.5px;
  letter-spacing: 1.8px;
  text-transform: uppercase;
}}
.badge {{
  padding: 1px 7px;
  border-radius: 5px;
  font-size: 11px;
  line-height: 1.6;
}}
.hairline {{
  display: flex;
  flex-direction: row;
  align-items: center;
  gap: 6px;
  margin: 2px 0;
}}
.hairline-bar {{
  flex: 1;
  height: 1px;
}}
.kw-single {{
  font-size: 14.5px;
  line-height: 1.5;
}}
.detail-single {{
  font-size: 12.5px;
  line-height: 1.7;
}}
.info-block {{
  font-size: 12.5px;
  line-height: 1.62;
}}
.top-strip {{
  width: 100%;
  padding: 8px 12px;
  display: flex;
  flex-direction: row;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  backdrop-filter: blur(22px) saturate(140%);
}}
.spread-name {{
  font-size: 14.5px;
  letter-spacing: 0.6px;
}}
.spread-topic {{
  font-size: 12px;
}}
.stage-wrap {{
  width: 100%;
  padding: 12px 10px;
  display: flex;
  flex-direction: column;
  align-items: center;
}}
.row-tight {{
  display: flex;
  flex-direction: row;
  justify-content: center;
  align-items: flex-start;
  gap: 6px;
  width: 100%;
}}
.bare-card {{
  border-radius: 7px;
  overflow: hidden;
  display: flex;
  flex-shrink: 0;
}}
.hex-stage {{
  display: flex;
  flex-direction: row;
  justify-content: center;
  align-items: center;
  gap: 14px;
  width: 100%;
}}
.hex-col-side {{
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 26px;
}}
.hex-col-mid {{
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 7px;
}}
.col-cell {{
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 5px;
}}
.col-caption {{
  width: 100%;
  border-radius: 7px;
  padding: 5px 6px;
  font-size: 11px;
  line-height: 1.45;
  backdrop-filter: blur(18px) saturate(140%);
}}
.bottom-glass {{
  width: 100%;
  padding: 9px 12px 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 5px;
  backdrop-filter: blur(22px) saturate(140%);
}}
.reading-line {{
  font-size: 12px;
  line-height: 1.55;
}}
"""

_THEME_MIST_CSS: Final[str] = """
body { background-color: #eceef2; }
.root-single, .root-spread { color: #1a2230; }
.art, .bare-card { border: 1px solid rgba(255, 255, 255, 0.78); }
.glass, .col-caption {
  background-image: linear-gradient(150deg, rgba(255, 255, 255, 0.58),
    rgba(255, 255, 255, 0.28));
  border: 1px solid rgba(255, 255, 255, 0.70);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.9),
    0 8px 24px rgba(28, 42, 66, 0.10);
}
.top-strip {
  background-image: linear-gradient(180deg, rgba(255, 255, 255, 0.52),
    rgba(255, 255, 255, 0.28));
  border-bottom: 1px solid rgba(255, 255, 255, 0.62);
}
.bottom-glass {
  background-image: linear-gradient(180deg, rgba(255, 255, 255, 0.34),
    rgba(255, 255, 255, 0.54));
  border-top: 1px solid rgba(255, 255, 255, 0.66);
}
.eyebrow, .spread-topic { color: rgba(26, 34, 48, 0.66); }
.card-en { color: rgba(26, 34, 48, 0.50); }
.card-title, .spread-name, .card-tag { color: #141c29; }
.slot-tag { color: rgba(26, 34, 48, 0.54); }
.spark { color: #b8862f; }
.hairline-bar {
  background-image: linear-gradient(90deg, rgba(138, 93, 22, 0.40),
    rgba(138, 93, 22, 0));
}
.kw-single { color: #5c3a04; }
.detail-single, .info-block, .reading-line, .col-caption {
  color: rgba(21, 32, 48, 0.84);
}
.up-accent { color: #7a4f0e; }
.rev-accent { color: #2f4a86; }
.badge-up {
  color: #704606;
  background-color: rgba(214, 166, 72, 0.16);
  border: 1px solid rgba(160, 112, 30, 0.36);
}
.badge-rev {
  color: #2c4580;
  background-color: rgba(84, 116, 190, 0.13);
  border: 1px solid rgba(52, 80, 143, 0.32);
}
"""

_THEME_SLATE_CSS: Final[str] = """
body { background-color: #141a26; }
.root-single, .root-spread { color: #f6f1e7; }
.art, .bare-card { border: 1px solid rgba(255, 255, 255, 0.22); }
.glass, .col-caption {
  background-image: linear-gradient(150deg, rgba(34, 38, 52, 0.48),
    rgba(10, 12, 20, 0.40));
  border: 1px solid rgba(255, 255, 255, 0.14);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.10),
    0 10px 28px rgba(0, 0, 0, 0.30);
}
.top-strip {
  background-image: linear-gradient(180deg, rgba(22, 26, 38, 0.44),
    rgba(12, 14, 22, 0.28));
  border-bottom: 1px solid rgba(255, 255, 255, 0.10);
}
.bottom-glass {
  background-image: linear-gradient(180deg, rgba(14, 16, 24, 0.32),
    rgba(8, 10, 16, 0.52));
  border-top: 1px solid rgba(255, 255, 255, 0.10);
}
.eyebrow, .spread-topic { color: rgba(246, 241, 231, 0.72); }
.card-en { color: rgba(246, 241, 231, 0.54); }
.card-title, .spread-name, .card-tag { color: #fffaf0; }
.slot-tag { color: rgba(246, 241, 231, 0.56); }
.spark { color: #f0cd8a; }
.hairline-bar {
  background-image: linear-gradient(90deg, rgba(240, 205, 138, 0.44),
    rgba(240, 205, 138, 0));
}
.kw-single { color: #f6dca6; }
.detail-single, .info-block, .reading-line, .col-caption {
  color: rgba(246, 241, 231, 0.88);
}
.up-accent { color: #f0cd8a; }
.rev-accent { color: #a9c6ff; }
.badge-up {
  color: #f6d899;
  background-color: rgba(240, 205, 138, 0.14);
  border: 1px solid rgba(240, 205, 138, 0.42);
}
.badge-rev {
  color: #b7cffd;
  background-color: rgba(169, 198, 255, 0.12);
  border: 1px solid rgba(169, 198, 255, 0.38);
}
"""

_THEME_CSS: Final[dict[ResolvedPosterTheme, str]] = {
    "mist": _THEME_MIST_CSS,
    "slate": _THEME_SLATE_CSS,
}


def _rgba(rgb: RGB, alpha: float) -> str:
    return f"rgba({rgb[0]}, {rgb[1]}, {rgb[2]}, {alpha:.2f})"


def accent_css(
    theme: ResolvedPosterTheme,
    accent: RGB,
    secondary: RGB | None = None,
) -> str:
    """Build the per-render backdrop stack and accent-tinted card glow.

    The root background layers, top to bottom, are two palette blooms
    (primary top-right, secondary bottom-left), a theme sheen or vignette,
    and the blurred spatial artwork.
    """
    second = secondary or accent
    if theme == "mist":
        blooms = (_rgba(accent, 0.34), _rgba(second, 0.30))
        tone = (
            "radial-gradient(ellipse at 50% 0%, rgba(255, 255, 255, 0.40), "
            "rgba(255, 255, 255, 0) 62%)"
        )
        glow_alpha, floor = 0.34, "rgba(28, 42, 66, 0.16)"
    else:
        blooms = (_rgba(accent, 0.28), _rgba(second, 0.22))
        tone = (
            "radial-gradient(ellipse at 50% 115%, rgba(4, 6, 12, 0.55), "
            "rgba(4, 6, 12, 0) 64%)"
        )
        glow_alpha, floor = 0.30, "rgba(0, 0, 0, 0.40)"
    return f"""
.root-single, .root-spread {{
  background-image:
    radial-gradient(circle at 92% 8%, {blooms[0]}, {_rgba(accent, 0)} 52%),
    radial-gradient(circle at 6% 94%, {blooms[1]}, {_rgba(second, 0)} 50%),
    {tone},
    url({AURA_URI});
  background-size: 100% 100%, 100% 100%, 100% 100%, cover;
  background-repeat: no-repeat, no-repeat, no-repeat, no-repeat;
  background-position: center, center, center, center;
}}
.glow {{
  box-shadow: 0 10px 26px {_rgba(accent, glow_alpha)}, 0 2px 8px {floor};
}}
"""


def stylesheets_for(
    theme: ResolvedPosterTheme,
    palette: Sequence[RGB],
) -> list[str]:
    """Return the ordered Takumi stylesheets for a theme and card palette."""
    accent = palette[0]
    secondary = palette[1] if len(palette) > 1 else None
    return [LAYOUT_CSS, _THEME_CSS[theme], accent_css(theme, accent, secondary)]
