from unittest.mock import patch

import pytest

from scripts.automation import folders


def test_folder_keys(tmp_path):
    with patch.object(folders.os, "startfile", create=True) as launch:
        for key, relative in folders.FOLDERS.items():
            target = tmp_path / relative
            target.mkdir(parents=True)
            assert folders.open_folder(key, tmp_path) == {"opened": relative}
            launch.assert_called_with(str(target.resolve()), "open")


@pytest.mark.parametrize(
    "bad", ["..", "C:/Windows", "models/../scripts", "", None, ["pdf"]]
)
def test_arbitrary_path_refused(tmp_path, bad):
    with pytest.raises(ValueError):
        folders.open_folder(bad, tmp_path)


def test_missing_folder(tmp_path):
    with pytest.raises(ValueError):
        folders.open_folder("models", tmp_path)
