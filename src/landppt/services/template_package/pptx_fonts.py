"""Resolve the fonts PowerPoint would use for a paragraph, per script.

python-pptx's ``font.name`` reads only the run's ``a:latin``. Chinese decks
usually put their real face in ``a:ea`` (e.g. Times New Roman + 华文楷体), and
Office decks often say ``+mj-lt`` / ``+mn-ea`` and leave the face to the theme.
Reading just ``latin`` lost the CJK face and leaked ``+mj-lt`` into CSS.

The lookup follows PowerPoint's inheritance for each script independently:
run → paragraph defaults → shape list style → layout placeholder → master text
styles → theme font scheme. Only the first level found per script is used.
"""

from __future__ import annotations

import weakref

from lxml import etree
from pptx.enum.shapes import PP_PLACEHOLDER
from pptx.oxml.ns import qn

SCRIPTS = ("latin", "ea")
TITLE_TYPES = {
    PP_PLACEHOLDER.TITLE,
    PP_PLACEHOLDER.CENTER_TITLE,
    PP_PLACEHOLDER.VERTICAL_TITLE,
}
THEME = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme"
_schemes = weakref.WeakKeyDictionary()


def _clean(name):
    """Font names go into CSS font-family lists unquoted."""
    name = (name or "").strip().strip("'\"")
    return "".join(c for c in name if c not in ",;{}<>") or None


def font_scheme(master):
    """``{"major": {"latin": ..., "ea": ...}, "minor": {...}}`` from the theme."""
    try:
        part = master.part.part_related_by(THEME)
    except KeyError:
        return {}
    if part not in _schemes:
        scheme = {}
        root = etree.fromstring(part.blob)
        for role in ("major", "minor"):
            family = root.find(f".//{qn('a:fontScheme')}/{qn(f'a:{role}Font')}")
            if family is None:
                continue
            faces = {}
            for script in SCRIPTS:
                node = family.find(qn(f"a:{script}"))
                faces[script] = _clean(node.get("typeface")) if node is not None else None
            if not faces["ea"]:
                # Office themes leave ea empty and name the CJK face per script.
                # Only Chinese entries: a Japanese face (MS PGothic) is wrong here.
                for code in ("Hans", "Hant"):
                    node = family.find(f"{qn('a:font')}[@script='{code}']")
                    if node is not None and _clean(node.get("typeface")):
                        faces["ea"] = _clean(node.get("typeface"))
                        break
            scheme[role] = faces
        _schemes[part] = scheme
    return _schemes[part]


def _declared(props, script):
    if props is None:
        return None
    node = props.find(qn(f"a:{script}"))
    return node.get("typeface") if node is not None else None


def _level_defaults(container, level):
    """``defRPr`` for one list level inside a lstStyle / txStyles entry."""
    if container is None:
        return None
    level_props = container.find(qn(f"a:lvl{level}pPr"))
    return level_props.find(qn("a:defRPr")) if level_props is not None else None


def _chain(shape, paragraph, master):
    level = min(9, (paragraph.level or 0) + 1)
    runs = sorted(
        (r for r in paragraph.runs if r.text.strip()),
        key=lambda r: len(r.text.strip()),
        reverse=True,
    )
    chain = [r._r.find(qn("a:rPr")) for r in runs]
    ppr = paragraph._p.find(qn("a:pPr"))
    chain.append(ppr.find(qn("a:defRPr")) if ppr is not None else None)
    body = shape._element.find(qn("p:txBody"))
    if body is not None:
        chain.append(_level_defaults(body.find(qn("a:lstStyle")), level))
    title = False
    if getattr(shape, "is_placeholder", False):
        try:
            title = shape.placeholder_format.type in TITLE_TYPES
        except ValueError:
            title = False
        base = getattr(shape, "_base_placeholder", None)
        base_body = base._element.find(qn("p:txBody")) if base is not None else None
        if base_body is not None:
            chain.append(_level_defaults(base_body.find(qn("a:lstStyle")), level))
        style = "a:titleStyle" if title else "a:bodyStyle"
    else:
        style = "a:otherStyle"
    styles = master._element.find(qn("p:txStyles"))
    if styles is not None:
        chain.append(_level_defaults(styles.find(qn(style)), level))
    return chain, title


def authored_font(shape, paragraph):
    """CSS family list "Latin,EastAsian" for a paragraph, or None if unknown."""
    try:
        master = shape.part.slide_layout.slide_master
    except AttributeError:
        return None
    chain, title = _chain(shape, paragraph, master)
    scheme = font_scheme(master)
    faces = []
    for script in SCRIPTS:
        face = next(
            (v for props in chain if (v := _declared(props, script))), None
        )
        if face is None or face.startswith("+"):
            # "+mj-ea" names a theme slot; no declaration means the theme default.
            role = "major" if (face or "").startswith("+mj") or (face is None and title) else "minor"
            slot = face[4:] if face else script
            face = scheme.get(role, {}).get({"lt": "latin"}.get(slot, slot))
        face = _clean(face)
        if face and face not in faces:
            faces.append(face)
    return ",".join(faces) or None
