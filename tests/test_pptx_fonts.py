"""Imported text keeps the faces PowerPoint shows, including CJK and theme fonts."""

from io import BytesIO

from lxml import etree
from pptx import Presentation
from pptx.oxml.ns import qn
from pptx.util import Inches

from landppt.services.template_package.pptx_fonts import THEME, authored_font


def _deck():
    """Default deck whose theme major font differs from the minor one."""
    prs = Presentation()
    part = prs.slide_master.part.part_related_by(THEME)
    root = etree.fromstring(part.blob)
    root.find(f".//{qn('a:majorFont')}/{qn('a:latin')}").set("typeface", "Georgia")
    part._blob = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    return prs


def _reload(prs):
    out = BytesIO()
    prs.save(out)
    return Presentation(BytesIO(out.getvalue()))


def _set_faces(run, **faces):
    props = run._r.get_or_add_rPr()
    for script in ("latin", "ea"):
        if script in faces:
            etree.SubElement(props, qn(f"a:{script}")).set("typeface", faces[script])


def test_east_asian_face_is_kept_next_to_latin():
    prs = _deck()
    box = prs.slides.add_slide(prs.slide_layouts[6]).shapes.add_textbox(0, 0, Inches(4), Inches(1))
    run = box.text_frame.paragraphs[0].add_run()
    run.text = "细菌 Bacteria"
    _set_faces(run, latin="Times New Roman", ea="华文楷体")
    shape = _reload(prs).slides[0].shapes[0]
    assert authored_font(shape, shape.text_frame.paragraphs[0]) == "Times New Roman,华文楷体"


def test_theme_references_resolve_to_theme_faces():
    prs = _deck()
    box = prs.slides.add_slide(prs.slide_layouts[6]).shapes.add_textbox(0, 0, Inches(4), Inches(1))
    run = box.text_frame.paragraphs[0].add_run()
    run.text = "标题"
    _set_faces(run, latin="+mj-lt", ea="+mn-ea")
    shape = _reload(prs).slides[0].shapes[0]
    font = authored_font(shape, shape.text_frame.paragraphs[0])
    assert font == "Georgia,宋体"
    assert "+" not in font


def test_undeclared_placeholders_use_title_and_body_theme_fonts():
    prs = _deck()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "章节标题"
    slide.placeholders[1].text = "正文要点"
    slide = _reload(prs).slides[0]
    title, body = slide.shapes.title, slide.placeholders[1]
    assert authored_font(title, title.text_frame.paragraphs[0]) == "Georgia,宋体"
    assert authored_font(body, body.text_frame.paragraphs[0]) == "Calibri,宋体"
