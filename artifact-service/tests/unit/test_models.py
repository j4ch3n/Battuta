import pytest

from battuta_artifacts.models import relative_path
from battuta_artifacts.registry import ArtifactError


@pytest.mark.parametrize("path", ["index.html", "src/routes/api/auth/$.ts", "src/routes/$id.tsx", "a b/c-d.e"])
def test_relative_path_accepts_safe_paths(path):
    assert relative_path(path) == path


@pytest.mark.parametrize("path", ["", "../x", "a/../b", "/abs", ".hidden", "a//b", "a/.git/x", "a\\b", "a/b\nc"])
def test_relative_path_rejects_unsafe_paths(path):
    with pytest.raises(ArtifactError):
        relative_path(path)
