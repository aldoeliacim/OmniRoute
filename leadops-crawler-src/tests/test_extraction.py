from leadops.extraction import ContactObservation, extract_contacts


SOURCE_URL = "https://example.com/contact"


def test_extracts_contacts_and_combines_duplicate_evidence():
    html = """
    <html><body>
      <a href="mailto:Sales@Example.com?subject=Hello">Email sales</a>
      <p>Write to Sales@Example.com or support@example.com.</p>
      <a href="tel:+1 (555) 010-2000">Call us</a>
      <a href="https://www.facebook.com/acme">Facebook</a>
      <a href="https://linkedin.com/company/acme">LinkedIn</a>
      <a href="https://instagram.com/acme">Instagram</a>
      <a href="https://youtube.com/@acme">YouTube</a>
      <a href="https://tiktok.com/@acme">TikTok</a>
      <a href="https://x.com/acme">X</a>
      <a href="https://twitter.com/acme">Twitter</a>
      <script type="application/ld+json">
        {"@type":"LocalBusiness","email":"Sales@Example.com",
         "telephone":"+1 (555) 010-2000","url":"https://example.com"}
      </script>
    </body></html>
    """

    observations = extract_contacts(html, SOURCE_URL)

    assert observations == [
        ContactObservation("email", "Sales@Example.com", SOURCE_URL,
                           ("mailto", "visible_text", "json_ld")),
        ContactObservation("email", "support@example.com", SOURCE_URL,
                           ("visible_text",)),
        ContactObservation("telephone", "+1 (555) 010-2000", SOURCE_URL,
                           ("tel", "json_ld")),
        ContactObservation("url", "https://example.com", SOURCE_URL,
                           ("json_ld",)),
        ContactObservation("facebook", "https://www.facebook.com/acme", SOURCE_URL,
                           ("social_link",)),
        ContactObservation("linkedin", "https://linkedin.com/company/acme", SOURCE_URL,
                           ("social_link",)),
        ContactObservation("instagram", "https://instagram.com/acme", SOURCE_URL,
                           ("social_link",)),
        ContactObservation("youtube", "https://youtube.com/@acme", SOURCE_URL,
                           ("social_link",)),
        ContactObservation("tiktok", "https://tiktok.com/@acme", SOURCE_URL,
                           ("social_link",)),
        ContactObservation("x", "https://x.com/acme", SOURCE_URL,
                           ("social_link",)),
        ContactObservation("x", "https://twitter.com/acme", SOURCE_URL,
                           ("social_link",)),
    ]


def test_json_ld_supports_graph_lists_and_only_business_types():
    html = """
      <script type="application/ld+json">
      [{"@type":"Person","email":"person@example.com"},
       {"@graph":[
         {"@type":["Thing","Organization"],"email":"org@example.com",
          "telephone":["111", "222"], "url":"https://org.example"},
         {"@type":"LocalBusiness","url":["https://shop.example", null]}
       ]}]
      </script>
    """

    assert extract_contacts(html, SOURCE_URL) == [
        ContactObservation("email", "org@example.com", SOURCE_URL, ("json_ld",)),
        ContactObservation("telephone", "111", SOURCE_URL, ("json_ld",)),
        ContactObservation("telephone", "222", SOURCE_URL, ("json_ld",)),
        ContactObservation("url", "https://org.example", SOURCE_URL, ("json_ld",)),
        ContactObservation("url", "https://shop.example", SOURCE_URL, ("json_ld",)),
    ]


def test_json_ld_discovers_business_objects_nested_outside_graphs():
    html = """
      <script type="application/ld+json">
        {"@type":"WebPage", "mainEntity": {
          "@type":"Organization", "email":"nested@example.com"
        }}
      </script>
    """

    assert extract_contacts(html, SOURCE_URL) == [
        ContactObservation("email", "nested@example.com", SOURCE_URL, ("json_ld",)),
    ]


def test_json_ld_ignores_non_string_types_without_losing_business_type():
    html = """
      <script type="application/ld+json">
        {"@type":[{}, "Organization", 42], "email":"org@example.com"}
      </script>
    """

    assert extract_contacts(html, SOURCE_URL) == [
        ContactObservation("email", "org@example.com", SOURCE_URL, ("json_ld",)),
    ]


def test_ignores_malformed_values_non_http_socials_and_markup_text():
    html = """
      <a href="javascript:alert(1)">facebook.com/not-a-link</a>
      <a href="ftp://instagram.com/acme">bad</a>
      <a href="mailto:not-an-email">bad mail</a>
      <a href="tel:">bad phone</a>
      <script>const email = 'hidden@example.com';</script>
      <style>.x { content: 'css@example.com'; }</style>
      <script type="application/ld+json">not json</script>
      <script type="application/ld+json">
        {"@type":"Organization","email":42,"telephone":{},"url":"relative"}
      </script>
    """

    assert extract_contacts(html, SOURCE_URL) == []


def test_ignores_hidden_content_and_hidden_links():
    html = """
      <p>visible@example.com</p>
      <div hidden>hidden-attribute@example.com</div>
      <div aria-hidden="true">aria-hidden@example.com</div>
      <a hidden href="mailto:hidden-link@example.com">Hidden link</a>
      <div style="display: none">style-hidden@example.com</div>
    """

    assert extract_contacts(html, SOURCE_URL) == [
        ContactObservation("email", "visible@example.com", SOURCE_URL, ("visible_text",)),
    ]
