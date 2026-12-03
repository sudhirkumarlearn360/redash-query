"""Markdown for text widgets, rendered on the server and sanitised (nh3): no scripts, styles, event
handlers or javascript: links; links open in a new tab with rel=noopener."""
import markdown as md
import nh3

TAGS = {"p", "br", "hr", "h1", "h2", "h3", "h4", "strong", "em", "b", "i", "code", "pre", "blockquote",
        "ul", "ol", "li", "a", "table", "thead", "tbody", "tr", "th", "td", "span", "del"}
ATTRS = {"a": {"href", "title"}, "th": {"align"}, "td": {"align"}}


def markdown_html(text):
    html = md.markdown(text or "", extensions=["tables", "sane_lists"], output_format="html")
    return nh3.clean(html, tags=TAGS, attributes=ATTRS, url_schemes={"http", "https", "mailto"},
                     link_rel="noopener noreferrer", set_tag_attribute_values={"a": {"target": "_blank"}})
