"""Text on glass must keep 4.5:1 contrast over the brightest and darkest points of the colour field.

    python3 frontend/scripts/contrast.py

Glass is approximated as its tint composited over the field (blur only averages the field, so the
extremes of the field bound the result). Values mirror the tokens in src/index.css.
"""

THEMES = {
    "light": {
        "glass": ((255, 255, 255), 0.58),
        "field": ["#e7edf7", "#f4eef6", "#e6f3ef"],  # the three stops of the linear field (no blobs since the minimal pass)
        "text": {"ink": "#111827", "muted": "#5a6474", "action": "#0958c8"},
        "surface": {"surface": "#ffffff", "surface-2": "#f5f7fb"},
        "pip": {"pip-ink": "#3a2400", "pip": "#f2b134"},  # Pip's eyes and mouth on its face
        "edge": {"field-line": "#7c8596"},  # the resting border of a text box (1.4.11: 3:1)
        "soft": {"action-soft": "#e5efff"},  # tinted boxes (banner, running chip, "We asked about these")
    },
    "dark": {
        "glass": ((32, 37, 52), 0.55),
        "field": ["#0d1220", "#161327", "#0d1c1b"],
        "text": {"ink": "#f2f4f7", "muted": "#a3acbb", "action": "#4b9bff"},
        "surface": {"surface": "#1a1f2c", "surface-2": "#222838"},
        "pip": {"pip-ink": "#2a1c05", "pip": "#f5c26b"},
        "edge": {"field-line": "#78839a"},
        "soft": {"action-soft": "#17284a"},
    },
}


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
    raise SystemExit(0 if worst_all >= 4.5 and edges_ok else 1)


if __name__ == "__main__":
    main()
