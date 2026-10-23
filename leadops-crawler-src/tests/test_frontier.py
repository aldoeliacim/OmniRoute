from __future__ import annotations

from leadops.frontier import plan_contact_frontier


def test_ranks_unique_same_origin_contact_pages_deterministically() -> None:
    html = """
    <html><body>
      <a href="/products">Products</a>
      <a href="https://example.com/about#history">Our story</a>
      <a href="/contact#form">Contact us</a>
      <a href="/team">Meet the team</a>
      <a href="/contact">Duplicate contact</a>
      <a href="/legal/impressum">Impressum</a>
      <a href="/blog">Blog</a>
    </body></html>
    """

    assert plan_contact_frontier(html, "https://example.com/home", max_pages=5) == [
        "https://example.com/contact",
        "https://example.com/about",
        "https://example.com/team",
        "https://example.com/legal/impressum",
    ]


def test_resolves_relative_links_against_final_url_and_filters_unsafe_or_off_origin() -> None:
    html = """
    <a href="staff">Staff</a>
    <a href="../leadership/">Leadership</a>
    <a href="//example.com/company">Company</a>
    <a href="HTTPS://EXAMPLE.COM:443/contact#top">Secure contact</a>
    <a href="https://other.example/contact">Other origin</a>
    <a href="mailto:hello@example.com">Email</a>
    <a href="tel:+15551212">Phone</a>
    <a href="javascript:void(0)">Script</a>
    <a href="data:text/plain,no">Data</a>
    """

    assert plan_contact_frontier(
        html, "https://example.com/directory/index.html", max_pages=10
    ) == [
        "https://example.com/contact",
        "https://example.com/company",
        "https://example.com/directory/staff",
        "https://example.com/leadership/",
    ]


def test_uses_anchor_text_for_ranking_and_preserves_source_order_for_ties() -> None:
    html = """
    <a href="/company">Contact</a>
    <a href="/people">About our team</a>
    <a href="/z">News</a>
    <a href="/a">Products</a>
    """

    assert plan_contact_frontier(html, "https://example.com", max_pages=4) == [
        "https://example.com/company",
        "https://example.com/people",
    ]


def test_rejects_keyword_bearing_product_blog_and_news_routes() -> None:
    html = """
    <a href="/products/contact-lenses">Contact lenses</a>
    <a href="/blog/about-our-product">About our product</a>
    <a href="/news/company-results">Company results</a>
    <a href="/products/contact">Contact</a>
    <a href="/blog/contact">Contact</a>
    <a href="/news/company">Company</a>
    <a href="/contact">Contact</a>
    """

    assert plan_contact_frontier(html, "https://example.com", max_pages=10) == [
        "https://example.com/contact",
    ]


def test_honors_zero_and_negative_page_limits() -> None:
    html = '<a href="/contact">Contact</a>'

    assert plan_contact_frontier(html, "https://example.com", max_pages=0) == []
    assert plan_contact_frontier(html, "https://example.com", max_pages=-1) == []


def test_html_parser_handles_mixed_case_and_escaped_attributes() -> None:
    html = '<A class="nav" HREF="/contact?from=a&amp;kind=b#form">Contact</A>'

    assert plan_contact_frontier(html, "https://example.com", max_pages=1) == [
        "https://example.com/contact?from=a&kind=b"
    ]
