from unittest.mock import patch

import pytest

from naturtag.utils.parsing import open_web_link


@pytest.mark.parametrize(
    'url, expect_opened',
    [
        ('https://www.inaturalist.org/observations/1', True),
        ('http://example.com/page?q=1', True),
        (' HTTPS://example.com ', True),
        ('https://', False),
        ('http:///path', False),
        ('http://[invalid', False),
        ('/observations/1', False),
        ('page.html', False),
        ('#', False),
        ('file:///etc/passwd', False),
        ('javascript:alert(1)', False),
        ('naturtag://taxa/1', False),
    ],
)
def test_open_web_link(url, expect_opened):
    with patch('naturtag.utils.parsing.webbrowser.open') as mock_open:
        assert open_web_link(url) is expect_opened
    assert mock_open.call_count == int(expect_opened)
