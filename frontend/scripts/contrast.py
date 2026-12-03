"""Text on glass, and text straight on the page, must keep 4.5:1 over the brightest and darkest points of the page background.

    python3 frontend/scripts/contrast.py

Glass is approximated as its tint composited over the field (blur only averages the field, so the
extremes of the field bound the result). Values are read from src/index.css.
"""

# Read the shipped palette, so changing CSS cannot silently leave this check
# testing an old set of colours. The dark palette is the product default.
import re
from pathlib import Path


def palette(selector):
    css = (Path(__file__).resolve().parents[1] / 'src' / 'index.css').read_text(encoding='utf-8')
    body = re.search(re.escape(selector) + r'\s*\{([^}]+)\}', css).group(1)
    return dict(re.findall(r'--([\w-]+):\s*([^;]+);', body))


def theme(tokens):
    glass = list(map(float, re.findall(r'[\d.]+', tokens['glass'])))
    return {
        'glass': (tuple(glass[:3]), glass[3]),
        'field': [tokens['bg'], tokens['bg-glow']],
        'text': {k: tokens[k] for k in ('ink', 'muted', 'action')},
        'surface': {k: tokens[k] for k in ('surface', 'surface-2')},
        'pip': {k: tokens[k] for k in ('pip-ink', 'pip')},
        'edge': {'field-line': tokens['field-line']},
        'soft': {'action-soft': tokens['action-soft']},
        'accents': {k: tokens[k] for k in ('cyan', 'violet', 'lime')},
        'states': {k: (tokens[k], tokens[k + '-bg']) for k in ('ok', 'vendor', 'review', 'rejected')},
        'cta': (tokens['cta-ink'], tokens['cta']),
        'cta-hover': (tokens['cta-hover-ink'], tokens['cta-hover']),
        'approve': (tokens['bg'], tokens['ok']),
    }


_dark = palette(':root')
THEMES = {'dark': theme(_dark), 'light': theme({**_dark, **palette(":root[data-theme='light']")})}


def rgb(h):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def lum(c):
    def ch(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(v) for v in c)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def ratio(a, b):
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def main():
    worst_all = 99
    accents_ok = True
    for name, t in THEMES.items():
        pairs = {**t['states'], 'primary button': t['cta'], 'primary hover': t['cta-hover'], 'approve button': t['approve']}
        for label, (fg, bg) in pairs.items():
            r = ratio(rgb(fg), rgb(bg))
            worst_all = min(worst_all, r)
            print(f'{name:5} {label}: {r:.2f}:1 {"ok" if r >= 4.5 else "TOO LOW"}')
        # Accent colours are used only on large headings and numbers (24px+),
        # which have a 3:1 WCAG AA threshold. Small links use --action instead.
        for label, colour in t['accents'].items():
            r = ratio(rgb(colour), rgb(t['field'][0]))
            accents_ok = accents_ok and r >= 3
            print(f'{name:5} {label} large text: {r:.2f}:1 {"ok" if r >= 3 else "TOO LOW"}')
    for theme, t in THEMES.items():
        tint, alpha = t["glass"]
        for name, text in t["text"].items():
            worst = min(ratio(rgb(text), tuple(alpha * g + (1 - alpha) * f for g, f in zip(tint, rgb(field))))
                        for field in t["field"])
            worst_all = min(worst_all, worst)
            print(f"{theme:5} {name:6} on glass: worst {worst:.2f}:1 {'ok' if worst >= 4.5 else 'TOO LOW'}")
    # Text on the solid surfaces (content, inputs, the demo account buttons).
    for theme, t in THEMES.items():
        for sname, bg in t["surface"].items():
            for name, text in t["text"].items():
                r = ratio(rgb(text), rgb(bg))
                worst_all = min(worst_all, r)
                print(f"{theme:5} {name:6} on {sname}: {r:.2f}:1 {'ok' if r >= 4.5 else 'TOO LOW'}")
    # Text straight on the page (titles, ledes, "Back to dashboard", the legend): both ends of the page background.
    for theme, t in THEMES.items():
        for i, bg in enumerate(t["field"]):
            for name, text in t["text"].items():
                r = ratio(rgb(text), rgb(bg))
                worst_all = min(worst_all, r)
                where = "bg" if i == 0 else "bg-glow"
                print(f"{theme:5} {name:6} on {where}: {r:.2f}:1 {'ok' if r >= 4.5 else 'TOO LOW'}")
    # Ink and action-coloured text (links, the running chip) on the --action-soft tint.
    for theme, t in THEMES.items():
        for sname, bg in t["soft"].items():
            for name in ("ink", "action"):
                r = ratio(rgb(t["text"][name]), rgb(bg))
                worst_all = min(worst_all, r)
                print(f"{theme:5} {name:6} on {sname}: {r:.2f}:1 {'ok' if r >= 4.5 else 'TOO LOW'}")
    # Pip's face: --pip-ink on --pip. A graphic, but held to the text bar (4.5:1) all the same.
    for theme, t in THEMES.items():
        r = ratio(rgb(t["pip"]["pip-ink"]), rgb(t["pip"]["pip"]))
        worst_all = min(worst_all, r)
        print(f"{theme:5} pip-ink on pip: {r:.2f}:1 {'ok' if r >= 4.5 else 'TOO LOW'}")
    # Edges of controls (text-box borders): 3:1 on both solid surfaces (WCAG 1.4.11, non-text contrast).
    edges_ok = True
    for theme, t in THEMES.items():
        for sname, bg in t["surface"].items():
            for name, edge in t["edge"].items():
                r = ratio(rgb(edge), rgb(bg))
                edges_ok = edges_ok and r >= 3
                print(f"{theme:5} {name} on {sname}: {r:.2f}:1 {'ok' if r >= 3 else 'TOO LOW'}")
    # The focus ring (--action, 3px) on the page and on surfaces: 3:1 (WCAG 1.4.11 / 2.4.13).
    for theme, t in THEMES.items():
        for bg in t["field"] + list(t["surface"].values()):
            r = ratio(rgb(t["text"]["action"]), rgb(bg))
            edges_ok = edges_ok and r >= 3
            print(f"{theme:5} focus ring on {bg}: {r:.2f}:1 {'ok' if r >= 3 else 'TOO LOW'}")
    raise SystemExit(0 if worst_all >= 4.5 and edges_ok and accents_ok else 1)


if __name__ == "__main__":
    main()
