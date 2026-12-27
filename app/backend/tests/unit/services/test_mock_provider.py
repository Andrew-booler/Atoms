from services.mock_provider import MockArtifactProvider, build_mock_artifact_html
from services.studio_validation import validate_artifact_html


def test_build_mock_artifact_html_is_valid():
    html = build_mock_artifact_html("做一个计数器")
    assert validate_artifact_html(html) == html
    assert "计数器" in html


def test_build_mock_artifact_html_escapes_requirement():
    html = build_mock_artifact_html("<script>alert(1)</script>")
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html


async def test_mock_provider_artifact():
    provider = MockArtifactProvider()
    html = await provider.artifact("做一个计数器", title="计数器")
    assert validate_artifact_html(html) == html
    assert "计数器" in html
